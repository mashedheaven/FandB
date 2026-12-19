"""Priority scoring policies.

``score()`` returns ``None`` when a task is not yet eligible (JIT gate), ``inf`` for the
starvation guard, otherwise a positive number where larger = more urgent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Optional

from .models import Order, Task


@dataclass(frozen=True)
class PolicyConfig:
    name: str = "atc"            # fcfs | spt | edd | atc
    # ATC + aging
    K: float = 2.0
    aging_a: float = 0.5
    W_ref: float = 300.0
    crit_floor: float = 0.25         # minimum weight of off-critical-path tasks
    W_max_instore: float = 300.0     # tuned in sim (sweep W_max_instore=300,360,480)
    W_max_delivery: float = 900.0
    # just-in-time release of delivery orders
    jit: bool = True
    jit_idle_override: bool = True   # start early if the station would otherwise sit idle...
    jit_idle_horizon: float = 240.0  # ...but never more than this far ahead of start_by
    handoff_buffer: float = 60.0     # due = rider ETA - buffer
    # batching
    batching: bool = True
    batch_window: float = 90.0       # JIT-held tasks releasing within this window may join a batch
    # assignment
    assignment: str = "hungarian"    # hungarian | station
    top_n: int = 12
    rank_cost: float = 45.0          # seconds of cost per priority-rank position
    off_station_penalty: float = 40.0
    zone_change_penalty: float = 30.0
    fairness_coef: float = 0.02      # cost per second of recent workload above the mean
    # micro-task insertion
    micro: bool = True
    micro_max_sec: float = 40.0
    switch_cost: float = 20.0
    micro_cap: int = 2
    micro_cap_window: float = 600.0
    # holding bins / prep (bubble tea: pearls, tea, cheese foam)
    prep_mode: str = "forecast"      # forecast | reactive
    prep_buffer: float = 300.0       # forecast: cover lead time + this many seconds
    prep_weight: float = 20.0        # ATC weight of prep orders (running out stalls many cups)
    # stability
    min_task_sec: float = 5.0
    channel_weights: dict = field(default_factory=dict)

    def with_(self, **kw) -> "PolicyConfig":
        return replace(self, **kw)


# Everyone batches what is already waiting ("drop whatever fries are queued"), as real
# fry cooks do. Baselines have no JIT, so nothing is held back; the hub additionally
# lets held delivery tasks due within ``batch_window`` join a basket early.
_GREEDY = dict(batching=True, prep_mode="reactive")

PRESETS: dict[str, PolicyConfig] = {
    # Baseline: what most kitchens do today
    "fcfs": PolicyConfig(name="fcfs", jit=False, assignment="station", micro=False, **_GREEDY),
    "spt": PolicyConfig(name="spt", jit=False, assignment="station", micro=False, **_GREEDY),
    "edd": PolicyConfig(name="edd", jit=False, assignment="station", micro=False, **_GREEDY),
    # Individual levers, for ablation
    "fcfs_jit": PolicyConfig(name="fcfs", jit=True, assignment="station", micro=False, **_GREEDY),
    "atc_rules": PolicyConfig(name="atc", jit=False, assignment="station", micro=False, **_GREEDY),
    "atc_jit": PolicyConfig(name="atc", jit=True, assignment="station", micro=False),
    # Full hub
    "hub": PolicyConfig(name="atc", jit=True, batching=True, assignment="hungarian", micro=True),
}


def get_policy(name: str, **overrides) -> PolicyConfig:
    if name not in PRESETS:
        raise KeyError(f"unknown policy {name!r}; choose from {sorted(PRESETS)}")
    return PRESETS[name].with_(**overrides) if overrides else PRESETS[name]


def w_max(order: Order, cfg: PolicyConfig) -> float:
    if order.channel.is_internal:
        return math.inf          # prep urgency comes from the bin's time-to-empty instead
    return cfg.W_max_delivery if order.is_delivery else cfg.W_max_instore


def jit_start_by(order: Order) -> float:
    """start_by = due - p80 (remaining critical path, 80th percentile)."""
    return order.due_at - order.pred_p80


def released(order: Order, now: float, cfg: PolicyConfig, station_idle: bool) -> bool:
    if not (cfg.jit and order.is_delivery):
        return True
    if now >= jit_start_by(order):
        return True
    return cfg.jit_idle_override and station_idle and jit_start_by(order) - now <= cfg.jit_idle_horizon


def score(task: Task, order: Order, now: float, pbar: float, cfg: PolicyConfig,
          station_idle: bool = False) -> Optional[float]:
    if not released(order, now, cfg, station_idle):
        return None
    wait = now - order.placed_at
    if wait > w_max(order, cfg):
        # starvation guard; older orders first among guarded ones
        return math.inf
    p = max(task.pred_p50 or task.std_sec, cfg.min_task_sec)
    if cfg.name == "fcfs":
        return 1e9 - order.placed_at          # earlier placed = larger
    if cfg.name == "spt":
        return 1.0 / max(order.pred_p50, cfg.min_task_sec)
    if cfg.name == "edd":
        return 1e9 - order.due_at             # earlier due = larger
    # ATC with aging. The ATC term is computed per *order* (p = its remaining critical
    # path), then split across the order's tasks by how much of the critical path each
    # one heads: the long-cook item starts first and quick sides fill in later, so the
    # order finishes together (synchronisation / "delayed routing").
    w = cfg.channel_weights.get(order.channel.value, order.weight)
    p_order = max(order.crit_sec or order.pred_p50, cfg.min_task_sec)
    slack = order.due_at - now - order.pred_p50
    atc = (w / p_order) * math.exp(-max(slack, 0.0) / (cfg.K * max(pbar, 1.0)))
    crit_share = min(1.0, (task.tail_sec or p) / p_order)
    return atc * (cfg.crit_floor + crit_share) * (1.0 + cfg.aging_a * max(wait, 0.0) / cfg.W_ref)


def sort_key(s: float, order: Order) -> tuple:
    """Descending score; ties (incl. the inf starvation guard) broken oldest-first."""
    return (-s, order.placed_at)


def reason_code(task: Task, order: Order, now: float, s: float, cfg: PolicyConfig) -> str:
    if order.channel.is_internal:
        return order.note or "Prep"
    wait = now - order.placed_at
    if math.isinf(s):
        return f"Waiting {wait/60:.0f} min - top priority"
    if order.is_delivery and order.rider_eta is not None:
        eta = order.rider_eta - now
        if eta <= 0:
            return "Rider is waiting"
        return f"Rider arrives in {max(eta, 0)/60:.0f} min"
    slack = order.due_at - now - order.pred_p50
    if slack < 0:
        return f"Running {abs(slack)/60:.1f} min late"
    if task.std_sec <= cfg.micro_max_sec:
        return "Quick task"
    return f"Due in {(order.due_at - now)/60:.0f} min"

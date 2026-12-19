"""The dispatcher: score -> batch -> assign (Hungarian or station-owner) -> micro-tasks.

Pure function of ``KitchenState`` + ``now``; the caller applies the returned
assignments. Typical runtime at kitchen scale (<=60 tasks, <=8 workers) is ~1 ms.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.optimize import linear_sum_assignment

from .models import Assignment, Task, TaskState, Worker
from .predict import remaining_task_sec
from .policy import PolicyConfig, jit_start_by, reason_code, score, sort_key

BIG = 1e9


@dataclass
class Unit:
    task_ids: list[str]
    lead: Task
    score: float
    reason: str

    @property
    def station(self) -> str:
        return self.lead.station


def _eligible(state, now: float) -> list[Task]:
    out = []
    for t in (state.tasks[i] for i in sorted(state.active)):   # sorted: deterministic
        if t.state != TaskState.READY:
            continue
        if t.equipment and t.equipment in state.equipment and state.equipment[t.equipment].down:
            continue
        if t.consumes and not state.stock_ok(t):
            continue          # waiting for pearls / tea to be prepared
        out.append(t)
    return out


def _annotate_tails(state, tasks: list[Task], now: float) -> None:
    """tail = remaining time of task + longest successor chain; order.crit_sec = max tail."""
    memo: dict[str, float] = {}

    def tail(tid: str) -> float:
        if tid in memo:
            return memo[tid]
        t = state.tasks[tid]
        memo[tid] = remaining_task_sec(t, now) + max((tail(s) for s in state.successors.get(tid, [])), default=0.0)
        return memo[tid]

    seen_orders = set()
    for t in tasks:
        t.tail_sec = tail(t.id)
        if t.order_id not in seen_orders:
            seen_orders.add(t.order_id)
            o = state.orders[t.order_id]
            o.crit_sec = max((tail(x) for x in o.task_ids if state.tasks[x].state != TaskState.DONE), default=0.0)


def _scored(state, tasks: list[Task], now: float, cfg: PolicyConfig, held_out: list | None = None) -> list[tuple[float, Task]]:
    _annotate_tails(state, tasks, now)
    pbar = float(np.mean([t.std_sec for t in tasks])) if tasks else 60.0
    idle_stations = {w.home_station for w in state.workers.values() if w.idle}
    scored: list[tuple[float, Task]] = []
    held: list[Task] = []
    for t in tasks:
        s = score(t, state.orders[t.order_id], now, pbar, cfg, station_idle=False)
        if s is None:
            held.append(t)
        else:
            scored.append((s, t))
    if held and cfg.jit_idle_override:
        # JIT override: a station with an idle owner and nothing released may start early
        busy_stations = {t.station for _, t in scored}
        for t in held:
            if t.station in idle_stations and t.station not in busy_stations:
                s = score(t, state.orders[t.order_id], now, pbar, cfg, station_idle=True)
                if s is not None:
                    scored.append((s, t))
    scored.sort(key=lambda st: (*sort_key(st[0], state.orders[st[1].order_id]), st[1].id))
    if held_out is not None:
        in_scored = {t.id for _, t in scored}
        held_out.extend(t for t in held if t.id not in in_scored)
    return scored


def _units(state, scored: list[tuple[float, Task]], now: float, cfg: PolicyConfig,
           held: list[Task] | None = None) -> list[Unit]:
    used: set[str] = set()
    free_eq = {k: e.free for k, e in state.equipment.items()}
    taken: dict[str, float] = {}          # holding-bin portions claimed in this round
    units: list[Unit] = []
    for s, t in scored:
        if t.id in used:
            continue
        if t.equipment and t.equipment in free_eq:
            if free_eq[t.equipment] <= 0:
                continue
        if t.consumes:
            if not state.stock_ok(t, taken):
                continue
            for item, q in t.consumes.items():
                taken[item] = taken.get(item, 0.0) + q
        group = [t.id]
        if cfg.batching and t.batch_cap > 1:
            # 1) everything of the same type already released shares the basket: it would
            #    otherwise wait anyway, and equipment is usually the bottleneck.
            for s2, t2 in scored:
                if len(group) >= t.batch_cap:
                    break
                if t2.id not in used and t2.id != t.id and t2.type == t.type:
                    group.append(t2.id)
            # 2) JIT-held tasks whose release is due within the batch window may join early
            #    (holding a few seconds of cooked food beats an extra basket cycle).
            for t2 in held or []:
                if len(group) >= t.batch_cap:
                    break
                if t2.id in used or t2.type != t.type:
                    continue
                if jit_start_by(state.orders[t2.order_id]) - now <= cfg.batch_window:
                    group.append(t2.id)
        elif t.batch_cap > 1:
            # without cross-order batching, still batch identical units of the same order
            for s2, t2 in scored:
                if len(group) >= t.batch_cap:
                    break
                if t2.id not in used and t2.id != t.id and t2.type == t.type and t2.order_id == t.order_id:
                    group.append(t2.id)
        used.update(group)
        if t.equipment and t.equipment in free_eq:
            free_eq[t.equipment] -= 1
        units.append(Unit(group, t, s, reason_code(t, state.orders[t.order_id], now, s, cfg)))
    return units


def _cost(state, u: Unit, rank: int, w: Worker, cfg: PolicyConfig, mean_work: float, now: float = 0.0) -> float:
    if u.lead.station not in w.skills or state.is_declined(w.id, u.lead.id, now):
        return BIG
    hands, machine = state.batch_duration(u.task_ids, w)
    c = hands
    c += rank * cfg.rank_cost
    if u.lead.station != w.home_station:
        c += cfg.off_station_penalty
    if u.lead.zone != w.zone:
        c += cfg.zone_change_penalty
    c += cfg.fairness_coef * (w.work_sec - mean_work)
    return c


def _assign_station(state, units: list[Unit], idle: list[Worker], cfg: PolicyConfig, now: float = 0.0) -> list[Assignment]:
    """Baseline: each unit goes to an idle owner of its station, else any idle qualified worker."""
    free = list(idle)
    out: list[Assignment] = []
    for u in units:
        if not free:
            break
        ok = [w for w in free if not state.is_declined(w.id, u.lead.id, now)]
        pick = next((w for w in ok if w.home_station == u.station), None)
        if pick is None:
            pick = next((w for w in ok if u.station in w.skills), None)
        if pick is None:
            continue
        free.remove(pick)
        out.append(Assignment(pick.id, u.task_ids, u.reason, u.score))
    return out


def _assign_hungarian(state, units: list[Unit], idle: list[Worker], cfg: PolicyConfig, now: float = 0.0) -> list[Assignment]:
    if not units or not idle:
        return []
    mean_work = float(np.mean([w.work_sec for w in state.active_workers()])) if state.active_workers() else 0.0
    C = np.array([[_cost(state, u, r, w, cfg, mean_work, now) for w in idle] for r, u in enumerate(units)])
    rows, cols = linear_sum_assignment(C)
    out = []
    for r, c in zip(rows, cols):
        if C[r, c] >= BIG:
            continue
        u = units[r]
        out.append(Assignment(idle[c].id, u.task_ids, u.reason, u.score))
    return out


def _micro(state, units: list[Unit], now: float, cfg: PolicyConfig) -> list[Assignment]:
    """Narrow micro-task insertion: only short tasks, only at safe pause points."""
    out: list[Assignment] = []
    taken: set[str] = set()
    for u in units:
        hands, _ = state.batch_duration(u.task_ids)
        if hands > cfg.micro_max_sec:
            continue
        order = state.orders[u.lead.order_id]
        # expected wait if not inserted: when the soonest qualified worker frees up
        qualified = [w for w in state.active_workers() if u.station in w.skills]
        if not qualified:
            continue
        wait_saved = min(state.expected_free_at(w, now) for w in qualified) - now
        weight = cfg.channel_weights.get(order.channel.value, order.weight)
        if math.isinf(u.score):
            weight *= 3.0
        benefit = weight * wait_saved
        if benefit <= cfg.switch_cost:
            continue
        best = None
        for w in state.active_workers():
            if w.id in taken or w.paused_task_ids or not w.current_task_id:
                continue
            if u.station not in w.skills or u.lead.zone != w.zone or state.is_declined(w.id, u.lead.id, now):
                continue
            recent = [t for t in w.insertions if now - t <= cfg.micro_cap_window]
            if len(recent) >= cfg.micro_cap:
                continue
            cur = state.tasks[w.current_task_id]
            if not cur.at_safe_pause or cur.started_at is None:
                continue
            cur_hands, _ = state.batch_duration(state.group_of(cur), w)
            remaining = cur.started_at + cur_hands - now
            # only worth it if the interrupted task still has meaningful work left
            if remaining < cfg.switch_cost:
                continue
            if best is None or remaining > best[0]:
                best = (remaining, w)
        if best:
            w = best[1]
            taken.add(w.id)
            out.append(Assignment(w.id, u.task_ids, f"Quick {hands:.0f}s task - pause '{state.tasks[w.current_task_id].label}' and resume after", u.score, micro=True))
    return out


def dispatch(state, now: float) -> list[Assignment]:
    cfg: PolicyConfig = state.policy
    eligible = _eligible(state, now)
    if not eligible:
        return []
    held: list[Task] = []
    scored = _scored(state, eligible, now, cfg, held)
    units = _units(state, scored, now, cfg, held)
    if not units:
        return []
    idle = [w for w in state.active_workers() if w.idle]
    top = units[: max(cfg.top_n, len(idle))]
    if cfg.assignment == "hungarian":
        assigned = _assign_hungarian(state, top, idle, cfg, now)
    else:
        assigned = _assign_station(state, top, idle, cfg, now)
    done = {tid for a in assigned for tid in a.task_ids}
    if cfg.micro:
        rest = [u for u in units if u.task_ids[0] not in done]
        assigned += _micro(state, rest, now, cfg)
    return assigned


def next_up(state, worker_id: str, now: float, k: int = 2) -> list[tuple[Task, str]]:
    """Preview of what this worker will likely get next (for the employee app)."""
    cfg = state.policy
    w = state.workers[worker_id]
    eligible = _eligible(state, now)
    scored = _scored(state, eligible, now, cfg)
    out = []
    for s, t in scored:
        if t.station in w.skills and (t.station == w.home_station or cfg.assignment == "hungarian"):
            out.append((t, reason_code(t, state.orders[t.order_id], now, s, cfg)))
        if len(out) >= k:
            break
    return out

"""Prep-time prediction and per-worker speed factors.

Stage 1 (cold start): recipe standard times along the remaining critical path plus a
queue-load term. Stage 2: a quantile gradient-boosting model trained on completion
events (see ``kitchen_core.ml``) can be plugged in via ``Predictor.model``.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

from .models import Order, Task, TaskState


def remaining_task_sec(task: Task, now: float) -> float:
    if task.state == TaskState.DONE:
        return 0.0
    if task.state == TaskState.RUNNING and task.machine_until is not None:
        return max(0.0, task.machine_until - now)
    if task.state == TaskState.IN_PROGRESS and task.started_at is not None:
        return max(0.0, task.std_sec - (now - task.started_at))
    return task.std_sec


def critical_path(tasks: Iterable[Task], now: float) -> float:
    """Longest remaining path through an order's task DAG."""
    by_id = {t.id: t for t in tasks}
    memo: dict[str, float] = {}

    def finish(tid: str) -> float:
        if tid in memo:
            return memo[tid]
        t = by_id[tid]
        before = max((finish(p) for p in t.preds if p in by_id), default=0.0)
        memo[tid] = before + remaining_task_sec(t, now)
        return memo[tid]

    return max((finish(tid) for tid in by_id), default=0.0)


@dataclass
class Predictor:
    load_coef: float = 0.5       # fraction of per-worker backlog assumed to delay this order
    p80_mult: float = 1.25
    p80_add: float = 15.0
    noise_sd: float = 0.0        # sensitivity analysis: inject multiplicative error
    model: Optional[Callable[[dict], tuple[float, float]]] = None  # features -> (p50, p80)
    _rng: object = None

    def features(self, order: Order, order_tasks: list[Task], backlog_sec: float, n_workers: int, now: float) -> dict:
        n_items = sum(i.qty for i in order.items)
        return {
            "n_items": n_items,
            "n_distinct": len({i.menu_id for i in order.items}),
            "critical_path": critical_path(order_tasks, now),
            "total_work": sum(remaining_task_sec(t, now) for t in order_tasks),
            "backlog_sec": backlog_sec,
            "n_workers": n_workers,
            "delivery": int(order.is_delivery),
            "hour": (now / 3600.0) % 24,
        }

    def predict(self, order: Order, order_tasks: list[Task], backlog_sec: float, n_workers: int, now: float) -> tuple[float, float]:
        f = self.features(order, order_tasks, backlog_sec, n_workers, now)
        if self.model is not None:
            p50, p80 = self.model(f)
        else:
            queue = self.load_coef * backlog_sec / max(n_workers, 1)
            p50 = f["critical_path"] + queue
            p80 = p50 * self.p80_mult + self.p80_add
        if self.noise_sd > 0 and self._rng is not None:
            err = math.exp(self._rng.normal(0.0, self.noise_sd))
            p50, p80 = p50 * err, p80 * err
        return p50, max(p80, p50)


@dataclass
class SpeedFactorEstimator:
    """Per-worker x task-family speed factor with empirical-Bayes shrinkage to 1.0.

    worker_time = std_time * factor * noise. log(factor) estimated as the shrunk mean of
    log(actual / std). ``prior_n`` pseudo-observations pull new workers toward 1.0.
    Use ONLY for assignment and ETA prediction, never for ranking or discipline.
    """

    prior_n: float = 10.0
    _sum: dict = field(default_factory=lambda: defaultdict(float))
    _n: dict = field(default_factory=lambda: defaultdict(int))

    def observe(self, worker_id: str, family: str, std_sec: float, actual_sec: float) -> None:
        if std_sec <= 0 or actual_sec <= 0:
            return
        key = (worker_id, family)
        self._sum[key] += math.log(actual_sec / std_sec)
        self._n[key] += 1

    def factor(self, worker_id: str, family: str) -> float:
        key = (worker_id, family)
        n = self._n.get(key, 0)
        if n == 0:
            return 1.0
        return math.exp(self._sum[key] / (n + self.prior_n))

    def factors_for(self, worker_id: str) -> dict[str, float]:
        return {fam: self.factor(w, fam) for (w, fam) in list(self._n) if w == worker_id}

"""Order-level service metrics, shared by the SimPy lab and the hub (same names, same maths).

Each record is a mapping with: delivery (bool), n_units, placed, due, ready, pickup,
rider_arrival (delivery only, may be None), rejected (optional).
"""

from __future__ import annotations

import math
from typing import Iterable, Mapping

import numpy as np


def _pct(x, q):
    return float(np.percentile(x, q)) if x else float("nan")


def _mean(x):
    return float(np.mean(x)) if x else float("nan")


def order_metrics(records: Iterable[Mapping]) -> dict:
    recs = [r for r in records if not r.get("rejected")]
    done = [r for r in recs if r.get("ready") is not None]
    ins = [r for r in done if not r["delivery"]]
    dlv = [r for r in done if r["delivery"]]
    ins_wait = [r["ready"] - r["placed"] for r in ins]
    arrived = [r for r in dlv if r.get("rider_arrival") is not None]
    rider_wait = [max(0.0, r["ready"] - r["rider_arrival"]) for r in arrived]
    food_idle = [max(0.0, r["rider_arrival"] - r["ready"]) for r in arrived]
    return {
        "orders": len(recs),
        "completed": len(done),
        "unfinished": len(recs) - len(done),
        "instore_wait_mean": _mean(ins_wait),
        "instore_wait_p90": _pct(ins_wait, 90),
        "instore_wait_p95": _pct(ins_wait, 95),
        "instore_wait_max": max(ins_wait) if ins_wait else float("nan"),
        "instore_late_mean": _mean([max(0.0, r["ready"] - r["due"]) for r in ins]),
        "small_order_wait_mean": _mean([r["ready"] - r["placed"] for r in ins if r["n_units"] <= 2]),
        "large_order_wait_mean": _mean([r["ready"] - r["placed"] for r in ins if r["n_units"] >= 6]),
        "delivery_late_mean": _mean([max(0.0, r["ready"] - r["due"]) for r in dlv]),
        "delivery_late_p90": _pct([max(0.0, r["ready"] - r["due"]) for r in dlv], 90),
        "rider_wait_mean": _mean(rider_wait),
        "rider_wait_p90": _pct(rider_wait, 90),
        "rider_wait_share": _mean([1.0 if x > 0 else 0.0 for x in rider_wait]),
        "food_idle_mean": _mean(food_idle),
        "food_idle_p90": _pct(food_idle, 90),
        "delivery_e2e_mean": _mean([r["pickup"] - r["placed"] for r in dlv if r.get("pickup") is not None]),
    }


def clean(d: dict) -> dict:
    """JSON-safe copy (NaN -> None)."""
    return {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in d.items()}

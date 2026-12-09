"""Train and evaluate the quantile prep-time model on simulator data.

    python -m sim.train_prep_model --train-seeds 40 --test-seeds 10

Label = time from order placement to ready. Features are captured at order creation
(what the hub would know then). Reports MAE of p50 and empirical p80 coverage for the
standard-time baseline vs the learned model on held-out seeds. With a real outlet,
replace the simulator with the hub's event log (/api/events).
"""

from __future__ import annotations

import argparse

import numpy as np

from kitchen_core.ml import FEATURES, fit
from kitchen_core.predict import Predictor
from kitchen_core.scenarios import get_scenario

from .model import KitchenSim


class CapturingPredictor(Predictor):
    """Records the features + baseline prediction at an order's first prediction (its creation)."""

    def __init__(self):
        super().__init__()
        self.captured: dict[str, tuple[dict, float, float]] = {}

    def predict(self, order, order_tasks, backlog_sec, n_workers, now):
        p50, p80 = super().predict(order, order_tasks, backlog_sec, n_workers, now)
        if order.id not in self.captured:
            self.captured[order.id] = (self.features(order, order_tasks, backlog_sec, n_workers, now), p50, p80)
        return p50, p80


def collect(scenarios, seeds, policy="hub"):
    X, y, base = [], [], []
    for sc_name in scenarios:
        for seed in seeds:
            sim = KitchenSim(get_scenario(sc_name), policy, seed)
            cap = CapturingPredictor()
            sim.state.predictor = cap
            res = sim.run()
            for r in res.records:
                if r.ready is None or r.id not in cap.captured:
                    continue
                f, p50, p80 = cap.captured[r.id]
                X.append([f[k] for k in FEATURES])
                y.append(r.ready - r.placed)
                base.append((p50, p80))
    return np.array(X), np.array(y), np.array(base)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--train-seeds", type=int, default=30)
    ap.add_argument("--test-seeds", type=int, default=8)
    ap.add_argument("--scenarios", default="normal_lunch,delivery_surge,staff_sick,catering")
    ap.add_argument("--out", default="models/prep_time.pkl")
    a = ap.parse_args(argv)
    scs = a.scenarios.split(",")
    Xtr, ytr, _ = collect(scs, range(1, a.train_seeds + 1))
    Xte, yte, base = collect(scs, range(10_000, 10_000 + a.test_seeds))
    model = fit(Xtr, ytr)
    pred = np.array([model(dict(zip(FEATURES, row))) for row in Xte])

    def report(name, p50, p80):
        print(f"{name:>16}: MAE(p50) = {np.mean(np.abs(p50 - yte)):6.1f} s   "
              f"bias = {np.mean(p50 - yte):+6.1f} s   p80 coverage = {np.mean(yte <= p80):.0%}")

    print(f"train orders: {len(ytr)}, test orders: {len(yte)}")
    report("standard times", base[:, 0], base[:, 1])
    report("quantile GBM", pred[:, 0], pred[:, 1])
    model.save(a.out)
    print(f"saved -> {a.out}  (use: Predictor(model=QuantileModel.load(path)))")


if __name__ == "__main__":
    main()

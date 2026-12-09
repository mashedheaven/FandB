"""Phase 4: learned prep-time predictor (quantile gradient boosting).

Cold start uses recipe standard times (``Predictor`` default). Once completion events
exist (2-4 weeks in a real outlet, or simulator runs for prototyping), fit p50/p80
quantile models on order-level features and plug them into ``Predictor.model``.
"""

from __future__ import annotations

import pickle
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FEATURES = ["n_items", "n_distinct", "critical_path", "total_work", "backlog_sec", "n_workers", "delivery", "hour"]


@dataclass
class QuantileModel:
    p50: object
    p80: object

    def __call__(self, f: dict) -> tuple[float, float]:
        x = np.array([[f[k] for k in FEATURES]])
        a, b = float(self.p50.predict(x)[0]), float(self.p80.predict(x)[0])
        return max(a, 1.0), max(a, b)

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(self, f)

    @staticmethod
    def load(path: str | Path) -> "QuantileModel":
        # only load model files you produced yourself (pickle executes code)
        with open(path, "rb") as f:
            return pickle.load(f)


def fit(X: np.ndarray, y: np.ndarray) -> QuantileModel:
    from sklearn.ensemble import HistGradientBoostingRegressor

    kw = dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=40)
    p50 = HistGradientBoostingRegressor(loss="quantile", quantile=0.5, **kw).fit(X, y)
    p80 = HistGradientBoostingRegressor(loss="quantile", quantile=0.8, **kw).fit(X, y)
    return QuantileModel(p50, p80)

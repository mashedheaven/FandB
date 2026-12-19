"""Holding bins: prepared stock with a shelf life (tapioca pearls, brewed tea, cheese foam).

In a bubble tea shop the biggest manual workload that *isn't* making the drink is
keeping these bins topped up: pearls take ~40 min (boil + rest) and expire after a few
hours, tea is brewed in batches, toppings tubs need refilling. Running out stalls every
drink that needs the item; cooking too early wastes it.

Each bin keeps FIFO batches ``[qty, made_at]``, expires portions older than
``max_hold_sec``, and estimates its consumption rate (blending a prior with a sliding
window) so the policy can trigger prep orders either:

* ``reactive``  - static reorder point: start a batch when the inventory position (on
  hand + batches already cooking) drops to ``reorder_portions`` - "cook more when the pot
  looks low", what most small shops do today;
* ``forecast``  - dynamic reorder point: start a batch when the inventory position will
  not cover forecast consumption over the prep lead time plus a buffer.

Both modes may use up to ``max_parallel`` batches at once (e.g. two pots), so the only
difference between them is the reorder point.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Optional

from .menu import TaskTemplate


@dataclass
class HoldingBin:
    item: str
    label: str
    station: str                     # where the bin sits (toppings / tea_bar)
    max_hold_sec: float
    batch_size: float
    prep: tuple[TaskTemplate, ...]   # task chain that produces one batch
    reorder_portions: float = 5.0    # reactive trigger
    safety_portions: float = 3.0     # forecast trigger keeps at least this many
    max_parallel: int = 1            # batches that may cook at once (pots / brewers)
    expected_rate: float = 0.0       # prior consumption, portions per second
    rate_window: float = 900.0
    batches: list[list[float]] = field(default_factory=list)   # FIFO [qty, made_at]
    # stats
    wasted: float = 0.0
    consumed: float = 0.0
    made: int = 0
    empty_sec: float = 0.0
    _empty_since: Optional[float] = None
    _events: deque = field(default_factory=deque)   # (t, qty) consumption events
    _t0: Optional[float] = None

    # ------------------------------------------------------------------ stock
    @property
    def qty(self) -> float:
        return sum(q for q, _ in self.batches)

    def oldest_age(self, now: float) -> Optional[float]:
        return now - self.batches[0][1] if self.batches else None

    def expires_in(self, now: float) -> Optional[float]:
        return self.max_hold_sec - self.oldest_age(now) if self.batches else None

    def take(self, qty: float, now: float) -> bool:
        """Consume ``qty`` portions FIFO. All-or-nothing."""
        if qty <= 0:
            return True
        if self.qty + 1e-9 < qty:
            return False
        left = qty
        while left > 1e-9 and self.batches:
            b = self.batches[0]
            use = min(b[0], left)
            b[0] -= use
            left -= use
            if b[0] <= 1e-9:
                self.batches.pop(0)
        self.consumed += qty
        self._events.append((now, qty))
        self._mark_empty(now)
        return True

    def give_back(self, qty: float, now: float) -> None:
        """Return reserved portions (task declined/cancelled before it was made)."""
        if qty <= 0:
            return
        if self.batches:
            self.batches[0][0] += qty
        else:
            self.batches.append([qty, now])
        self.consumed -= qty
        self._mark_empty(now)

    def add_batch(self, now: float, qty: Optional[float] = None) -> None:
        self.batches.append([float(qty if qty is not None else self.batch_size), now])
        self.made += 1
        self._mark_empty(now)

    def expire(self, now: float) -> float:
        """Discard portions older than the shelf life; returns the amount wasted."""
        wasted = 0.0
        while self.batches and now - self.batches[0][1] > self.max_hold_sec:
            wasted += self.batches.pop(0)[0]
        self.wasted += wasted
        self._mark_empty(now)
        return wasted

    def _mark_empty(self, now: float) -> None:
        if self.qty < 1.0 - 1e-9:
            if self._empty_since is None:
                self._empty_since = now
        elif self._empty_since is not None:
            self.empty_sec += now - self._empty_since
            self._empty_since = None

    def empty_seconds(self, now: float) -> float:
        return self.empty_sec + (now - self._empty_since if self._empty_since is not None else 0.0)

    # ------------------------------------------------------------------ forecasting
    def rate(self, now: float) -> float:
        """Portions/s: prior blended with the observed sliding-window rate."""
        if self._t0 is None:
            self._t0 = now
        while self._events and now - self._events[0][0] > self.rate_window:
            self._events.popleft()
        span = min(self.rate_window, max(now - self._t0, 1.0))
        observed = sum(q for _, q in self._events) / span
        w = min(1.0, span / self.rate_window)
        return (1 - w) * self.expected_rate + w * observed

    def lead_time(self) -> float:
        """Standard time for one batch along its prep chain (hands + equipment)."""
        finish: dict[str, float] = {}
        for t in self.prep:
            finish[t.key] = max((finish[a] for a in t.after), default=0.0) + t.hands_sec + t.machine_sec
        return max(finish.values(), default=0.0)

    def time_to_empty(self, now: float) -> float:
        r = self.rate(now)
        return self.qty / r if r > 1e-9 else float("inf")

    def needs_prep(self, now: float, mode: str, open_batches: int, buffer: float) -> bool:
        if open_batches >= self.max_parallel:
            return False
        position = self.qty + open_batches * self.batch_size
        if mode == "forecast":
            need = self.rate(now) * (self.lead_time() + buffer)
            return position - need <= self.safety_portions
        return position <= self.reorder_portions      # reactive: static reorder point

    def snapshot(self, now: float) -> dict:
        tte = self.time_to_empty(now)
        return {
            "item": self.item, "label": self.label, "station": self.station,
            "qty": round(self.qty, 1), "batch_size": self.batch_size,
            "fill": round(min(1.0, self.qty / self.batch_size), 3) if self.batch_size else 0.0,
            "time_to_empty": None if tte == float("inf") else round(tte),
            "expires_in": None if self.expires_in(now) is None else round(self.expires_in(now)),
            "wasted": round(self.wasted, 1), "made": self.made,
            "empty_sec": round(self.empty_seconds(now)),
        }

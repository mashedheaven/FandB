"""Scenario library + deterministic order stream.

Orders are pre-generated from a seed so that (a) every policy sees exactly the same
customers (common random numbers) and (b) the SimPy lab and the Docker SIL restaurant
replay the *same* order stream, allowing sim-vs-SIL consistency checks.

Virtual time 0 = 11:00. A lunch service is 11:00-14:30 (12,600 s).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

from .menu import COMBOS, DEFAULT_MENU
from .models import Channel, Equipment, Worker

SERVICE_START_HOUR = 11.0


# --------------------------------------------------------------------------- roster
def default_roster(n: int = 5) -> list[Worker]:
    base = [
        Worker("w1", "Grill", {"grill", "assembly", "pack"}, "grill", zone="raw"),
        Worker("w2", "Fry", {"fry", "assembly", "pack", "drinks"}, "fry"),
        Worker("w3", "Assembly A", {"assembly", "pack", "drinks", "fry"}, "assembly"),
        Worker("w4", "Front / Pack", {"pack", "drinks", "assembly"}, "pack"),
        Worker("w5", "Assembly B", {"assembly", "pack", "drinks", "grill", "fry"}, "assembly"),
        Worker("w6", "Drinks", {"drinks", "pack"}, "drinks"),
        Worker("w7", "Floater", {"grill", "fry", "assembly", "pack", "drinks"}, "assembly"),
    ]
    return [Worker(w.id, w.name, set(w.skills), w.home_station, w.zone) for w in base[:n]]


def default_equipment() -> list[Equipment]:
    return [Equipment("fryer", 6), Equipment("grill", 6)]


# --------------------------------------------------------------------------- demand
def lunch_rate(t: float, base: float = 30.0, peak: float = 110.0, peak_at: float = 5400.0, width: float = 2700.0) -> float:
    """Orders per hour at virtual time t (seconds since 11:00). Peak ~12:30."""
    return base + (peak - base) * math.exp(-0.5 * ((t - peak_at) / width) ** 2)


BASKETS: list[tuple[float, list[str]]] = [
    (0.22, ["burger_meal"]),
    (0.14, ["chicken_meal"]),
    (0.08, ["nugget_meal"]),
    (0.10, ["burger"]),
    (0.10, ["fries"]),               # the "small order" case
    (0.06, ["drink"]),
    (0.05, ["sundae"]),
    (0.08, ["burger_meal", "chicken_meal"]),
    (0.06, ["burger_meal", "burger_meal", "nugget_meal"]),
    (0.06, ["fries", "drink"]),
    (0.05, ["chicken_burger", "nuggets", "drink", "drink"]),
]


@dataclass
class OrderSpec:
    seq: int
    t: float                     # placement time
    channel: Channel
    items: list[tuple[str, int]]
    rider_eta_offset: Optional[float] = None    # delivery: platform ETA at placement
    rider_actual_offset: Optional[float] = None # delivery: true arrival
    promise_offset: Optional[float] = None      # in-store: promised pickup
    note: str = ""

    @property
    def n_units(self) -> int:
        return sum(q for _, q in self.items)

    def to_wire(self) -> dict:
        return {
            "seq": self.seq, "t": self.t, "channel": self.channel.value, "items": self.items,
            "rider_eta_offset": self.rider_eta_offset, "rider_actual_offset": self.rider_actual_offset,
            "promise_offset": self.promise_offset, "note": self.note,
        }


def promise_offset(n_units: int) -> float:
    return 240.0 + 30.0 * n_units


def _merge(lines: list[str]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for line in lines:
        for item in COMBOS.get(line, [line]):
            counts[item] = counts.get(item, 0) + 1
    return sorted(counts.items())


@dataclass
class ScenarioEvent:
    t: float
    kind: str        # worker_off | worker_on | equipment_down | equipment_up | stockout | network_drop | network_up
    params: dict = field(default_factory=dict)


@dataclass
class Scenario:
    name: str
    description: str
    duration: float = 12600.0
    n_workers: int = 5
    delivery_share: Callable[[float], float] = lambda t: 0.35
    rate: Callable[[float], float] = lunch_rate
    events: list[ScenarioEvent] = field(default_factory=list)
    extra_orders: list[dict] = field(default_factory=list)  # {"t", "channel", "items", "count"}
    rider_eta_mean: float = 600.0

    def roster(self) -> list[Worker]:
        return default_roster(self.n_workers)

    def equipment(self) -> list[Equipment]:
        return default_equipment()


def generate_orders(sc: Scenario, seed: int) -> list[OrderSpec]:
    """Non-homogeneous Poisson arrivals via thinning, with independent RNG streams."""
    ss = np.random.SeedSequence([seed, 7919])
    arr_rng, mix_rng, rider_rng = (np.random.default_rng(s) for s in ss.spawn(3))
    lam_max = max(sc.rate(t) for t in np.arange(0, sc.duration, 60.0)) / 3600.0
    probs = np.array([p for p, _ in BASKETS]); probs /= probs.sum()
    specs: list[OrderSpec] = []
    t = 0.0
    while True:
        t += arr_rng.exponential(1.0 / lam_max)
        if t >= sc.duration:
            break
        u = arr_rng.random()
        # draw mix/rider variables even for rejected points to keep streams aligned across scenarios
        b = mix_rng.choice(len(BASKETS), p=probs)
        ch_u = mix_rng.random()
        sub_u = mix_rng.random()
        eta = rider_rng.gamma(4.0, sc.rider_eta_mean / 4.0)
        actual = max(60.0, eta + rider_rng.normal(0.0, 90.0))
        if u >= sc.rate(t) / 3600.0 / lam_max:
            continue
        items = _merge(BASKETS[b][1])
        if ch_u < sc.delivery_share(t):
            ch = Channel.GRABFOOD if sub_u < 0.72 else Channel.FOODPANDA
            specs.append(OrderSpec(0, t, ch, items, rider_eta_offset=float(eta), rider_actual_offset=float(actual)))
        else:
            ch = Channel.COUNTER if sub_u < 0.4 else (Channel.KIOSK if sub_u < 0.8 else Channel.QR)
            n = sum(q for _, q in items)
            specs.append(OrderSpec(0, t, ch, items, promise_offset=promise_offset(n)))
    for extra in sc.extra_orders:
        for k in range(extra.get("count", 1)):
            tt = extra["t"] + k * extra.get("spacing", 0.0)
            ch = Channel(extra["channel"])
            items = [tuple(x) for x in extra["items"]]
            n = sum(q for _, q in items)
            if ch.is_delivery:
                eta = float(rider_rng.gamma(4.0, sc.rider_eta_mean / 4.0))
                specs.append(OrderSpec(0, tt, ch, items, rider_eta_offset=eta,
                                       rider_actual_offset=max(60.0, eta + float(rider_rng.normal(0, 90))), note=extra.get("note", "")))
            else:
                specs.append(OrderSpec(0, tt, ch, items, promise_offset=extra.get("promise", promise_offset(n)), note=extra.get("note", "")))
    specs.sort(key=lambda s: s.t)
    for i, s in enumerate(specs):
        s.seq = i + 1
    return specs


# --------------------------------------------------------------------------- library
def _surge(t: float) -> float:
    return 0.60 if 4500 <= t < 7200 else 0.30


SCENARIOS: dict[str, Scenario] = {
    s.name: s
    for s in [
        Scenario("normal_lunch", "Baseline lunch peak, 35% delivery, 5 staff"),
        Scenario("delivery_surge", "Rain: delivery share 30% -> 60% for 45 min from 12:15",
                 delivery_share=_surge),
        Scenario("staff_sick", "One fewer worker all service", n_workers=4,
                 rate=lambda t: lunch_rate(t, base=25, peak=85)),
        Scenario("fryer_down", "Three of six fryer baskets down 12:00-12:20",
                 events=[ScenarioEvent(3600, "equipment_capacity", {"type": "fryer", "delta": -3}),
                         ScenarioEvent(4800, "equipment_capacity", {"type": "fryer", "delta": 3})]),
        Scenario("catering", "A 40-item counter order at 12:15",
                 extra_orders=[{"t": 4500, "channel": "counter",
                                "items": [["burger", 15], ["fries", 15], ["drink", 10]],
                                "promise": 1500, "note": "catering"}]),
        Scenario("stockout", "Beef patties run out at 12:30 (auto-86)",
                 events=[ScenarioEvent(5400, "stockout", {"ingredient": "beef_patty"})]),
        Scenario("network_drop", "Hub unreachable for 3 min at 12:20 (SIL only; no-op in SimPy)",
                 events=[ScenarioEvent(4800, "network_drop", {"duration": 180})]),
        Scenario("platform_glitch", "Burst of 30 delayed delivery orders at 12:40",
                 extra_orders=[{"t": 6000, "channel": "grabfood", "items": [["burger", 1], ["fries", 1], ["drink", 1]],
                                "count": 30, "spacing": 6.0, "note": "glitch"}]),
        Scenario("quiet", "Off-peak sanity check", rate=lambda t: 25.0, duration=3600.0),
    ]
}


def get_scenario(name: str) -> Scenario:
    if name not in SCENARIOS:
        raise KeyError(f"unknown scenario {name!r}; choose from {sorted(SCENARIOS)}")
    return SCENARIOS[name]


def order_from_spec(spec: OrderSpec, order_id: str, now: float, handoff_buffer: float = 60.0):
    """Build a hub/sim Order from a spec placed at ``now``."""
    from .models import Order, OrderItem

    items = [OrderItem(m, q) for m, q in spec.items]
    if spec.channel.is_delivery:
        eta = now + (spec.rider_eta_offset or 600.0)
        return Order(order_id, spec.channel, items, placed_at=now, due_at=eta - handoff_buffer,
                     rider_eta=eta, short_code=f"{spec.seq:03d}")
    return Order(order_id, spec.channel, items, placed_at=now,
                 due_at=now + (spec.promise_offset or promise_offset(spec.n_units)), short_code=f"{spec.seq:03d}")

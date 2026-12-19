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

from . import boba
from .holding import HoldingBin
from .inventory import Inventory, boba_inventory, default_inventory
from .menu import COMBOS, DEFAULT_MENU, MenuItem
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
    items: list[tuple]           # (menu_id, qty) or (menu_id, qty, mods)
    rider_eta_offset: Optional[float] = None    # delivery: platform ETA at placement
    rider_actual_offset: Optional[float] = None # delivery: true arrival
    promise_offset: Optional[float] = None      # in-store: promised pickup
    note: str = ""

    @property
    def n_units(self) -> int:
        return sum(it[1] for it in self.items)

    def to_wire(self) -> dict:
        return {
            "seq": self.seq, "t": self.t, "channel": self.channel.value, "items": [list(it) for it in self.items],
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
    start_hour: float = SERVICE_START_HOUR      # wall-clock hour at virtual t = 0
    sampler: Optional[Callable] = None          # rng -> list of (menu_id, qty[, mods]) for one order
    promise: Callable[[int], float] = None      # n_units -> promised seconds (in-store)
    shop: str = "burger"

    def __post_init__(self):
        if self.promise is None:
            self.promise = promise_offset

    def roster(self) -> list[Worker]:
        return default_roster(self.n_workers)

    def equipment(self) -> list[Equipment]:
        return default_equipment()

    def menu_items(self) -> dict[str, MenuItem]:
        return DEFAULT_MENU

    def holding(self, t0: float = 0.0) -> dict[str, HoldingBin]:
        return {}

    def inventory(self) -> Inventory:
        return default_inventory()

    def stations(self) -> list[str]:
        """Physical stations, left to right along the line (for markers and the glass scene)."""
        return ["grill", "fry", "assembly", "drinks", "pack"]


@dataclass
class BobaScenario(Scenario):
    """Bubble tea shop: customised cups, holding bins (pearls, tea), 3-person team."""

    n_workers: int = 3
    start_hour: float = 13.0
    shop: str = "boba"
    delivery_share: Callable[[float], float] = lambda t: 0.40

    def __post_init__(self):
        if self.sampler is None:
            self.sampler = boba.sample_order
        if self.promise is None:
            self.promise = boba.boba_promise

    def roster(self) -> list[Worker]:
        return boba.boba_roster(self.n_workers)

    def equipment(self) -> list[Equipment]:
        return boba.boba_equipment()

    def menu_items(self) -> dict[str, MenuItem]:
        return boba.BOBA_MENU

    def holding(self, t0: float = 0.0) -> dict[str, HoldingBin]:
        return boba.boba_holding(t0)

    def inventory(self) -> Inventory:
        return boba_inventory()

    def stations(self) -> list[str]:
        return ["prep", "tea_bar", "toppings", "sealer", "pack", "pos"]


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
        items = sc.sampler(mix_rng) if sc.sampler else _merge(BASKETS[b][1])
        if ch_u < sc.delivery_share(t):
            ch = Channel.GRABFOOD if sub_u < 0.72 else Channel.FOODPANDA
            specs.append(OrderSpec(0, t, ch, items, rider_eta_offset=float(eta), rider_actual_offset=float(actual)))
        else:
            ch = Channel.COUNTER if sub_u < 0.4 else (Channel.KIOSK if sub_u < 0.8 else Channel.QR)
            n = sum(it[1] for it in items)
            specs.append(OrderSpec(0, t, ch, items, promise_offset=sc.promise(n)))
    for extra in sc.extra_orders:
        for k in range(extra.get("count", 1)):
            tt = extra["t"] + k * extra.get("spacing", 0.0)
            ch = Channel(extra["channel"])
            items = [tuple(x) for x in extra["items"]]
            n = sum(it[1] for it in items)
            if ch.is_delivery:
                eta = float(rider_rng.gamma(4.0, sc.rider_eta_mean / 4.0))
                specs.append(OrderSpec(0, tt, ch, items, rider_eta_offset=eta,
                                       rider_actual_offset=max(60.0, eta + float(rider_rng.normal(0, 90))), note=extra.get("note", "")))
            else:
                specs.append(OrderSpec(0, tt, ch, items, promise_offset=extra.get("promise", sc.promise(n)), note=extra.get("note", "")))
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
        # ---- bubble tea shop
        BobaScenario("boba_afternoon", "Bubble tea 13:00-17:00, after-school peak ~70 orders/h at 15:30, 40% delivery, 3 staff",
                     duration=14400.0, rate=lambda t: lunch_rate(t, base=20, peak=70, peak_at=9000, width=2700)),
        BobaScenario("boba_rush", "Bubble tea after-school rush 15:00-16:30, peak ~80 orders/h (live demo)",
                     duration=5400.0, start_hour=15.0, rate=lambda t: lunch_rate(t, base=35, peak=80, peak_at=2700, width=1200)),
        BobaScenario("boba_sealer_jam", "Bubble tea afternoon; cup sealer jams 15:00-15:12",
                     duration=14400.0, rate=lambda t: lunch_rate(t, base=20, peak=70, peak_at=9000, width=2700),
                     events=[ScenarioEvent(7200, "equipment_down", {"type": "sealer"}),
                             ScenarioEvent(7920, "equipment_up", {"type": "sealer"})]),
        BobaScenario("boba_pearls_burnt", "Bubble tea afternoon; a pot of pearls is ruined at 14:45 (bin emptied)",
                     duration=14400.0, rate=lambda t: lunch_rate(t, base=20, peak=70, peak_at=9000, width=2700),
                     events=[ScenarioEvent(6300, "bin_empty", {"item": "pearls"})]),
        BobaScenario("boba_quiet", "Bubble tea off-peak sanity check", duration=3600.0, rate=lambda t: 25.0),
    ]
}


def get_scenario(name: str) -> Scenario:
    if name not in SCENARIOS:
        raise KeyError(f"unknown scenario {name!r}; choose from {sorted(SCENARIOS)}")
    return SCENARIOS[name]


def order_from_spec(spec: OrderSpec, order_id: str, now: float, handoff_buffer: float = 60.0,
                    promise: Callable[[int], float] | None = None):
    """Build a hub/sim Order from a spec placed at ``now``."""
    from .models import Order, OrderItem

    items = [OrderItem(it[0], it[1], dict(it[2]) if len(it) > 2 and it[2] else {}) for it in spec.items]
    if spec.channel.is_delivery:
        eta = now + (spec.rider_eta_offset or 600.0)
        return Order(order_id, spec.channel, items, placed_at=now, due_at=eta - handoff_buffer,
                     rider_eta=eta, short_code=f"{spec.seq:03d}")
    return Order(order_id, spec.channel, items, placed_at=now,
                 due_at=now + (spec.promise_offset or (promise or promise_offset)(spec.n_units)), short_code=f"{spec.seq:03d}")

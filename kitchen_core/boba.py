"""Bubble tea shop: menu, per-cup recipes, prep bins, roster and equipment.

A bubble tea cup is a small custom build: toppings scooped into the serving cup, tea /
milk / sugar / ice built in a shaker cup, machine-shaken, poured, then sealed. Every cup
differs by size, sugar level, ice level and toppings, which is exactly where mistakes
happen when staff work from memory or a paper ticket - and why a hands-free display
showing "this cup: L, 50% sugar, less ice, pearls" is useful.

All standard times are placeholders: replace them with time-and-motion data.
"""

from __future__ import annotations

from typing import Optional

import numpy as np

from .holding import HoldingBin
from .menu import MenuItem, TaskTemplate
from .models import Equipment, Worker

SIZES = {"M": "Medium", "L": "Large"}
SUGAR_LEVELS = [0, 25, 50, 75, 100]
ICE_LEVELS = {"none": "No ice", "less": "Less ice", "regular": "Regular ice", "hot": "Hot"}
# topping -> (display name, holding bin)
TOPPINGS: dict[str, tuple[str, str]] = {
    "pearls": ("Pearls", "pearls"),
    "grass_jelly": ("Grass jelly", "grass_jelly"),
    "pudding": ("Pudding", "pudding"),
    "coconut_jelly": ("Coconut jelly", "coconut_jelly"),
    "popping_boba": ("Popping boba", "popping_boba"),
    "cheese_foam": ("Cheese foam", "cheese_foam"),
}


def T(key: str, type: str, family: str, station: str, hands: float, machine: float = 0.0,
      equipment: Optional[str] = None, after: tuple[str, ...] = (), label: str = "",
      consumes: Optional[dict] = None, batch_cap: int = 1) -> TaskTemplate:
    return TaskTemplate(key, type, family, station, hands, machine, equipment, "rte", batch_cap,
                        after, label, consumes or {})


def _size_k(m: dict) -> float:
    return 1.4 if m.get("size") == "L" else 1.0


def describe(item: MenuItem, m: dict) -> str:
    parts = [m.get("size", "M"), item.name]
    if "sugar" in m:
        parts.append(f"{m['sugar']}% sugar")
    if m.get("ice"):
        parts.append(ICE_LEVELS.get(m["ice"], m["ice"]))
    tops = [TOPPINGS[t][0] for t in m.get("toppings", []) if t in TOPPINGS]
    if tops:
        parts.append("+" + " +".join(tops))
    return " · ".join(parts)


def chips(m: dict) -> list[dict]:
    out = [{"k": "size", "v": m.get("size", "M")}]
    if "sugar" in m:
        out.append({"k": "sugar", "v": f"{m['sugar']}%"})
    if m.get("ice"):
        out.append({"k": "ice", "v": ICE_LEVELS.get(m["ice"], m["ice"])})
    out += [{"k": "topping", "v": TOPPINGS[t][0]} for t in m.get("toppings", []) if t in TOPPINGS]
    return out


def _topping_step(m: dict, extra_label: str = "", extra_sec: float = 0.0, extra_consumes: Optional[dict] = None):
    tops = [t for t in m.get("toppings", []) if t in TOPPINGS and t != "cheese_foam"]
    if not tops and not extra_label:
        return None
    k = _size_k(m)
    consumes = {TOPPINGS[t][1]: k for t in tops}
    consumes.update(extra_consumes or {})
    names = ([extra_label] if extra_label else []) + [TOPPINGS[t][0] for t in tops]
    return T("top", "add_toppings", "topping", "toppings", 6 + 5 * len(tops) + extra_sec,
             label="Scoop " + " + ".join(names), consumes=consumes)


def _finish(m: dict, steps: list, pour_after: tuple[str, ...]) -> tuple[TaskTemplate, ...]:
    steps.append(T("pour", "pour_cup", "tea", "tea_bar", 8, after=pour_after, label="Pour into cup"))
    if "cheese_foam" in m.get("toppings", []):
        steps.append(T("foam", "add_cheese_foam", "topping", "toppings", 10, after=("pour",),
                       label="Top with cheese foam", consumes={"cheese_foam": _size_k(m)}))
        steps.append(T("lid", "dome_lid", "seal", "sealer", 5, after=("foam",), label="Dome lid + label check"))
    else:
        steps.append(T("seal", "seal_cup", "seal", "sealer", 3, 4, "sealer", after=("pour",), label="Seal cup"))
    return tuple(steps)


def tea_recipe(base_label: str, tea_bin: Optional[str], build_sec: float = 18.0, extra: str = ""):
    """Milk teas / fruit teas: toppings || build -> shake -> pour -> seal."""

    def recipe(m: dict) -> tuple[TaskTemplate, ...]:
        k = _size_k(m)
        hot = m.get("ice") == "hot"
        steps: list = []
        top = _topping_step(m)
        if top:
            steps.append(top)
        sugar = f"{m.get('sugar', 50)}% sugar"
        ice = ICE_LEVELS.get(m.get("ice", "regular"), "")
        steps.append(T("build", "build_drink", "tea", "tea_bar", build_sec * (1.1 if k > 1 else 1.0),
                       label=f"{base_label}{extra}: {sugar}, {ice}".strip(),
                       consumes={tea_bin: k} if tea_bin else {}))
        if hot:
            pour_after = ("build",)
        else:
            steps.append(T("shake", "shake", "shake", "tea_bar", 5, 12, "shaker", after=("build",), label="Shake (machine)"))
            pour_after = ("shake",)
        if top:
            pour_after = pour_after + ("top",)
        return _finish(m, steps, pour_after)

    return recipe


def brown_sugar_recipe(m: dict) -> tuple[TaskTemplate, ...]:
    """Brown sugar boba milk: syrup 'tiger stripes' + pearls, fresh milk, no shaking."""
    steps: list = [_topping_step(m, extra_label="Brown sugar wall", extra_sec=10)]
    steps.append(T("build", "build_drink", "tea", "tea_bar", 12,
                   label=f"Fresh milk + {ICE_LEVELS.get(m.get('ice', 'regular'), '')}"))
    return _finish(m, steps, ("build", "top"))


def smoothie_recipe(m: dict) -> tuple[TaskTemplate, ...]:
    steps: list = []
    top = _topping_step(m)
    if top:
        steps.append(top)
    steps.append(T("build", "build_drink", "tea", "tea_bar", 15, label=f"Mango + ice + {m.get('sugar', 50)}% sugar"))
    steps.append(T("blend", "blend", "blend", "tea_bar", 4, 35, "blender", after=("build",), label="Blend (machine)"))
    return _finish(m, steps, ("blend",) + (("top",) if top else ()))


DEFAULT_TEA_MODS = {"size": "M", "sugar": 50, "ice": "regular", "toppings": []}

BOBA_MENU: dict[str, MenuItem] = {
    i.id: i
    for i in [
        MenuItem("classic_milk_tea", "Classic Milk Tea", recipe=tea_recipe("Black tea + milk", "black_tea"),
                 default_mods={**DEFAULT_TEA_MODS, "toppings": ["pearls"]}, describe=describe, chips=chips,
                 ingredients={"cup": 1, "milk": 1}, price=4.2, category="milk tea"),
        MenuItem("brown_sugar_milk", "Brown Sugar Boba Milk", recipe=brown_sugar_recipe,
                 default_mods={"size": "M", "ice": "regular", "toppings": ["pearls"]}, describe=describe, chips=chips,
                 ingredients={"cup": 1, "milk": 1}, price=5.5, category="milk"),
        MenuItem("jasmine_milk_tea", "Jasmine Green Milk Tea", recipe=tea_recipe("Jasmine tea + milk", "jasmine_tea"),
                 default_mods=dict(DEFAULT_TEA_MODS), describe=describe, chips=chips,
                 ingredients={"cup": 1, "milk": 1}, price=4.4, category="milk tea"),
        MenuItem("taro_milk_tea", "Taro Milk Tea", recipe=tea_recipe("Taro paste + black tea + milk", "black_tea", 26),
                 default_mods=dict(DEFAULT_TEA_MODS), describe=describe, chips=chips,
                 ingredients={"cup": 1, "milk": 1, "taro_paste": 1}, price=5.2, category="milk tea"),
        MenuItem("passion_fruit_tea", "Passion Fruit Green Tea", recipe=tea_recipe("Jasmine tea + passion fruit", "jasmine_tea", 24),
                 default_mods={**DEFAULT_TEA_MODS, "toppings": ["popping_boba"]}, describe=describe, chips=chips,
                 ingredients={"cup": 1, "passion_fruit": 1}, price=4.8, category="fruit tea"),
        MenuItem("matcha_latte", "Matcha Latte", recipe=tea_recipe("Whisk matcha + milk", None, 28),
                 default_mods=dict(DEFAULT_TEA_MODS), describe=describe, chips=chips,
                 ingredients={"cup": 1, "milk": 1, "matcha": 1}, price=5.4, category="latte"),
        MenuItem("mango_smoothie", "Mango Smoothie", recipe=smoothie_recipe,
                 default_mods={"size": "M", "sugar": 50, "toppings": []}, describe=describe, chips=chips,
                 ingredients={"cup": 1, "mango": 1}, price=5.8, category="smoothie"),
    ]
}

MENU_WEIGHTS = {"classic_milk_tea": 0.27, "brown_sugar_milk": 0.20, "jasmine_milk_tea": 0.12, "taro_milk_tea": 0.10,
                "passion_fruit_tea": 0.13, "matcha_latte": 0.08, "mango_smoothie": 0.10}


# --------------------------------------------------------------------------- prep bins
def _cook_pearls() -> tuple[TaskTemplate, ...]:
    return (T("cook", "cook_pearls", "prep", "prep", 90, 1500, "pearl_pot", label="Cook tapioca pearls (boil 25 min)"),
            T("rest", "rest_pearls", "prep", "prep", 60, 900, after=("cook",), label="Rinse, brown-sugar soak (rest 15 min)"))


def _brew(tea: str, name: str) -> tuple[TaskTemplate, ...]:
    return (T("brew", f"brew_{tea}", "prep", "prep", 60, 600, "tea_brewer", label=f"Brew {name} (10 min)"),
            T("strain", f"strain_{tea}", "prep", "prep", 45, after=("brew",), label=f"Strain {name} into urn"))


def _refill(item: str, name: str) -> tuple[TaskTemplate, ...]:
    return (T("refill", f"refill_{item}", "topping", "toppings", 45, label=f"Refill {name} (new tub)"),)


def boba_holding(t0: float = 0.0) -> dict[str, HoldingBin]:
    bins = [
        HoldingBin("pearls", "Tapioca pearls", "toppings", max_hold_sec=4 * 3600, batch_size=80,
                   prep=_cook_pearls(), reorder_portions=30, safety_portions=6, max_parallel=2,
                   expected_rate=70 / 3600),
        HoldingBin("black_tea", "Black tea", "tea_bar", max_hold_sec=4 * 3600, batch_size=40,
                   prep=_brew("black_tea", "black tea"), reorder_portions=6, safety_portions=4, max_parallel=2,
                   expected_rate=50 / 3600),
        HoldingBin("jasmine_tea", "Jasmine green tea", "tea_bar", max_hold_sec=4 * 3600, batch_size=30,
                   prep=_brew("jasmine_tea", "jasmine tea"), reorder_portions=5, safety_portions=3, max_parallel=1,
                   expected_rate=30 / 3600),
        HoldingBin("cheese_foam", "Cheese foam", "toppings", max_hold_sec=2 * 3600, batch_size=20,
                   prep=(T("whip", "whip_cheese_foam", "prep", "prep", 240, label="Whip cheese foam (4 min)"),),
                   reorder_portions=3, safety_portions=2, expected_rate=8 / 3600),
    ]
    for item, name, rate in [("grass_jelly", "grass jelly", 6), ("pudding", "pudding", 6),
                             ("coconut_jelly", "coconut jelly", 5), ("popping_boba", "popping boba", 12)]:
        bins.append(HoldingBin(item, name.capitalize(), "toppings", max_hold_sec=8 * 3600, batch_size=30,
                               prep=_refill(item, name), reorder_portions=3, safety_portions=2,
                               expected_rate=rate / 3600))
    out = {b.item: b for b in bins}
    # opening stock: made before the shop opened
    out["pearls"].add_batch(t0 - 1200, 80)
    out["black_tea"].add_batch(t0 - 600, 40)
    out["jasmine_tea"].add_batch(t0 - 600, 30)
    out["cheese_foam"].add_batch(t0 - 300, 20)
    for item in ("grass_jelly", "pudding", "coconut_jelly", "popping_boba"):
        out[item].add_batch(t0 - 300, 30)
    for b in out.values():
        b.made = 0
    return out


def boba_roster(n: int = 3) -> list[Worker]:
    base = [
        Worker("w1", "Tea bar", {"tea_bar", "sealer", "prep", "toppings"}, "tea_bar"),
        Worker("w2", "Toppings & seal", {"toppings", "sealer", "tea_bar", "prep", "pack"}, "toppings"),
        Worker("w3", "Cashier & hand-off", {"pack", "sealer", "toppings"}, "pack"),
        Worker("w4", "Floater / prep", {"prep", "toppings", "tea_bar", "sealer", "pack"}, "prep"),
    ]
    return [Worker(w.id, w.name, set(w.skills), w.home_station) for w in base[:n]]


def boba_equipment() -> list[Equipment]:
    return [Equipment("shaker", 2), Equipment("sealer", 1), Equipment("blender", 1),
            Equipment("pearl_pot", 2), Equipment("tea_brewer", 2)]


# --------------------------------------------------------------------------- demand
def sample_cup(rng: np.random.Generator) -> tuple[str, int, dict]:
    ids = list(MENU_WEIGHTS)
    p = np.array([MENU_WEIGHTS[i] for i in ids]); p /= p.sum()
    mid = ids[int(rng.choice(len(ids), p=p))]
    item = BOBA_MENU[mid]
    m = item.mods_for({})
    m["size"] = "L" if rng.random() < 0.45 else "M"
    if "sugar" in m:
        m["sugar"] = int(rng.choice(SUGAR_LEVELS, p=[0.08, 0.18, 0.40, 0.20, 0.14]))
    if mid == "mango_smoothie":
        m.pop("ice", None)
    else:
        u = rng.random()
        m["ice"] = "none" if u < 0.10 else "less" if u < 0.45 else "regular" if u < 0.92 else "hot"
        if mid == "passion_fruit_tea" and m["ice"] == "hot":
            m["ice"] = "regular"
    tops = list(m.get("toppings", []))
    if mid not in ("brown_sugar_milk",):
        u = rng.random()
        if not tops and u < 0.50:
            tops = ["pearls"]
        elif u > 0.85 and tops:
            tops = []
        if rng.random() < 0.22:
            extra = str(rng.choice(["grass_jelly", "pudding", "coconut_jelly", "popping_boba", "cheese_foam"],
                                   p=[0.22, 0.22, 0.16, 0.15, 0.25]))
            if extra not in tops:
                tops.append(extra)
        if mid == "mango_smoothie":
            tops = [t for t in tops if t != "cheese_foam"]
        if m.get("ice") == "hot":
            tops = [t for t in tops if t not in ("cheese_foam", "popping_boba")]
    m["toppings"] = tops[:2]
    return (mid, 1, m)


def sample_order(rng: np.random.Generator) -> list[tuple[str, int, dict]]:
    u = rng.random()
    n = 1 if u < 0.55 else 2 if u < 0.85 else 3 if u < 0.95 else int(rng.integers(4, 7))
    return [sample_cup(rng) for _ in range(n)]


def boba_promise(n_cups: int) -> float:
    return 180.0 + 60.0 * n_cups


# --------------------------------------------------------------------------- platform modifiers
def mods_to_modifiers(mods: dict) -> list[dict]:
    """Cup mods -> platform modifier list, e.g. [{"groupID": "sugar", "id": "sugar_50"}, ...]."""
    out = []
    if "size" in mods:
        out.append({"groupID": "size", "id": f"size_{mods['size']}"})
    if "sugar" in mods:
        out.append({"groupID": "sugar", "id": f"sugar_{mods['sugar']}"})
    if mods.get("ice"):
        out.append({"groupID": "ice", "id": f"ice_{mods['ice']}"})
    out += [{"groupID": "toppings", "id": f"top_{t}"} for t in mods.get("toppings", [])]
    return out


def modifiers_to_mods(modifiers: list[dict]) -> dict:
    """Inverse of :func:`mods_to_modifiers`; tolerant of unknown groups."""
    mods: dict = {}
    for m in modifiers or []:
        group = m.get("groupID") or m.get("type") or ""
        mid = str(m.get("id") or m.get("remote_code") or "")
        value = mid.split("_", 1)[1] if "_" in mid else mid
        if group == "size":
            mods["size"] = value
        elif group == "sugar":
            try:
                mods["sugar"] = int(value)
            except ValueError:
                pass
        elif group == "ice":
            mods["ice"] = value
        elif group == "toppings":
            mods.setdefault("toppings", []).append(value)
    return mods

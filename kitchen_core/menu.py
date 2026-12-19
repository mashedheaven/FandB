"""Recipe bill-of-materials: menu items -> task templates -> per-order task graph.

The default menu is a fictional burger QSR. Standard times are placeholders: replace
them with time-and-motion data (30-50 observations per task family) before trusting
any simulation result.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Callable, Optional

from .models import Order, Task, TaskState


@dataclass(frozen=True)
class TaskTemplate:
    key: str                    # unique within a recipe
    type: str
    family: str
    station: str
    hands_sec: float
    machine_sec: float = 0.0
    equipment: Optional[str] = None
    zone: str = "rte"
    batch_cap: int = 1
    after: tuple[str, ...] = ()
    label: str = ""
    consumes: dict = field(default_factory=dict)      # holding-bin portions, e.g. {"pearls": 1.0}
    pausable: bool = False


@dataclass(frozen=True)
class MenuItem:
    id: str
    name: str
    tasks: tuple[TaskTemplate, ...] = ()
    ingredients: dict = field(default_factory=dict)   # ingredient -> qty per unit
    price: float = 0.0
    # Customisable items (e.g. bubble tea) build their task chain from the cup's modifiers.
    recipe: Optional[Callable[[dict], tuple[TaskTemplate, ...]]] = None
    default_mods: dict = field(default_factory=dict)
    describe: Optional[Callable[["MenuItem", dict], str]] = None   # one-line cup summary
    chips: Optional[Callable[[dict], list[dict]]] = None           # HUD chips: size / sugar / ice / toppings
    category: str = ""

    def mods_for(self, mods: dict | None) -> dict:
        m = dict(self.default_mods)
        m.update(mods or {})
        return m

    def task_list(self, mods: dict | None = None) -> tuple[TaskTemplate, ...]:
        return self.recipe(self.mods_for(mods)) if self.recipe else self.tasks

    def summary(self, mods: dict | None = None) -> str:
        return self.describe(self, self.mods_for(mods)) if self.describe else self.name

    def chip_list(self, mods: dict | None = None) -> list[dict]:
        return self.chips(self.mods_for(mods)) if self.chips else []


def _t(*a, **k) -> TaskTemplate:
    return TaskTemplate(*a, **k)


DEFAULT_MENU: dict[str, MenuItem] = {
    m.id: m
    for m in [
        MenuItem(
            "burger", "Classic Burger",
            (
                _t("grill", "grill_patty", "grill", "grill", 20, 130, "grill", "raw", 3, label="Grill beef patty"),
                _t("assemble", "assemble_burger", "assemble", "assembly", 40, after=("grill",), label="Assemble burger"),
            ),
            {"beef_patty": 1, "bun": 1}, 6.5,
        ),
        MenuItem(
            "chicken_burger", "Crispy Chicken Burger",
            (
                _t("fry", "fry_chicken", "fry", "fry", 15, 210, "fryer", "raw", 2, label="Fry chicken fillet"),
                _t("assemble", "assemble_burger", "assemble", "assembly", 40, after=("fry",), label="Assemble chicken burger"),
            ),
            {"chicken_fillet": 1, "bun": 1}, 6.9,
        ),
        MenuItem(
            "fries", "Fries",
            (
                _t("fry", "fry_fries", "fry", "fry", 10, 170, "fryer", "rte", 4, label="Fry fries"),
                _t("bag", "bag_fries", "bag", "fry", 15, after=("fry",), label="Salt & bag fries"),
            ),
            {"fries_portion": 1}, 3.2,
        ),
        MenuItem(
            "nuggets", "Nuggets (6pc)",
            (
                _t("fry", "fry_nuggets", "fry", "fry", 10, 180, "fryer", "rte", 3, label="Fry nuggets"),
                _t("box", "box_nuggets", "bag", "fry", 10, after=("fry",), label="Box nuggets"),
            ),
            {"nuggets_6": 1}, 4.5,
        ),
        MenuItem(
            "drink", "Soft Drink",
            (_t("pour", "pour_drink", "drink", "drinks", 12, label="Pour drink"),),
            {"cup": 1}, 2.0,
        ),
        MenuItem(
            "sundae", "Sundae",
            (_t("sundae", "make_sundae", "dessert", "drinks", 25, label="Make sundae"),),
            {"soft_serve": 1}, 2.5,
        ),
    ]
}

COMBOS: dict[str, list[str]] = {
    "burger_meal": ["burger", "fries", "drink"],
    "chicken_meal": ["chicken_burger", "fries", "drink"],
    "nugget_meal": ["nuggets", "fries", "drink"],
}

PACK_BASE_SEC = 12.0
PAUSABLE_MIN_SEC = 45.0          # packing a big order has natural pause points between bags
PACK_PER_ITEM_SEC = 3.0
DELIVERY_PACK_EXTRA_SEC = 10.0   # seal bag, stick label


class TaskGraphBuilder:
    """Explodes an order into a task DAG: item chains, then a final pack task."""

    def __init__(self, menu: dict[str, MenuItem] | None = None, pack: bool = True):
        self.menu = menu or DEFAULT_MENU
        self.pack = pack
        self._ids = itertools.count(1)

    def _new_id(self, order_id: str) -> str:
        return f"{order_id}-t{next(self._ids)}"

    def _task(self, order_id: str, tmpl: TaskTemplate, unit: int, key_to_id: dict[str, str]) -> Task:
        tid = self._new_id(order_id)
        key_to_id[tmpl.key] = tid
        return Task(
            id=tid, order_id=order_id, type=tmpl.type, family=tmpl.family,
            station=tmpl.station, hands_sec=tmpl.hands_sec, machine_sec=tmpl.machine_sec,
            equipment=tmpl.equipment, zone=tmpl.zone, batch_cap=tmpl.batch_cap, pausable=tmpl.pausable,
            unit=unit, consumes=dict(tmpl.consumes),
            preds=[key_to_id[k] for k in tmpl.after], label=tmpl.label or tmpl.type,
        )

    def build(self, order: Order) -> list[Task]:
        tasks: list[Task] = []
        finals: list[str] = []
        n_units = 0
        order.units = []
        for item in order.items:
            if item.menu_id not in self.menu:
                raise KeyError(f"unknown menu item {item.menu_id!r}")
            recipe = self.menu[item.menu_id]
            mods = recipe.mods_for(item.mods)
            templates = recipe.task_list(mods)
            for _ in range(item.qty):
                n_units += 1
                key_to_id: dict[str, str] = {}
                for tmpl in templates:
                    tasks.append(self._task(order.id, tmpl, n_units, key_to_id))
                # last template of the recipe is its final step
                finals.append(key_to_id[templates[-1].key])
                order.units.append({
                    "unit": n_units, "code": f"{order.short_code or order.id}-{n_units}",
                    "menu_id": recipe.id, "name": recipe.name, "mods": mods,
                    "summary": recipe.summary(mods), "chips": recipe.chip_list(mods),
                })
        if not self.pack:
            for t in tasks:
                t.state = TaskState.READY if not t.preds else TaskState.BLOCKED
            order.task_ids = [t.id for t in tasks]
            return tasks
        pack_sec = PACK_BASE_SEC + PACK_PER_ITEM_SEC * n_units
        if order.is_delivery:
            pack_sec += DELIVERY_PACK_EXTRA_SEC
        tasks.append(
            Task(
                id=self._new_id(order.id), order_id=order.id, type="pack_order", family="pack",
                station="pack", hands_sec=pack_sec, preds=finals, pausable=pack_sec >= PAUSABLE_MIN_SEC,
                label="Pack order",
            )
        )
        for t in tasks:
            t.state = TaskState.READY if not t.preds else TaskState.BLOCKED
        order.task_ids = [t.id for t in tasks]
        return tasks

    def build_prep(self, order: Order, templates: tuple[TaskTemplate, ...]) -> list[Task]:
        """Internal prep order (cook pearls, brew tea...): a plain chain, no pack step."""
        key_to_id: dict[str, str] = {}
        tasks = [self._task(order.id, tmpl, 0, key_to_id) for tmpl in templates]
        for t in tasks:
            t.state = TaskState.READY if not t.preds else TaskState.BLOCKED
        order.task_ids = [t.id for t in tasks]
        return tasks


def expand_combo(name: str) -> list[str]:
    return COMBOS.get(name, [name])


def ingredient_usage(menu: dict[str, MenuItem], menu_id: str, qty: int = 1) -> dict[str, float]:
    return {k: v * qty for k, v in menu[menu_id].ingredients.items()}

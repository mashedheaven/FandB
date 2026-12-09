"""Recipe bill-of-materials: menu items -> task templates -> per-order task graph.

The default menu is a fictional burger QSR. Standard times are placeholders: replace
them with time-and-motion data (30-50 observations per task family) before trusting
any simulation result.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Optional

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


@dataclass(frozen=True)
class MenuItem:
    id: str
    name: str
    tasks: tuple[TaskTemplate, ...]
    ingredients: dict = field(default_factory=dict)   # ingredient -> qty per unit
    price: float = 0.0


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

    def build(self, order: Order) -> list[Task]:
        tasks: list[Task] = []
        finals: list[str] = []
        n_units = 0
        for item in order.items:
            if item.menu_id not in self.menu:
                raise KeyError(f"unknown menu item {item.menu_id!r}")
            recipe = self.menu[item.menu_id]
            for _ in range(item.qty):
                n_units += 1
                key_to_id: dict[str, str] = {}
                for tmpl in recipe.tasks:
                    tid = self._new_id(order.id)
                    key_to_id[tmpl.key] = tid
                    tasks.append(
                        Task(
                            id=tid, order_id=order.id, type=tmpl.type, family=tmpl.family,
                            station=tmpl.station, hands_sec=tmpl.hands_sec, machine_sec=tmpl.machine_sec,
                            equipment=tmpl.equipment, zone=tmpl.zone, batch_cap=tmpl.batch_cap,
                            preds=[key_to_id[k] for k in tmpl.after], label=tmpl.label or tmpl.type,
                        )
                    )
                # last template of the recipe is its final step
                finals.append(key_to_id[recipe.tasks[-1].key])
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


def expand_combo(name: str) -> list[str]:
    return COMBOS.get(name, [name])


def ingredient_usage(menu: dict[str, MenuItem], menu_id: str, qty: int = 1) -> dict[str, float]:
    return {k: v * qty for k, v in menu[menu_id].ingredients.items()}

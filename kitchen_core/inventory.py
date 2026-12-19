"""Simplified inventory: theoretical BOM depletion, low-stock alerts, auto-86.

Wastage tracking is intentionally out of scope (mature products exist; waste is
addressed indirectly via holding-time-aware batching).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .menu import DEFAULT_MENU, MenuItem


@dataclass
class Inventory:
    stock: dict[str, float] = field(default_factory=dict)
    par: dict[str, float] = field(default_factory=dict)   # low-stock threshold
    menu: dict[str, MenuItem] = field(default_factory=lambda: DEFAULT_MENU)

    def consume(self, menu_id: str, qty: int = 1) -> list[str]:
        """Deplete stock for a sold item; returns ingredients that crossed below par."""
        alerts = []
        for ing, per in self.menu[menu_id].ingredients.items():
            if ing not in self.stock:
                continue
            before = self.stock[ing]
            self.stock[ing] = max(0.0, before - per * qty)
            if before >= self.par.get(ing, 0) > self.stock[ing]:
                alerts.append(ing)
        return alerts

    def can_make(self, menu_id: str, qty: int = 1) -> bool:
        return all(self.stock.get(ing, float("inf")) >= per * qty for ing, per in self.menu[menu_id].ingredients.items())

    def unavailable_items(self, equipment_down: set[str] | None = None) -> list[str]:
        """Menu items to 86 on all channels: out of stock, or their equipment is down."""
        down = equipment_down or set()
        out = []
        for mid, item in self.menu.items():
            if not self.can_make(mid):
                out.append(mid)
            elif any(t.equipment in down for t in item.task_list(item.default_mods) if t.equipment):
                out.append(mid)
        return sorted(out)

    def restock(self, ing: str, qty: float) -> None:
        self.stock[ing] = self.stock.get(ing, 0.0) + qty


def default_inventory() -> Inventory:
    stock = {"beef_patty": 300, "chicken_fillet": 200, "bun": 500, "fries_portion": 500,
             "nuggets_6": 150, "cup": 600, "soft_serve": 120}
    par = {k: v * 0.15 for k, v in stock.items()}
    return Inventory(stock=dict(stock), par=par)


def boba_inventory() -> Inventory:
    """Raw stock for the bubble tea shop (prepared items live in holding bins)."""
    from .boba import BOBA_MENU

    stock = {"cup": 1200, "milk": 700, "taro_paste": 160, "passion_fruit": 220, "matcha": 140, "mango": 160}
    par = {k: v * 0.15 for k, v in stock.items()}
    return Inventory(stock=dict(stock), par=par, menu=BOBA_MENU)

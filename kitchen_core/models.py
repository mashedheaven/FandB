"""Core data entities shared by the SimPy lab and the FastAPI hub.

All times are in **seconds** on whatever clock the caller uses (SimPy ``env.now``
or the hub's virtual/real clock). Nothing in this package reads the system clock.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Channel(str, Enum):
    COUNTER = "counter"
    KIOSK = "kiosk"
    QR = "qr"
    GRABFOOD = "grabfood"
    FOODPANDA = "foodpanda"
    PREP = "prep"            # internal: cook pearls, brew tea, refill toppings

    @property
    def is_delivery(self) -> bool:
        return self in (Channel.GRABFOOD, Channel.FOODPANDA)

    @property
    def is_internal(self) -> bool:
        return self is Channel.PREP


class TaskState(str, Enum):
    BLOCKED = "blocked"          # predecessors not done
    READY = "ready"              # eligible for dispatch (subject to JIT gate)
    ASSIGNED = "assigned"        # pushed to a worker, not yet started
    IN_PROGRESS = "in_progress"  # worker tapped Start (hands-on work)
    RUNNING = "running"          # hands done, equipment timer running (worker is free)
    DONE = "done"


class OrderStatus(str, Enum):
    QUEUED = "queued"
    COOKING = "cooking"
    READY = "ready"
    PICKED_UP = "picked_up"
    CANCELLED = "cancelled"


@dataclass
class OrderItem:
    menu_id: str
    qty: int = 1
    mods: dict = field(default_factory=dict)   # e.g. {"size": "L", "sugar": 50, "ice": "less", "toppings": ["pearls"]}


@dataclass
class Order:
    id: str
    channel: Channel
    items: list[OrderItem]
    placed_at: float
    due_at: float                      # rider ETA - handoff buffer, or promised time
    rider_eta: Optional[float] = None  # delivery only
    external_id: Optional[str] = None  # platform order id (idempotency key)
    weight: float = 1.0
    status: OrderStatus = OrderStatus.QUEUED
    task_ids: list[str] = field(default_factory=list)
    # predictions (filled by the predictor)
    pred_p50: float = 0.0              # predicted remaining critical path
    pred_p80: float = 0.0
    crit_sec: float = 0.0              # remaining critical path (standard times)
    # outcomes
    first_start_at: Optional[float] = None
    ready_at: Optional[float] = None
    picked_up_at: Optional[float] = None
    short_code: str = ""
    units: list[dict] = field(default_factory=list)   # one entry per cup/item unit (label data)
    prep_bin: Optional[str] = None     # internal prep orders: which holding bin this refills
    note: str = ""                     # free text / reason shown to staff

    @property
    def is_delivery(self) -> bool:
        return self.channel.is_delivery


@dataclass
class Task:
    id: str
    order_id: str
    type: str                    # e.g. "fry_fries"
    family: str                  # task family for speed factors, e.g. "fry"
    station: str                 # owning station: grill / fry / assembly / drinks / pack
    hands_sec: float             # attended work (occupies a worker)
    machine_sec: float = 0.0     # unattended equipment time (occupies equipment only)
    equipment: Optional[str] = None
    zone: str = "rte"            # hygiene zone: "raw" or "rte"
    batch_cap: int = 1           # >1 means can be batched across orders
    pausable: bool = False       # long hands task with declared safe pause points
    unit: int = 0                # 1-based cup/item index within the order (0 = order-level task)
    consumes: dict = field(default_factory=dict)  # holding-bin portions used, e.g. {"pearls": 1.0}
    reserved: bool = False       # holding-bin portions reserved at assignment
    preds: list[str] = field(default_factory=list)
    label: str = ""
    state: TaskState = TaskState.BLOCKED
    assigned_to: Optional[str] = None
    batch_id: Optional[str] = None
    ready_at: Optional[float] = None
    started_at: Optional[float] = None
    hands_done_at: Optional[float] = None
    machine_until: Optional[float] = None
    done_at: Optional[float] = None
    noise: float = 1.0           # sim only: pre-drawn multiplicative noise (CRN)
    micro: bool = False          # was executed as a micro-task insertion
    pred_p50: float = 0.0
    tail_sec: float = 0.0        # this task + longest remaining successor chain

    @property
    def std_sec(self) -> float:
        return self.hands_sec + self.machine_sec

    @property
    def at_safe_pause(self) -> bool:
        """Worker doing this task may be interrupted for a micro-task."""
        return self.pausable and self.state == TaskState.IN_PROGRESS


@dataclass
class Worker:
    id: str
    name: str
    skills: set[str]
    home_station: str
    zone: str = "rte"
    speed: dict[str, float] = field(default_factory=dict)  # family -> factor (1.0 = standard)
    active: bool = True
    bot: bool = False
    current_task_id: Optional[str] = None    # task the worker is physically doing
    paused_task_ids: list[str] = field(default_factory=list)  # resumable tasks (micro insertion)
    busy_until: float = 0.0
    insertions: list[float] = field(default_factory=list)  # timestamps of micro insertions
    work_sec: float = 0.0                    # accumulated busy time (fairness)

    def factor(self, family: str) -> float:
        return self.speed.get(family, 1.0)

    @property
    def idle(self) -> bool:
        return self.active and self.current_task_id is None and not self.paused_task_ids


@dataclass
class Equipment:
    type: str
    capacity: int
    down: bool = False
    in_use: int = 0

    @property
    def free(self) -> int:
        return 0 if self.down else max(0, self.capacity - self.in_use)


@dataclass
class Assignment:
    worker_id: str
    task_ids: list[str]          # >1 when batched
    reason: str
    score: float
    micro: bool = False

    @property
    def batch(self) -> bool:
        return len(self.task_ids) > 1

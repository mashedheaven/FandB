"""Kitchen state machine shared by the simulator and the hub.

Both the SimPy lab and the FastAPI hub drive the *same* ``KitchenState``: they submit
orders, call ``dispatch(now)``, and report ``start``/``complete`` events. The only
difference is where time comes from and who executes the tasks (SimPy processes vs.
people/bots tapping buttons).
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from typing import Callable, Iterable, Optional

from .holding import HoldingBin
from .menu import TaskGraphBuilder
from .models import Assignment, Channel, Equipment, Order, OrderStatus, Task, TaskState, Worker
from .policy import PolicyConfig, get_policy
from .predict import Predictor, SpeedFactorEstimator, remaining_task_sec

EventSink = Callable[[str, float, dict], None]

BATCH_HANDS_GROWTH = 0.2   # each extra unit in a batch adds 20% handling time


class KitchenState:
    def __init__(
        self,
        workers: Iterable[Worker],
        equipment: Iterable[Equipment],
        policy: PolicyConfig | None = None,
        builder: TaskGraphBuilder | None = None,
        predictor: Predictor | None = None,
        sink: EventSink | None = None,
        holding: dict[str, HoldingBin] | None = None,
    ):
        self.workers: dict[str, Worker] = {w.id: w for w in workers}
        self.equipment: dict[str, Equipment] = {e.type: e for e in equipment}
        self.policy = policy or get_policy("hub")
        self.builder = builder or TaskGraphBuilder()
        self.predictor = predictor or Predictor()
        self.speed = SpeedFactorEstimator()
        self.orders: dict[str, Order] = {}
        self.tasks: dict[str, Task] = {}
        self.active: set[str] = set()      # ids of tasks not yet DONE (keeps dispatch O(active))
        self.successors: dict[str, list[str]] = defaultdict(list)
        self.batches: dict[str, list[str]] = {}
        self._batch_ids = itertools.count(1)
        self._sinks: list[EventSink] = [sink] if sink else []
        self.reassignments = 0
        self.declined: dict[tuple[str, str], float] = {}   # (worker, task) -> until
        self.holding: dict[str, HoldingBin] = holding or {}
        self._prep_seq = itertools.count(1)

    # ------------------------------------------------------------------ events
    def add_sink(self, sink: EventSink) -> None:
        self._sinks.append(sink)

    def emit(self, kind: str, now: float, **payload) -> None:
        for s in self._sinks:
            s(kind, now, payload)

    # ------------------------------------------------------------------ orders
    def submit(self, order: Order, now: float) -> list[Task]:
        if order.id in self.orders:
            return [self.tasks[t] for t in self.orders[order.id].task_ids]
        tasks = self.builder.build(order)
        self.orders[order.id] = order
        for t in tasks:
            self.tasks[t.id] = t
            self.active.add(t.id)
            t.pred_p50 = t.std_sec
            if t.state == TaskState.READY:
                t.ready_at = now
            for p in t.preds:
                self.successors[p].append(t.id)
        self._predict(order, now)
        self.emit("order_created", now, order_id=order.id, channel=order.channel.value,
                  items=[(i.menu_id, i.qty) for i in order.items], due_at=order.due_at,
                  rider_eta=order.rider_eta, pred_p50=order.pred_p50, pred_p80=order.pred_p80)
        return tasks

    def update_rider_eta(self, order_id: str, eta: float, now: float) -> None:
        o = self.orders.get(order_id)
        if not o:
            return
        o.rider_eta = eta
        o.due_at = eta - self.policy.handoff_buffer
        self.emit("rider_eta", now, order_id=order_id, rider_eta=eta)

    def cancel(self, order_id: str, now: float) -> None:
        o = self.orders.get(order_id)
        if not o or o.status in (OrderStatus.PICKED_UP, OrderStatus.CANCELLED):
            return
        o.status = OrderStatus.CANCELLED
        for tid in o.task_ids:
            t = self.tasks[tid]
            if t.state in (TaskState.READY, TaskState.BLOCKED, TaskState.ASSIGNED, TaskState.IN_PROGRESS):
                w = self.workers.get(t.assigned_to or "")
                if t.state == TaskState.IN_PROGRESS and w:
                    if w.current_task_id == t.id:
                        w.current_task_id = w.paused_task_ids.pop() if w.paused_task_ids else None
                    elif t.id in w.paused_task_ids:
                        w.paused_task_ids.remove(t.id)
                    if t.equipment in self.equipment:
                        self.equipment[t.equipment].in_use = max(0, self.equipment[t.equipment].in_use - 1)
                if t.state == TaskState.ASSIGNED:
                    self._unassign(t, now)
                t.state = TaskState.DONE
                self.active.discard(t.id)
        self.emit("order_cancelled", now, order_id=order_id)

    def mark_picked_up(self, order_id: str, now: float) -> None:
        o = self.orders.get(order_id)
        if o and o.status == OrderStatus.READY:
            o.status = OrderStatus.PICKED_UP
            o.picked_up_at = now
            self.emit("order_picked_up", now, order_id=order_id)

    def order_tasks(self, order: Order) -> list[Task]:
        return [self.tasks[t] for t in order.task_ids]

    def backlog_sec(self, now: float, exclude_order: Optional[str] = None) -> float:
        """Hands-on worker seconds queued ahead (equipment timers don't occupy people)."""
        total = 0.0
        for t in (self.tasks[i] for i in self.active):
            if t.order_id == exclude_order or t.state in (TaskState.DONE, TaskState.RUNNING):
                continue
            if t.state == TaskState.IN_PROGRESS and t.started_at is not None:
                total += max(0.0, t.hands_sec - (now - t.started_at))
            else:
                total += t.hands_sec
        return total

    def active_workers(self) -> list[Worker]:
        return [w for w in self.workers.values() if w.active]

    def _predict(self, order: Order, now: float) -> None:
        order.pred_p50, order.pred_p80 = self.predictor.predict(
            order, self.order_tasks(order), self.backlog_sec(now, order.id), len(self.active_workers()), now
        )

    def refresh_predictions(self, now: float) -> None:
        backlog = self.backlog_sec(now)
        n = len(self.active_workers())
        for o in self.open_orders():
            own = sum(t.hands_sec for t in self.order_tasks(o) if t.state in (TaskState.READY, TaskState.ASSIGNED, TaskState.BLOCKED))
            o.pred_p50, o.pred_p80 = self.predictor.predict(o, self.order_tasks(o), backlog - own, n, now)

    def open_orders(self) -> list[Order]:
        ids = sorted({self.tasks[i].order_id for i in self.active})
        return [self.orders[i] for i in ids if self.orders[i].status in (OrderStatus.QUEUED, OrderStatus.COOKING)]

    # ------------------------------------------------------------------ durations
    def batch_duration(self, task_ids: list[str], worker: Worker | None = None) -> tuple[float, float]:
        lead = self.tasks[task_ids[0]]
        f = worker.factor(lead.family) if worker else 1.0
        hands = lead.hands_sec * (1 + BATCH_HANDS_GROWTH * (len(task_ids) - 1)) * f
        return hands, lead.machine_sec

    def expected_free_at(self, w: Worker, now: float) -> float:
        """When the worker is expected to be free for a new (non-micro) task."""
        if not w.active:
            return float("inf")
        t_end = now
        ids = ([w.current_task_id] if w.current_task_id else []) + list(w.paused_task_ids)
        for tid in ids:
            t = self.tasks[tid]
            hands, _ = self.batch_duration(self.group_of(t), w)
            if t.state == TaskState.IN_PROGRESS and t.started_at is not None:
                t_end = max(t_end, t.started_at + hands)
            else:
                t_end += hands
        return t_end

    # ------------------------------------------------------------------ dispatch
    def dispatch(self, now: float) -> list[Assignment]:
        from .dispatch import dispatch as _dispatch

        assignments = _dispatch(self, now)
        for a in assignments:
            self._apply(a, now)
        return assignments

    def _apply(self, a: Assignment, now: float) -> None:
        w = self.workers[a.worker_id]
        lead = self.tasks[a.task_ids[0]]
        batch_id = None
        if a.batch:
            batch_id = f"b{next(self._batch_ids)}"
            self.batches[batch_id] = list(a.task_ids)
        for tid in a.task_ids:
            t = self.tasks[tid]
            t.state = TaskState.ASSIGNED
            t.assigned_to = w.id
            t.batch_id = batch_id
            t.micro = a.micro
            self._reserve(t, now)
        if lead.equipment and lead.equipment in self.equipment:
            self.equipment[lead.equipment].in_use += 1
        if a.micro:
            w.paused_task_ids.append(w.current_task_id)
            w.insertions.append(now)
        w.current_task_id = lead.id
        self.emit("task_assigned", now, worker_id=w.id, task_ids=a.task_ids, reason=a.reason,
                  score=a.score if a.score != float("inf") else 1e9, micro=a.micro)

    def _reserve(self, t: Task, now: float) -> None:
        if t.consumes and not t.reserved:
            for item, q in t.consumes.items():
                b = self.holding.get(item)
                if b is not None:
                    b.take(q, now)
            t.reserved = True

    def _release(self, t: Task, now: float) -> None:
        if t.reserved:
            for item, q in t.consumes.items():
                b = self.holding.get(item)
                if b is not None:
                    b.give_back(q, now)
            t.reserved = False

    def stock_ok(self, t: Task, reserved: dict[str, float] | None = None) -> bool:
        """Enough prepared stock (pearls, tea...) for this task, net of ``reserved``."""
        for item, q in t.consumes.items():
            b = self.holding.get(item)
            if b is not None and b.qty - (reserved or {}).get(item, 0.0) + 1e-9 < q:
                return False
        return True

    def _unassign(self, t: Task, now: float | None = None) -> None:
        w = self.workers.get(t.assigned_to or "")
        group = self.group_of(t)
        for tid in group:
            g = self.tasks[tid]
            self._release(g, now if now is not None else (g.ready_at or 0.0))
            g.state = TaskState.READY
            g.assigned_to = None
            g.batch_id = None
        if t.equipment and t.equipment in self.equipment:
            self.equipment[t.equipment].in_use = max(0, self.equipment[t.equipment].in_use - 1)
        if w and w.current_task_id in group:
            w.current_task_id = w.paused_task_ids.pop() if w.paused_task_ids else None
        self.reassignments += 1

    def group_of(self, t: Task) -> list[str]:
        return list(self.batches.get(t.batch_id, [t.id])) if t.batch_id else [t.id]

    # ------------------------------------------------------------------ execution
    def start(self, task_id: str, worker_id: str, now: float) -> list[str]:
        t = self.tasks[task_id]
        group = self.group_of(t)
        w = self.workers[worker_id]
        for tid in group:
            g = self.tasks[tid]
            if g.state == TaskState.IN_PROGRESS:
                continue
            g.state = TaskState.IN_PROGRESS
            g.started_at = now
            g.assigned_to = worker_id
            o = self.orders[g.order_id]
            if o.first_start_at is None:
                o.first_start_at = now
                o.status = OrderStatus.COOKING
        w.zone = t.zone
        self.emit("task_started", now, worker_id=worker_id, task_ids=group)
        return group

    def complete(self, task_id: str, worker_id: str, now: float) -> list[str]:
        """Worker finished the hands-on part (tapped Done).

        Equipment tasks then enter RUNNING until their timer ends (``finalize_due``);
        the worker is free immediately. Returns ids of orders that became ready.
        """
        t = self.tasks[task_id]
        if t.state in (TaskState.DONE, TaskState.RUNNING):
            return []
        group = self.group_of(t)
        w = self.workers.get(worker_id)
        started = min((self.tasks[g].started_at if self.tasks[g].started_at is not None else now) for g in group)
        hands, machine = self.batch_duration(group)
        for tid in group:
            g = self.tasks[tid]
            if g.started_at is None:
                g.started_at = started
            g.hands_done_at = now
        if w is not None:
            if not t.micro and len(group) == 1:
                self.speed.observe(w.id, t.family, hands, now - started)
            w.work_sec += now - started
            if w.current_task_id in group:
                w.current_task_id = w.paused_task_ids.pop() if w.paused_task_ids else None
            else:
                for tid in group:
                    if tid in w.paused_task_ids:
                        w.paused_task_ids.remove(tid)
        self.emit("task_hands_done", now, worker_id=worker_id, task_ids=group, duration=now - started)
        if machine > 0:
            for tid in group:
                g = self.tasks[tid]
                g.state = TaskState.RUNNING
                g.machine_until = now + machine
            return []
        return self._finalize(group, now)

    def finalize_due(self, now: float) -> list[str]:
        """Complete equipment tasks whose timers have elapsed. Returns newly-ready orders."""
        ready: list[str] = []
        seen: set[str] = set()
        for t in [self.tasks[i] for i in sorted(self.active)]:
            if t.state == TaskState.RUNNING and t.machine_until is not None and t.machine_until <= now + 1e-9 and t.id not in seen:
                group = self.group_of(t)
                seen.update(group)
                ready += self._finalize(group, now)
        return ready

    def _finalize(self, group: list[str], now: float) -> list[str]:
        ready_orders: list[str] = []
        lead = self.tasks[group[0]]
        if lead.equipment and lead.equipment in self.equipment:
            self.equipment[lead.equipment].in_use = max(0, self.equipment[lead.equipment].in_use - 1)
        for tid in group:
            g = self.tasks[tid]
            g.state = TaskState.DONE
            g.done_at = now
            self.active.discard(tid)
            for s in self.successors.get(tid, []):
                st = self.tasks[s]
                if st.state == TaskState.BLOCKED and all(self.tasks[p].state == TaskState.DONE for p in st.preds):
                    st.state = TaskState.READY
                    st.ready_at = now
            o = self.orders[g.order_id]
            if (o.status not in (OrderStatus.CANCELLED, OrderStatus.READY, OrderStatus.PICKED_UP)
                    and all(self.tasks[x].state == TaskState.DONE for x in o.task_ids)):
                o.status = OrderStatus.READY
                o.ready_at = now
                if o.channel.is_internal:
                    self._prep_done(o, now)
                else:
                    ready_orders.append(o.id)
        self.emit("task_done", now, task_ids=group)
        for oid in ready_orders:
            o = self.orders[oid]
            self.emit("order_ready", now, order_id=oid, channel=o.channel.value,
                      wait=now - o.placed_at, lateness=now - o.due_at)
        return ready_orders

    def remake(self, task_id: str, now: float) -> bool:
        """A wrong item was made: re-open the task if its successors haven't started."""
        t = self.tasks[task_id]
        if t.state != TaskState.DONE:
            return False
        if any(self.tasks[s].state not in (TaskState.BLOCKED, TaskState.READY) for s in self.successors.get(task_id, [])):
            return False
        t.state = TaskState.READY
        self.active.add(t.id)
        t.ready_at = now
        t.assigned_to = None
        t.batch_id = None
        t.reserved = False          # a remade cup needs its toppings again
        t.started_at = t.done_at = t.hands_done_at = t.machine_until = None
        for s in self.successors.get(task_id, []):
            self.tasks[s].state = TaskState.BLOCKED
        self.emit("task_remake", now, task_id=task_id)
        return True

    def decline(self, task_id: str, worker_id: str, now: float, block_for: float = 300.0) -> bool:
        """Worker override: hand an assigned (not started) task back to the pool."""
        t = self.tasks[task_id]
        if t.state != TaskState.ASSIGNED or t.assigned_to != worker_id:
            return False
        for tid in self.group_of(t):
            self.declined[(worker_id, tid)] = now + block_for
        self._unassign(t, now)
        self.emit("task_declined", now, worker_id=worker_id, task_id=task_id)
        return True

    def is_declined(self, worker_id: str, task_id: str, now: float) -> bool:
        until = self.declined.get((worker_id, task_id))
        return until is not None and now < until

    def set_worker_active(self, worker_id: str, active: bool, now: float) -> None:
        w = self.workers[worker_id]
        w.active = active
        if not active:
            # hand back anything assigned but not started
            for tid in [w.current_task_id, *w.paused_task_ids]:
                if tid and self.tasks[tid].state == TaskState.ASSIGNED:
                    self._unassign(self.tasks[tid], now)
        self.emit("worker_active", now, worker_id=worker_id, active=active)

    def set_equipment_down(self, eq_type: str, down: bool, now: float) -> None:
        if eq_type in self.equipment:
            self.equipment[eq_type].down = down
            self.emit("equipment", now, type=eq_type, down=down)

    def adjust_equipment_capacity(self, eq_type: str, delta: int, now: float) -> None:
        if eq_type in self.equipment:
            e = self.equipment[eq_type]
            e.capacity = max(0, e.capacity + delta)
            self.emit("equipment", now, type=eq_type, capacity=e.capacity)

    # ------------------------------------------------------------------ holding bins / prep
    def open_prep(self, item: str) -> list[Order]:
        return [o for o in self.orders.values()
                if o.prep_bin == item and o.status in (OrderStatus.QUEUED, OrderStatus.COOKING)]

    def check_holding(self, now: float) -> list[Order]:
        """Expire old portions and create prep orders per the policy. Returns new prep orders."""
        created = []
        for b in self.holding.values():
            wasted = b.expire(now)
            if wasted > 0:
                self.emit("holding_expired", now, item=b.item, wasted=wasted)
            open_ = self.open_prep(b.item)
            tte = b.time_to_empty(now)
            note = f"{b.label}: {b.qty:.0f} left" + (f", out in ~{tte/60:.0f} min" if tte != float("inf") else "")
            for o in open_:
                o.note = note
            if b.needs_prep(now, self.policy.prep_mode, len(open_), self.policy.prep_buffer):
                created.append(self._create_prep(b, now, tte, note))
        return created

    def _create_prep(self, b: HoldingBin, now: float, tte: float, note: str) -> Order:
        n = next(self._prep_seq)
        due = now + (min(tte, 4 * 3600.0) if tte != float("inf") else 4 * 3600.0)
        o = Order(f"prep-{b.item}-{n}", Channel.PREP, [], now, due, weight=self.policy.prep_weight,
                  short_code=f"P{n}", prep_bin=b.item, note=note)
        tasks = self.builder.build_prep(o, b.prep)
        self.orders[o.id] = o
        for t in tasks:
            self.tasks[t.id] = t
            self.active.add(t.id)
            t.pred_p50 = t.std_sec
            if t.state == TaskState.READY:
                t.ready_at = now
            for p in t.preds:
                self.successors[p].append(t.id)
        self._predict(o, now)
        self.emit("prep_created", now, order_id=o.id, item=b.item, qty=b.qty, note=note)
        return o

    def _prep_done(self, o: Order, now: float) -> None:
        b = self.holding.get(o.prep_bin or "")
        if b is not None:
            b.add_batch(now)
        o.status = OrderStatus.PICKED_UP
        o.picked_up_at = now
        self.emit("prep_done", now, order_id=o.id, item=o.prep_bin, qty=b.qty if b else None)

    def tick(self, now: float) -> list[str]:
        """Periodic housekeeping: finish equipment timers, expire stock, trigger prep."""
        ready = self.finalize_due(now)
        self.check_holding(now)
        return ready

    def holding_stats(self, now: float) -> dict:
        return {k: b.snapshot(now) for k, b in self.holding.items()}

    # ------------------------------------------------------------------ views
    def worker_queue(self, worker_id: str) -> list[Task]:
        w = self.workers[worker_id]
        ids = ([w.current_task_id] if w.current_task_id else []) + list(reversed(w.paused_task_ids))
        return [self.tasks[i] for i in ids if i]

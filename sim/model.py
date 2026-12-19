"""Layer A: SimPy policy lab.

Drives the shared ``kitchen_core.KitchenState`` with simulated workers, equipment
timers, customers and riders. One ``run()`` = one terminating replication of one
service period.
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import simpy

from kitchen_core.menu import TaskGraphBuilder
from kitchen_core.metrics import order_metrics
from kitchen_core.models import Assignment, Channel, OrderStatus, TaskState
from kitchen_core.policy import PolicyConfig, get_policy
from kitchen_core.predict import Predictor
from kitchen_core.scenarios import OrderSpec, Scenario, generate_orders, order_from_spec
from kitchen_core.state import KitchenState


@dataclass
class SimConfig:
    task_sigma: float = 0.25        # lognormal sd of task-time noise
    worker_sigma: float = 0.10      # spread of worker speed factors
    ack_delay: float = 3.0          # seconds from assignment to start (reading the screen)
    dispatch_tick: float = 5.0      # periodic re-dispatch (JIT releases become eligible over time)
    prediction_noise: float = 0.0   # sensitivity: lognormal sd of injected prediction error
    drain: float = 3600.0           # max time after close to finish open orders
    record_events: bool = False


@dataclass
class OrderRecord:
    id: str
    seq: int
    channel: str
    delivery: bool
    n_units: int
    placed: float
    due: float
    first_start: Optional[float] = None
    ready: Optional[float] = None
    rider_eta: Optional[float] = None
    rider_arrival: Optional[float] = None
    pickup: Optional[float] = None
    rejected: bool = False
    note: str = ""


class KitchenSim:
    def __init__(self, scenario: Scenario, policy: PolicyConfig | str, seed: int, cfg: SimConfig | None = None,
                 specs: list[OrderSpec] | None = None):
        self.sc = scenario
        self.policy = get_policy(policy) if isinstance(policy, str) else policy
        self.seed = seed
        self.cfg = cfg or SimConfig()
        self.env = simpy.Environment()
        ss = np.random.SeedSequence([seed, 104729])
        self.task_rng, self.worker_rng, self.pred_rng = (np.random.default_rng(s) for s in ss.spawn(3))
        self.specs = specs if specs is not None else generate_orders(scenario, seed)
        pred = Predictor(noise_sd=self.cfg.prediction_noise)
        pred._rng = self.pred_rng
        self.events: list[tuple[str, float, dict]] = []
        self.state = KitchenState(scenario.roster(), scenario.equipment(), self.policy, predictor=pred,
                                  builder=TaskGraphBuilder(scenario.menu_items()), holding=scenario.holding(0.0),
                                  sink=(lambda k, t, p: self.events.append((k, t, p))) if self.cfg.record_events else None)
        self.inventory = scenario.inventory()
        # true worker speed factors: same across policies for a given seed (CRN)
        self.true_factor: dict[str, dict[str, float]] = {}
        for w in self.state.workers.values():
            self.true_factor[w.id] = {fam: float(math.exp(self.worker_rng.normal(0, self.cfg.worker_sigma)))
                                      for fam in ("grill", "fry", "assemble", "bag", "drink", "dessert", "pack")}
        self.records: dict[str, OrderRecord] = {}
        self.ready_evt: dict[str, simpy.Event] = {}
        self.inbox: dict[str, simpy.Store] = {w: simpy.Store(self.env) for w in self.state.workers}
        self.procs: dict[str, simpy.Process] = {}
        self.busy_hands: dict[str, Optional[tuple]] = {w: None for w in self.state.workers}
        self._kick_pending = False
        self.open_area = 0.0       # integral of #open orders dt (Little's law)
        self._last_t = 0.0
        self._open = 0
        self.micro_count = 0
        self.closed = False

    # ------------------------------------------------------------------ helpers
    def _track_open(self, delta: int) -> None:
        now = self.env.now
        self.open_area += self._open * (now - self._last_t)
        self._last_t = now
        self._open += delta

    def kick(self) -> None:
        if not self._kick_pending:
            self._kick_pending = True
            self.env.process(self._dispatch_now())

    def _dispatch_now(self):
        yield self.env.timeout(0)
        self._kick_pending = False
        self._do_dispatch()

    def _do_dispatch(self) -> None:
        now = self.env.now
        self.state.refresh_predictions(now)
        for a in self.state.dispatch(now):
            if a.micro:
                self.micro_count += 1
                self.procs[a.worker_id].interrupt(a)
            else:
                self.inbox[a.worker_id].put(a)

    def _on_ready(self, order_ids: list[str]) -> None:
        for oid in order_ids:
            rec = self.records.get(oid)
            if rec is None:
                continue      # internal prep order (pearls, tea...)
            rec.ready = self.env.now
            self.ready_evt[oid].succeed()
            if not rec.delivery:
                rec.pickup = self.env.now
                self.state.mark_picked_up(oid, self.env.now)
                self._track_open(-1)

    # ------------------------------------------------------------------ processes
    def order_source(self):
        for spec in self.specs:
            yield self.env.timeout(max(0.0, spec.t - self.env.now))
            oid = f"o{spec.seq}"
            rec = OrderRecord(oid, spec.seq, spec.channel.value, spec.channel.is_delivery, spec.n_units,
                              placed=self.env.now, due=0.0, note=spec.note)
            self.records[oid] = rec
            if not all(self.inventory.can_make(it[0], it[1]) for it in spec.items):
                rec.rejected = True     # item was 86'd on all channels
                continue
            for it in spec.items:
                self.inventory.consume(it[0], it[1])
            order = order_from_spec(spec, oid, self.env.now, self.policy.handoff_buffer, self.sc.promise)
            rec.due = order.due_at
            rec.rider_eta = order.rider_eta
            tasks = self.state.submit(order, self.env.now)
            for t in tasks:   # pre-drawn noise: identical across policies (CRN)
                t.noise = float(math.exp(self.task_rng.normal(0, self.cfg.task_sigma)))
            self.ready_evt[oid] = self.env.event()
            self._track_open(+1)
            if spec.channel.is_delivery:
                self.env.process(self.rider(oid, spec.rider_actual_offset or 600.0))
            self.kick()
        self.closed = True

    def rider(self, oid: str, actual_offset: float):
        yield self.env.timeout(actual_offset)
        rec = self.records[oid]
        rec.rider_arrival = self.env.now
        if rec.ready is None:
            yield self.ready_evt[oid]
        rec.pickup = self.env.now
        self.state.mark_picked_up(oid, self.env.now)
        self._track_open(-1)

    def ticker(self):
        while True:
            yield self.env.timeout(self.cfg.dispatch_tick)
            self._on_ready(self.state.tick(self.env.now))   # timers, stock expiry, prep triggers
            self._do_dispatch()

    def factor(self, worker_id: str, family: str) -> float:
        f = self.true_factor[worker_id]
        if family not in f:
            # deterministic per (seed, worker, family), independent of the order families appear in
            rng = np.random.default_rng([self.seed, zlib.crc32(f"{worker_id}:{family}".encode())])
            f[family] = float(math.exp(rng.normal(0, self.cfg.worker_sigma)))
        return f[family]

    def hands_time(self, a_task_ids: list[str], worker_id: str) -> float:
        lead = self.state.tasks[a_task_ids[0]]
        hands, _ = self.state.batch_duration(a_task_ids)  # standard, batch-scaled
        return hands * self.factor(worker_id, lead.family) * lead.noise

    def _sleep(self, dt: float, pending: list):
        """Sleep the full dt; any micro-task interrupts that arrive are queued."""
        end = self.env.now + dt
        while self.env.now < end - 1e-9:
            try:
                yield self.env.timeout(end - self.env.now)
            except simpy.Interrupt as intr:
                pending.append(intr.cause)

    def worker(self, wid: str):
        st = self.state
        while True:
            a: Assignment = yield self.inbox[wid].get()
            lead_id = a.task_ids[0]
            if st.tasks[lead_id].state != TaskState.ASSIGNED:
                continue   # was unassigned meanwhile
            pending: list[Assignment] = []
            yield from self._sleep(self.cfg.ack_delay, pending)
            st.start(lead_id, wid, self.env.now)
            remaining = self.hands_time(a.task_ids, wid)
            while remaining > 1e-9 or pending:
                if pending:
                    micro = pending.pop(0)
                    half = self.policy.switch_cost / 2
                    yield from self._sleep(half, pending)            # put down / glove change
                    st.start(micro.task_ids[0], wid, self.env.now)
                    yield from self._sleep(self.hands_time(micro.task_ids, wid), pending)
                    self._after_hands(micro, wid)
                    yield from self._sleep(half, pending)            # pick back up
                    continue
                t0 = self.env.now
                try:
                    yield self.env.timeout(remaining)
                    remaining = 0.0
                except simpy.Interrupt as intr:
                    remaining = max(0.0, remaining - (self.env.now - t0))
                    pending.append(intr.cause)
            self._after_hands(a, wid)

    def _after_hands(self, a: Assignment, wid: str) -> None:
        st = self.state
        lead = st.tasks[a.task_ids[0]]
        ready = st.complete(lead.id, wid, self.env.now)
        self._on_ready(ready)
        if lead.state == TaskState.RUNNING and lead.machine_until is not None:
            self.env.process(self.timer(lead.machine_until - self.env.now))
        self.kick()

    def timer(self, dt: float):
        yield self.env.timeout(dt)
        self._on_ready(self.state.finalize_due(self.env.now))
        self.kick()

    def scenario_events(self):
        for ev in sorted(self.sc.events, key=lambda e: e.t):
            yield self.env.timeout(max(0.0, ev.t - self.env.now))
            now = self.env.now
            if ev.kind == "worker_off":
                self.state.set_worker_active(ev.params["worker"], False, now)
            elif ev.kind == "worker_on":
                self.state.set_worker_active(ev.params["worker"], True, now)
            elif ev.kind == "equipment_down":
                self.state.set_equipment_down(ev.params["type"], True, now)
            elif ev.kind == "equipment_up":
                self.state.set_equipment_down(ev.params["type"], False, now)
            elif ev.kind == "equipment_capacity":
                self.state.adjust_equipment_capacity(ev.params["type"], ev.params["delta"], now)
            elif ev.kind == "stockout":
                self.inventory.stock[ev.params["ingredient"]] = 0
            elif ev.kind == "bin_empty":
                b = self.state.holding.get(ev.params["item"])
                if b is not None:
                    b.wasted += b.qty
                    b.batches.clear()
                    b._mark_empty(now)
            # network_drop: SIL-only
            self.kick()

    # ------------------------------------------------------------------ run
    def run(self) -> "SimResult":
        for wid in self.state.workers:
            self.procs[wid] = self.env.process(self.worker(wid))
        self.env.process(self.order_source())
        self.env.process(self.ticker())
        self.env.process(self.scenario_events())
        horizon = self.sc.duration + self.cfg.drain
        step = 300.0
        while self.env.now < horizon:
            self.env.run(until=min(horizon, self.env.now + step))
            if self.closed and self.env.now >= self.sc.duration and all(
                r.pickup is not None or r.rejected for r in self.records.values()
            ):
                break
        self._track_open(0)
        return SimResult(self)


def _pct(x: list[float], q: float) -> float:
    return float(np.percentile(x, q)) if x else float("nan")


def _mean(x: list[float]) -> float:
    return float(np.mean(x)) if x else float("nan")


class SimResult:
    def __init__(self, sim: KitchenSim):
        self.sim = sim
        self.records = list(sim.records.values())
        self.metrics = self._metrics()

    def _metrics(self) -> dict:
        sim = self.sim
        m = order_metrics({"delivery": r.delivery, "n_units": r.n_units, "placed": r.placed, "due": r.due,
                           "ready": r.ready, "pickup": r.pickup, "rider_arrival": r.rider_arrival,
                           "rejected": r.rejected} for r in self.records)
        dur = max(sim.env.now, 1.0)
        work = [w.work_sec / sim.sc.duration for w in sim.state.workers.values()]
        lam = len([r for r in self.records if not r.rejected]) / dur
        W = _mean([r.pickup - r.placed for r in self.records if r.pickup is not None])
        m.update({
            "orders": len(self.records),
            "rejected": sum(r.rejected for r in self.records),
            "throughput_per_h": m["completed"] / (dur / 3600.0),
            "util_mean": _mean(work),
            "util_spread": float(np.std(work)) if work else float("nan"),
            "micro_per_worker_h": sim.micro_count / (len(sim.state.workers) * sim.sc.duration / 3600.0),
            "reassignments": sim.state.reassignments,
            "little_L": sim.open_area / dur,
            "little_lambdaW": lam * W,
        })
        if sim.state.holding:
            end = min(sim.env.now, sim.sc.duration + sim.cfg.drain)
            hs = sim.state.holding_stats(end)
            m["stock_empty_min"] = sum(b["empty_sec"] for b in hs.values()) / 60.0
            m["pearls_empty_min"] = hs.get("pearls", {}).get("empty_sec", 0) / 60.0
            m["pearls_wasted"] = hs.get("pearls", {}).get("wasted", 0.0)
            m["portions_wasted"] = sum(b["wasted"] for b in hs.values())
            m["prep_batches"] = sum(b["made"] for b in hs.values())
            m["cups"] = sum(r.n_units for r in self.records if not r.rejected)
        return m


def run_once(scenario: Scenario, policy: PolicyConfig | str, seed: int, cfg: SimConfig | None = None) -> dict:
    return KitchenSim(scenario, policy, seed, cfg).run().metrics

"""AI Kitchen Hub - FastAPI service.

Ingests counter/kiosk/QR (POS) and GrabFood/foodpanda orders, explodes them into task
graphs, runs the shared ``kitchen_core`` dispatcher, and pushes one-task-at-a-time
instructions to employee devices over WebSockets.

Environment:
  CLOCK_MODE      real | virtual | remote   (default: virtual)
  CLOCK_URL       clock service URL when CLOCK_MODE=remote
  CLOCK_SCALE     speed-up for CLOCK_MODE=virtual (default 1)
  DATABASE_URL    sqlite:///data/hub.db (default) or postgresql://...
  POLICY          dispatcher preset (default: hub)
  SCENARIO        roster/equipment preset (default: normal_lunch)
  GRAB_URL / FOODPANDA_URL   platform base URLs (mocks in SIL)
  WEBHOOK_TOKEN   shared secret platforms must send in X-Webhook-Token (optional)
"""

from __future__ import annotations

import asyncio
from collections import deque
import contextlib
import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from kitchen_core.boba import modifiers_to_mods
from kitchen_core.clock import RemoteClock, make_clock
from kitchen_core.dispatch import next_up
from kitchen_core.menu import TaskGraphBuilder, expand_combo
from kitchen_core.metrics import clean, order_metrics
from kitchen_core.models import Channel, Order, OrderItem, OrderStatus, TaskState, Worker
from kitchen_core.policy import PRESETS, get_policy
from kitchen_core.scenarios import SCENARIOS, get_scenario
from kitchen_core.state import KitchenState

from .glass import GlassService
from .platforms import PlatformClient
from .store import EventStore

log = logging.getLogger("hub")
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
logging.getLogger("httpx").setLevel(logging.WARNING)

INSTORE_PICKUP_DELAY = 45.0      # virtual seconds after ready until the counter customer collects
READYTIME_UPDATE_THRESHOLD = 120.0
STALE_DEVICE_SEC = 15.0          # wall seconds without heartbeat


# ============================================================================ hub
class Hub:
    def __init__(self):
        mode = os.environ.get("CLOCK_MODE", "virtual")
        self.clock = make_clock(mode, os.environ.get("CLOCK_URL"), float(os.environ.get("CLOCK_SCALE", "1")))
        self.store = EventStore()
        self.platforms = PlatformClient()
        self.lock = asyncio.Lock()
        self.worker_sockets: dict[str, set[WebSocket]] = {}
        self.board_sockets: set[WebSocket] = set()
        self.last_seen: dict[str, float] = {}
        self._last_push: dict[Any, str] = {}
        self.glass = GlassService(self)
        self.reset(os.environ.get("SCENARIO", "normal_lunch"), os.environ.get("POLICY", "hub"))

    # ------------------------------------------------------------------ lifecycle
    def reset(self, scenario: str = "normal_lunch", policy: str = "hub", overrides: dict | None = None,
              humans: list[str] | None = None, bots: bool = True) -> None:
        sc = get_scenario(scenario)
        self.scenario = sc
        roster = sc.roster()
        for w in roster:
            w.bot = bots and w.id not in set(humans or [])
        self.scenario_name, self.policy_name = scenario, policy
        self.menu = sc.menu_items()
        self.shop = sc.shop
        self.start_hour = sc.start_hour
        self.stations = sc.stations()
        self.state = KitchenState(roster, sc.equipment(), get_policy(policy, **(overrides or {})),
                                  builder=TaskGraphBuilder(self.menu), holding=sc.holding(self.now()))
        self.state.add_sink(self._sink)
        self.station_equipment: dict[str, set[str]] = {}
        templates = [t for m in self.menu.values() for t in m.task_list(m.default_mods)]
        templates += [t for b in self.state.holding.values() for t in b.prep]
        for t in templates:
            if t.equipment:
                self.station_equipment.setdefault(t.station, set()).add(t.equipment)
        self.inventory = sc.inventory()
        self.feed: deque = deque(maxlen=20)
        self.glass.reset()
        self.records: dict[str, dict] = {}
        self.ext: dict[tuple[str, str], str] = {}
        self.reasons: dict[str, str] = {}
        self.readytime_sent: dict[str, float] = {}
        self.unavailable: list[str] = []
        self.network_down_until = -1e18
        self._seq = 0
        self.micro_count = 0
        self.rejected = 0
        self.run_id = f"{scenario}-{policy}-{int(time.time())}"
        self.store.new_run(self.run_id)
        self._last_push.clear()
        self.started_at = self.now()
        self._sink("hub_reset", self.now(), {"scenario": scenario, "policy": policy, "overrides": overrides or {}})

    def now(self) -> float:
        return self.clock.now()

    def scale(self) -> float:
        st = getattr(self.clock, "state", None)
        return 0.0 if st is not None and st.paused else (st.scale if st is not None else 1.0)

    def _sink(self, kind: str, ts: float, payload: dict) -> None:
        self.store.append(kind, ts, payload)

    @property
    def network_down(self) -> bool:
        return self.now() < self.network_down_until

    # ------------------------------------------------------------------ orders
    def _next_id(self) -> tuple[str, str]:
        self._seq += 1
        return f"o{self._seq}", f"{self._seq % 1000:03d}"

    def create_order(self, channel: Channel, items: list[tuple], external_id: Optional[str] = None,
                     rider_eta_offset: Optional[float] = None, promise_sec: Optional[float] = None) -> Order:
        """``items``: (menu_id, qty) or (menu_id, qty, mods). Lines with mods stay separate cups."""
        now = self.now()
        if external_id and (channel.value, external_id) in self.ext:
            return self.state.orders[self.ext[(channel.value, external_id)]]   # idempotent (platform retries)
        plain: dict[str, int] = {}
        custom: list[OrderItem] = []
        for it in items:
            mid, q = it[0], int(it[1])
            mods = dict(it[2]) if len(it) > 2 and it[2] else {}
            for m in expand_combo(mid):
                if m not in self.menu:
                    raise HTTPException(422, f"unknown menu item {m!r}")
                if mods or self.menu[m].recipe:
                    custom.append(OrderItem(m, q, mods))
                else:
                    plain[m] = plain.get(m, 0) + q
        order_items = [OrderItem(m, q) for m, q in sorted(plain.items())] + custom
        demand: dict[str, int] = {}
        for oi in order_items:
            demand[oi.menu_id] = demand.get(oi.menu_id, 0) + oi.qty
        if any(m in self.unavailable or not self.inventory.can_make(m, q) for m, q in demand.items()):
            self.rejected += 1
            self._sink("order_rejected", now, {"channel": channel.value, "external_id": external_id, "items": demand})
            raise HTTPException(409, "item unavailable (86'd)")
        for m, q in demand.items():
            self.inventory.consume(m, q)
        oid, code = self._next_id()
        n_units = sum(demand.values())
        if channel.is_delivery:
            eta = now + (rider_eta_offset if rider_eta_offset is not None else 600.0)
            order = Order(oid, channel, order_items, now, eta - self.state.policy.handoff_buffer,
                          rider_eta=eta, external_id=external_id, short_code=code)
        else:
            order = Order(oid, channel, order_items, now, now + (promise_sec or self.scenario.promise(n_units)),
                          external_id=external_id, short_code=code)
        self.state.submit(order, now)
        if external_id:
            self.ext[(channel.value, external_id)] = oid
        self.records[oid] = {"id": oid, "delivery": channel.is_delivery, "channel": channel.value, "n_units": n_units,
                             "placed": now, "due": order.due_at, "ready": None, "pickup": None, "rider_arrival": None}
        entry = {"code": code, "order_id": oid, "channel": channel.value, "cups": n_units, "t": now,
                 "due_at": order.due_at, "lines": [u["summary"] for u in order.units][:6]}
        self.feed.append(entry)
        noun = "drink" if self.shop == "boba" else "item"
        self.glass.events.append({"type": "event", "event": "new_order", **entry,
                                  "speak": f"New {channel.value} order {code}: {n_units} {noun}{'s' if n_units != 1 else ''}"})
        self._check_availability()
        return order

    def order_by_ext(self, channel: str, external_id: str) -> Optional[Order]:
        oid = self.ext.get((channel, external_id))
        return self.state.orders.get(oid) if oid else None

    def _on_ready(self, order_ids: list[str]) -> None:
        for oid in order_ids:
            o = self.state.orders[oid]
            if oid not in self.records:
                continue          # internal prep order
            self.records[oid]["ready"] = o.ready_at
            if o.is_delivery and o.external_id:
                self.platforms.mark_ready(o.channel.value, o.external_id)

    def rider_arrived(self, o: Order) -> None:
        rec = self.records[o.id]
        if rec["rider_arrival"] is None:
            rec["rider_arrival"] = self.now()
            self._sink("rider_arrived", self.now(), {"order_id": o.id})

    def picked_up(self, o: Order) -> None:
        if o.status == OrderStatus.READY:
            self.state.mark_picked_up(o.id, self.now())
            self.records[o.id]["pickup"] = self.now()

    def _check_availability(self) -> None:
        down = {k for k, e in self.state.equipment.items() if e.down or e.capacity == 0}
        un = self.inventory.unavailable_items(down)
        if un != self.unavailable:
            self.unavailable = un
            self.platforms.set_availability(un)
            self._sink("availability", self.now(), {"unavailable": un})

    # ------------------------------------------------------------------ the loop
    def step(self) -> None:
        """One dispatcher cycle: timers -> predictions -> dispatch -> platform updates."""
        now = self.now()
        st = self.state
        self._on_ready(st.tick(now))          # equipment timers, stock expiry, prep triggers
        st.refresh_predictions(now)
        for a in st.dispatch(now):
            for tid in a.task_ids:
                self.reasons[tid] = a.reason
            if a.micro:
                self.micro_count += 1
        for o in st.open_orders():
            if o.is_delivery and o.channel == Channel.GRABFOOD and o.external_id:
                pred_ready = now + o.pred_p50
                last = self.readytime_sent.get(o.id)
                if last is None or abs(pred_ready - last) > READYTIME_UPDATE_THRESHOLD:
                    self.readytime_sent[o.id] = pred_ready
                    self.platforms.update_ready_time(o.channel.value, o.external_id, pred_ready)
        for oid, rec in self.records.items():
            o = st.orders[oid]
            if not rec["delivery"] and o.status == OrderStatus.READY and now - (o.ready_at or now) >= INSTORE_PICKUP_DELAY:
                self.picked_up(o)
                rec["pickup"] = o.ready_at   # wait is measured to ready; customer was at the counter

    # ------------------------------------------------------------------ worker actions
    def act(self, worker_id: str, op: str, task_id: str) -> dict:
        st, now = self.state, self.now()
        if worker_id not in st.workers:
            raise HTTPException(404, "unknown worker")
        if task_id not in st.tasks:
            raise HTTPException(404, "unknown task")
        t = st.tasks[task_id]
        if op == "start":
            if t.state == TaskState.IN_PROGRESS:
                return {"ok": True, "noop": True}
            if t.state != TaskState.ASSIGNED or t.assigned_to != worker_id:
                raise HTTPException(409, f"task is {t.state.value}, assigned to {t.assigned_to}")
            st.start(task_id, worker_id, now)
        elif op == "done":
            if t.state in (TaskState.RUNNING, TaskState.DONE):
                return {"ok": True, "noop": True}
            if t.assigned_to != worker_id:
                raise HTTPException(409, "not your task")
            if t.state == TaskState.ASSIGNED:
                st.start(task_id, worker_id, now)
            self._on_ready(st.complete(task_id, worker_id, now))
        elif op == "remake":
            if not st.remake(task_id, now):
                raise HTTPException(409, "cannot remake: downstream work already started")
        elif op == "decline":
            if not st.decline(task_id, worker_id, now):
                raise HTTPException(409, "only assigned, not-started tasks can be declined")
        else:
            raise HTTPException(422, f"unknown op {op!r}")
        self.step()
        return {"ok": True}

    # ------------------------------------------------------------------ views
    def task_view(self, tid: str) -> dict:
        st = self.state
        t = st.tasks[tid]
        o = st.orders[t.order_id]
        group = st.group_of(t)
        orders = sorted({st.orders[st.tasks[g].order_id].short_code for g in group})
        cup = None
        if t.unit and t.unit - 1 < len(o.units):
            u = o.units[t.unit - 1]
            cup = {"code": u["code"], "summary": u["summary"], "chips": u["chips"], "name": u["name"],
                   "unit": t.unit, "of": len(o.units)}
        if t.type == "pack_order":
            items = ([u["summary"] for u in o.units] if any(self.menu[i.menu_id].recipe for i in o.items)
                     else [f"{i.qty}x {self.menu[i.menu_id].name}" for i in o.items])
        else:
            items = []
        return {
            "id": t.id, "label": t.label, "type": t.type, "station": t.station, "state": t.state.value,
            "hands_sec": round(st.batch_duration(group)[0], 1), "machine_sec": t.machine_sec,
            "equipment": t.equipment, "order": o.short_code, "orders": orders, "batch_size": len(group),
            "channel": o.channel.value, "reason": self.reasons.get(t.id, ""), "micro": t.micro,
            "pausable": t.pausable, "started_at": t.started_at, "machine_until": t.machine_until,
            "items": items, "cup": cup, "consumes": t.consumes,
        }

    def worker_view(self, wid: str) -> dict:
        st, now = self.state, self.now()
        w = st.workers[wid]
        timers = [self.task_view(t.id) for t in st.tasks.values()
                  if t.state == TaskState.RUNNING and t.assigned_to == wid and t.batch_id in (None, t.batch_id)
                  and (t.batch_id is None or st.batches[t.batch_id][0] == t.id)]
        return {
            "type": "view", "now": now, "scale": self.scale(), "network_down": self.network_down,
            "worker": {"id": w.id, "name": w.name, "station": w.home_station, "active": w.active, "bot": w.bot,
                       "skills": sorted(w.skills)},
            "current": self.task_view(w.current_task_id) if w.current_task_id else None,
            "paused": [self.task_view(t) for t in reversed(w.paused_task_ids)],
            "next_up": [{"label": t.label, "order": st.orders[t.order_id].short_code, "reason": r}
                        for t, r in next_up(st, wid, now)] if w.active else [],
            "timers": timers,
        }

    def board_view(self) -> dict:
        now = self.now()
        rows = []
        for o in sorted(self.state.orders.values(), key=lambda o: o.placed_at):
            if o.status in (OrderStatus.CANCELLED,) or o.channel.is_internal:
                continue
            if o.status == OrderStatus.PICKED_UP and now - (o.picked_up_at or now) > 60:
                continue
            rows.append({"code": o.short_code, "channel": o.channel.value, "status": o.status.value,
                         "eta": None if o.ready_at else now + o.pred_p50, "placed_at": o.placed_at,
                         "ready_at": o.ready_at})
        return {"type": "board", "now": now, "scale": self.scale(), "clock_base_hour": self.start_hour,
                "orders": rows[-60:]}

    def metrics(self) -> dict:
        m = order_metrics(self.records.values())
        dur = max(self.now() - self.started_at, 1.0)
        workers = list(self.state.workers.values())
        m.update({
            "run_id": self.run_id, "scenario": self.scenario_name, "policy": self.policy_name,
            "now": self.now(), "elapsed": dur,
            "util_mean": sum(w.work_sec for w in workers) / max(len(workers), 1) / dur,
            "micro_per_worker_h": self.micro_count / (max(len(workers), 1) * dur / 3600.0),
            "reassignments": self.state.reassignments,
            "rejected": self.rejected,
            "platform_failures": self.platforms.failures,
            "open_orders": len([o for o in self.state.open_orders() if not o.channel.is_internal]),
        })
        if self.state.holding:
            hs = self.state.holding_stats(self.now())
            m["pearls_empty_min"] = hs.get("pearls", {}).get("empty_sec", 0) / 60.0
            m["stock_empty_min"] = sum(b["empty_sec"] for b in hs.values()) / 60.0
            m["portions_wasted"] = sum(b["wasted"] for b in hs.values())
            m["prep_batches"] = sum(b["made"] for b in hs.values())
        m["glass"] = dict(self.glass.stats)
        return clean(m)

    def manager_view(self) -> dict:
        st, now = self.state, self.now()
        return {
            "now": now, "scale": self.scale(), "scenario": self.scenario_name, "policy": self.policy_name, "run_id": self.run_id,
            "network_down": self.network_down,
            "workers": [{
                "id": w.id, "name": w.name, "station": w.home_station, "active": w.active, "bot": w.bot,
                "current": self.task_view(w.current_task_id) if w.current_task_id else None,
                "paused": len(w.paused_task_ids), "util": w.work_sec / max(now - self.started_at, 1.0),
                "stale": (time.monotonic() - self.last_seen[w.id] > STALE_DEVICE_SEC) if w.id in self.last_seen else None,
            } for w in st.workers.values()],
            "equipment": [{"type": e.type, "capacity": e.capacity, "in_use": e.in_use, "down": e.down}
                          for e in st.equipment.values()],
            "orders": [{
                "id": o.id, "code": o.short_code, "channel": o.channel.value, "status": o.status.value,
                "placed_at": o.placed_at, "due_at": o.due_at, "rider_eta": o.rider_eta,
                "pred_p50": o.pred_p50, "pred_p80": o.pred_p80,
                "jit_hold": o.is_delivery and st.policy.jit and o.first_start_at is None and now < o.due_at - o.pred_p80,
                "tasks": [{"id": t.id, "label": t.label, "state": t.state.value, "worker": t.assigned_to,
                           "machine_until": t.machine_until} for t in st.order_tasks(o)],
            } for o in st.open_orders()],
            "inventory": {"stock": self.inventory.stock, "unavailable": self.unavailable},
            "holding": list(st.holding_stats(now).values()),
            "feed": list(self.feed)[-8:],
            "shop": self.shop, "clock_base_hour": self.start_hour,
            "glass_devices": {wid: s.device for wid, s in self.glass.sessions.items()
                              if self.glass.sockets.get(wid)},
            "metrics": self.metrics(),
        }

    # ------------------------------------------------------------------ push
    async def push(self) -> None:
        for wid, socks in list(self.worker_sockets.items()):
            if not socks or wid not in self.state.workers:
                continue
            v = self.worker_view(wid)
            key = json.dumps({k: v[k] for k in ("current", "paused", "next_up", "timers", "worker", "network_down")}, default=str)
            h = hashlib.md5(key.encode()).hexdigest()
            if self._last_push.get(wid) == h:
                continue
            self._last_push[wid] = h
            for ws in list(socks):
                with contextlib.suppress(Exception):
                    await ws.send_json(v)
        await self.glass.broadcast()
        for wid, socks in list(self.glass.sockets.items()):
            if not socks or wid not in self.state.workers:
                continue
            v = self.glass.hud(wid)
            key = json.dumps({k: x for k, x in v.items() if k not in ("now", "scale")}, default=str)
            h = hashlib.md5(key.encode()).hexdigest()
            if self._last_push.get(("glass", wid)) == h:
                continue
            self._last_push[("glass", wid)] = h
            for ws in list(socks):
                with contextlib.suppress(Exception):
                    await ws.send_json(v)
        if self.board_sockets:
            b = self.board_view()
            h = hashlib.md5(json.dumps([(r["code"], r["status"], round(r["eta"] or 0, -1)) for r in b["orders"]]).encode()).hexdigest()
            if self._last_push.get("board") != h:
                self._last_push["board"] = h
                for ws in list(self.board_sockets):
                    with contextlib.suppress(Exception):
                        await ws.send_json(b)

    async def loop(self) -> None:
        while True:
            try:
                async with self.lock:
                    self.step()
                await self.push()
                self.store.flush()
            except Exception:
                log.exception("hub loop error")
            await asyncio.sleep(0.25)


hub: Optional[Hub] = None


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    global hub
    hub = Hub()

    async def glass_act(task_id: str, op: str, worker_id: str, key: Optional[str]) -> dict:
        return await _act(task_id, op, ActionIn(worker_id=worker_id, key=key))

    hub.glass.act = glass_act
    tasks = [asyncio.create_task(hub.loop())]
    if isinstance(hub.clock, RemoteClock):
        tasks.append(asyncio.create_task(hub.clock.run_sync()))
    yield
    for t in tasks:
        t.cancel()
    hub.store.flush()


app = FastAPI(title="AI Kitchen Hub", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def H() -> Hub:
    assert hub is not None
    return hub


@app.middleware("http")
async def outage(request: Request, call_next):
    """Simulated hub outage (network_drop scenario): device-facing endpoints go dark."""
    if hub is not None and hub.network_down and request.url.path.startswith(("/api/tasks", "/api/workers/")):
        return JSONResponse({"detail": "hub unreachable (simulated outage)"}, status_code=503)
    return await call_next(request)


def check_webhook(request: Request) -> None:
    tok = os.environ.get("WEBHOOK_TOKEN")
    if tok and request.headers.get("X-Webhook-Token") != tok:
        raise HTTPException(401, "bad webhook token")


# ============================================================================ API models
class ItemIn(BaseModel):
    menu_id: str
    qty: int = Field(1, ge=1, le=100)
    mods: dict = {}             # bubble tea: {"size": "L", "sugar": 50, "ice": "less", "toppings": ["pearls"]}


class PosOrderIn(BaseModel):
    channel: str = "counter"
    items: list[ItemIn]
    external_id: Optional[str] = None
    promise_sec: Optional[float] = None


class ActionIn(BaseModel):
    worker_id: str
    key: Optional[str] = None     # client idempotency key (offline replay)


class ResetIn(BaseModel):
    scenario: str = "normal_lunch"
    policy: str = "hub"
    overrides: dict = {}
    humans: list[str] = []
    bots: bool = True


# ============================================================================ routes
@app.get("/health")
async def health():
    return {"ok": True, "now": H().now(), "run_id": H().run_id}


@app.get("/api/menu")
async def menu():
    h = H()
    return [{"id": m.id, "name": m.name, "price": m.price, "available": m.id not in h.unavailable,
             "category": m.category, "default_mods": m.default_mods} for m in h.menu.values()]


@app.get("/api/meta")
async def meta():
    h = H()
    return {"policies": sorted(PRESETS), "scenarios": {k: v.description for k, v in SCENARIOS.items()},
            "shops": {k: v.shop for k, v in SCENARIOS.items()}, "scenario": h.scenario_name, "shop": h.shop,
            "clock_base_hour": h.start_hour, "stations": h.stations}


@app.post("/api/pos/orders")
async def pos_order(body: PosOrderIn):
    h = H()
    ch = Channel(body.channel)
    if ch.is_delivery:
        raise HTTPException(422, "delivery orders arrive via platform integrations")
    async with h.lock:
        o = h.create_order(ch, [(i.menu_id, i.qty, i.mods) for i in body.items], body.external_id,
                           promise_sec=body.promise_sec)
        h.step()
    return {"order_id": o.id, "code": o.short_code, "due_at": o.due_at, "eta": h.now() + o.pred_p50}


# ---- GrabFood (modelled on the Partner API "Submit Order" webhook + order-state push)
@app.post("/integrations/grabfood/orders")
async def grab_submit(payload: dict, request: Request):
    check_webhook(request)
    h = H()
    items = [(i["id"], int(i.get("quantity", 1)), modifiers_to_mods(i.get("modifiers", [])))
             for i in payload.get("items", [])]
    async with h.lock:
        try:
            o = h.create_order(Channel.GRABFOOD, items, payload["orderID"],
                               rider_eta_offset=payload.get("sil", {}).get("driverETAOffset"))
        except HTTPException as e:
            if e.status_code == 409:
                return JSONResponse({"orderID": payload["orderID"], "accepted": False, "reason": "ITEM_UNAVAILABLE"}, 409)
            raise
        h.step()
    return {"orderID": payload["orderID"], "accepted": True, "partnerOrderID": o.id}


@app.post("/integrations/grabfood/order-state")
async def grab_state(payload: dict, request: Request):
    check_webhook(request)
    h = H()
    async with h.lock:
        o = h.order_by_ext("grabfood", payload["orderID"])
        if not o:
            raise HTTPException(404, "unknown order")
        state = payload.get("state")
        if state == "DRIVER_ALLOCATED" and payload.get("driverETA") is not None:
            h.state.update_rider_eta(o.id, float(payload["driverETA"]), h.now())
        elif state == "DRIVER_ARRIVED":
            h.rider_arrived(o)
        elif state == "COLLECTED":
            h.rider_arrived(o)
            h.picked_up(o)
        elif state == "CANCELLED":
            h.state.cancel(o.id, h.now())
        h.step()
    return {"ok": True}


# ---- foodpanda (modelled on the Delivery Hero Partner API order webhook + status)
@app.post("/integrations/foodpanda/orders")
async def fp_order(payload: dict, request: Request):
    check_webhook(request)
    h = H()
    items = [(p["remote_code"], int(p.get("quantity", 1)), modifiers_to_mods(p.get("toppings", [])))
             for p in payload.get("products", [])]
    async with h.lock:
        try:
            o = h.create_order(Channel.FOODPANDA, items, payload["code"],
                               rider_eta_offset=payload.get("sil", {}).get("rider_eta_offset"))
        except HTTPException as e:
            if e.status_code == 409:
                return JSONResponse({"code": payload["code"], "status": "REJECTED", "reason": "ITEM_UNAVAILABLE"}, 409)
            raise
        h.step()
    return {"code": payload["code"], "status": "ACCEPTED", "remote_id": o.id}


@app.post("/integrations/foodpanda/status")
async def fp_status(payload: dict, request: Request):
    check_webhook(request)
    h = H()
    async with h.lock:
        o = h.order_by_ext("foodpanda", payload["code"])
        if not o:
            raise HTTPException(404, "unknown order")
        st = payload.get("status")
        if st == "RIDER_ASSIGNED" and payload.get("rider_eta") is not None:
            h.state.update_rider_eta(o.id, float(payload["rider_eta"]), h.now())
        elif st == "RIDER_AT_VENDOR":
            h.rider_arrived(o)
        elif st == "PICKED_UP":
            h.rider_arrived(o)
            h.picked_up(o)
        elif st == "CANCELLED":
            h.state.cancel(o.id, h.now())
        h.step()
    return {"ok": True}


# ---- orders / board
@app.get("/api/orders")
async def orders():
    return H().board_view()


@app.post("/api/orders/{order_id}/pickup")
async def pickup(order_id: str):
    h = H()
    async with h.lock:
        o = h.state.orders.get(order_id)
        if not o:
            raise HTTPException(404)
        h.picked_up(o)
    return {"ok": True}


@app.post("/api/orders/{order_id}/cancel")
async def cancel(order_id: str):
    h = H()
    async with h.lock:
        h.state.cancel(order_id, h.now())
        h.step()
    return {"ok": True}


# ---- workers / tasks
@app.get("/api/workers")
async def workers():
    h = H()
    return [{"id": w.id, "name": w.name, "station": w.home_station, "active": w.active, "bot": w.bot,
             "skills": sorted(w.skills)} for w in h.state.workers.values()]


@app.get("/api/workers/{wid}/view")
async def worker_view(wid: str):
    h = H()
    if wid not in h.state.workers:
        raise HTTPException(404)
    return h.worker_view(wid)


@app.post("/api/workers/{wid}/active")
async def worker_active(wid: str, body: dict):
    h = H()
    async with h.lock:
        h.state.set_worker_active(wid, bool(body.get("active", True)), h.now())
        h.step()
    return {"ok": True}


async def _act(task_id: str, op: str, body: ActionIn) -> dict:
    h = H()
    if body.key:
        prev = h.store.seen(body.key)
        if prev is not None:
            return {"ok": True, "duplicate": True}
    async with h.lock:
        res = h.act(body.worker_id, op, task_id)
    if body.key:
        h.store.remember(body.key)
    await h.push()
    return res


@app.post("/api/tasks/{task_id}/start")
async def task_start(task_id: str, body: ActionIn):
    return await _act(task_id, "start", body)


@app.post("/api/tasks/{task_id}/done")
async def task_done(task_id: str, body: ActionIn):
    return await _act(task_id, "done", body)


@app.post("/api/tasks/{task_id}/remake")
async def task_remake(task_id: str, body: ActionIn):
    return await _act(task_id, "remake", body)


@app.post("/api/tasks/{task_id}/decline")
async def task_decline(task_id: str, body: ActionIn):
    return await _act(task_id, "decline", body)


# ---- equipment / inventory
@app.post("/api/equipment/{eq}")
async def equipment(eq: str, body: dict):
    h = H()
    async with h.lock:
        if "down" in body:
            h.state.set_equipment_down(eq, bool(body["down"]), h.now())
        if "delta" in body:
            h.state.adjust_equipment_capacity(eq, int(body["delta"]), h.now())
        h._check_availability()
        h.step()
    return {"ok": True}


@app.get("/api/inventory")
async def inventory():
    h = H()
    return {"stock": h.inventory.stock, "par": h.inventory.par, "unavailable": h.unavailable}


@app.post("/api/inventory/{ingredient}")
async def set_stock(ingredient: str, body: dict):
    h = H()
    async with h.lock:
        if "set" in body:
            h.inventory.stock[ingredient] = float(body["set"])
        if "add" in body:
            h.inventory.restock(ingredient, float(body["add"]))
        h._check_availability()
    return {"ok": True, "unavailable": h.unavailable}


# ---- manager / metrics / admin
@app.get("/api/state")
async def manager_state():
    return H().manager_view()


@app.get("/api/metrics")
async def metrics():
    return H().metrics()


@app.get("/api/events")
async def events(kinds: Optional[str] = None):
    return H().store.events(kinds=kinds.split(",") if kinds else None)


@app.get("/api/records")
async def records():
    return list(H().records.values())


@app.get("/api/holding")
async def holding():
    h = H()
    return {"bins": list(h.state.holding_stats(h.now()).values()),
            "prep": [{"id": o.id, "item": o.prep_bin, "status": o.status.value, "note": o.note,
                      "ready_in": round(o.pred_p50)} for o in h.state.open_orders() if o.channel.is_internal]}


@app.post("/api/holding/{item}")
async def set_holding(item: str, body: dict):
    """Manual bin correction: {"set": qty} | {"add": qty} | {"empty": true} (e.g. a ruined pot)."""
    h = H()
    async with h.lock:
        b = h.state.holding.get(item)
        if b is None:
            raise HTTPException(404, "unknown holding bin")
        now = h.now()
        if body.get("empty") or "set" in body:
            b.wasted += b.qty
            b.batches.clear()
        if "set" in body and float(body["set"]) > 0:
            b.add_batch(now, float(body["set"]))
        if "add" in body:
            b.add_batch(now, float(body["add"]))
        b._mark_empty(now)
        h._sink("holding_set", now, {"item": item, **body})
        h.step()
    return {"ok": True, "bin": b.snapshot(h.now())}


# ---- glasses (Glass Protocol v1, see docs/ar-glasses.md)
@app.get("/api/glass/labels")
async def glass_labels():
    return H().glass.labels()


@app.get("/api/glass/world")
async def glass_world():
    return H().glass.world()


@app.get("/api/glass/{wid}/hud")
async def glass_hud(wid: str):
    h = H()
    if wid not in h.state.workers:
        raise HTTPException(404)
    return h.glass.hud(wid)


@app.post("/admin/reset")
async def admin_reset(body: ResetIn):
    h = H()
    if body.policy not in PRESETS or body.scenario not in SCENARIOS:
        raise HTTPException(422, "unknown policy or scenario")
    async with h.lock:
        h.reset(body.scenario, body.policy, body.overrides, body.humans, body.bots)
    socks = [w for s in h.worker_sockets.values() for w in s] + [w for s in h.glass.sockets.values() for w in s]
    for ws in socks + list(h.board_sockets):
        with contextlib.suppress(Exception):
            await ws.send_json({"type": "reset"})
    h._last_push.clear()
    await h.push()
    return {"ok": True, "run_id": h.run_id}


@app.post("/admin/network")
async def admin_network(body: dict):
    h = H()
    h.network_down_until = h.now() + float(body.get("duration", 180))
    h._sink("network_drop", h.now(), {"until": h.network_down_until})
    for socks in list(h.worker_sockets.values()) + list(h.glass.sockets.values()):
        for ws in list(socks):
            with contextlib.suppress(Exception):
                await ws.close(code=1012)
    return {"ok": True, "until": h.network_down_until}


# ============================================================================ websockets
@app.websocket("/ws/worker/{wid}")
async def ws_worker(ws: WebSocket, wid: str):
    h = H()
    if wid not in h.state.workers or h.network_down:
        await ws.close(code=1013)
        return
    await ws.accept()
    h.worker_sockets.setdefault(wid, set()).add(ws)
    h.last_seen[wid] = time.monotonic()
    h._last_push.pop(wid, None)
    try:
        await ws.send_json(h.worker_view(wid))
        while True:
            msg = await ws.receive_json()
            h.last_seen[wid] = time.monotonic()
            op = msg.get("op")
            if op == "ping":
                await ws.send_json({"type": "pong", "now": h.now()})
                continue
            key = msg.get("key")
            try:
                if h.network_down:
                    raise HTTPException(503, "hub unreachable")
                res = await _act(msg["task_id"], op, ActionIn(worker_id=wid, key=key))
                await ws.send_json({"type": "ack", "key": key, **res})
            except HTTPException as e:
                await ws.send_json({"type": "ack", "key": key, "ok": False, "error": e.detail, "status": e.status_code})
            h._last_push.pop(wid, None)
            await h.push()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        h.worker_sockets.get(wid, set()).discard(ws)


@app.websocket("/ws/glass/{wid}")
async def ws_glass(ws: WebSocket, wid: str):
    await H().glass.serve(ws, wid)


@app.websocket("/ws/board")
async def ws_board(ws: WebSocket):
    h = H()
    await ws.accept()
    h.board_sockets.add(ws)
    h._last_push.pop("board", None)
    try:
        await ws.send_json(h.board_view())
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        h.board_sockets.discard(ws)


# ============================================================================ static app
STATIC = Path(os.environ.get("STATIC_DIR", Path(__file__).resolve().parent.parent / "employee-app" / "dist"))
if STATIC.exists():
    app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        f = STATIC / path
        return FileResponse(f if path and f.is_file() else STATIC / "index.html")

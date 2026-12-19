"""Glass gateway: serves Glass Protocol v1 to head-worn displays.

One WebSocket per device at ``/ws/glass/{worker_id}``. The hub pushes a compact
``hud`` message (current card, queue, prep-bin levels, station context, new-order feed,
alerts) whenever it changes; the device sends ``hello`` / ``input`` / ``vision`` /
``ping``. The full schema is documented in docs/ar-glasses.md.

Vision handling is deliberately simple and robust: devices read printed QR codes
(``KH:S:<station>`` on each station, ``KH:C:<code>`` on every cup sticker) instead of
running object recognition, so any camera that can read a QR code can take part.

* looking at a **station** marker -> that station's context (your tasks there,
  equipment timers, bin levels, "your task is at the tea bar");
* looking at a **cup** -> what that cup needs next; if it is the cup for your current
  step and the step hasn't started, the step starts (hands-free);
* saying **done** while the camera last saw a *different* cup -> blocked as a likely
  wrong drink until the worker says **confirm** (logged as an override).
"""

from __future__ import annotations

import contextlib
import os
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from fastapi import HTTPException, WebSocket, WebSocketDisconnect

from kitchen_core.glass_protocol import (CUP_VERIFY_TYPES, PROTOCOL_VERSION, STATION_NAMES, VERIFY_WINDOW_SEC,
                                         cup_payload, parse_payload, station_payload, verify_cup)
from kitchen_core.models import Order, OrderStatus, Task, TaskState

ALERT_TTL = 10.0          # virtual seconds an alert stays on the HUD
STATION_TTL = 30.0        # how long a station sighting keeps its context card
DEDUPE_SEC = 2.0          # repeated sightings of the same thing within this window are folded

ActFn = Callable[[str, str, str, Optional[str]], Awaitable[dict]]


@dataclass
class GlassSession:
    worker_id: str
    device: dict = field(default_factory=dict)
    sim: bool = False
    last_cup: Optional[str] = None
    last_cup_at: Optional[float] = None
    last_station: Optional[str] = None
    last_station_at: Optional[float] = None
    pending_confirm: Optional[dict] = None
    alerted_cup: Optional[str] = None     # last cup we posted an alert about (no repeats while staring)
    alerts: deque = field(default_factory=lambda: deque(maxlen=6))
    _n: int = 0

    def alert(self, level: str, text: str, now: float, code: str = "", **extra) -> dict:
        self._n += 1
        a = {"id": self._n, "level": level, "text": text, "code": code, "t": now, **extra}
        self.alerts.append(a)
        return a


class GlassService:
    def __init__(self, hub, act: Optional[ActFn] = None):
        self.hub = hub
        self.act = act
        self.sockets: dict[str, set[WebSocket]] = {}
        self.sessions: dict[str, GlassSession] = {}
        self.stats: Counter = Counter()
        self.events: list[dict] = []          # broadcast to every glass (e.g. new_order)
        self.autostart = os.environ.get("GLASS_AUTOSTART", "1") != "0"
        self.verify = os.environ.get("GLASS_VERIFY", "1") != "0"

    def reset(self) -> None:
        for s in self.sessions.values():
            s.last_cup = s.last_station = s.alerted_cup = None
            s.last_cup_at = s.last_station_at = None
            s.pending_confirm = None
            s.alerts.clear()
        self.stats.clear()
        self.events.clear()

    def session(self, wid: str) -> GlassSession:
        return self.sessions.setdefault(wid, GlassSession(wid))

    # ------------------------------------------------------------------ cups
    def cup_code(self, t: Task) -> Optional[str]:
        if not t.unit:
            return None
        o = self.hub.state.orders[t.order_id]
        return o.units[t.unit - 1]["code"] if t.unit - 1 < len(o.units) else None

    def find_cup(self, code: str) -> Optional[tuple[Order, int]]:
        for o in reversed(list(self.hub.state.orders.values())):
            if o.channel.is_internal:
                continue
            for u in o.units:
                if u["code"] == code:
                    return o, u["unit"]
        return None

    def cup_status(self, o: Order, unit: int) -> dict:
        st = self.hub.state
        u = o.units[unit - 1]
        steps = [st.tasks[t] for t in o.task_ids if st.tasks[t].unit == unit]
        nxt = next((t for t in steps if t.state != TaskState.DONE), None)
        if nxt is not None:
            # where the cup physically is: an active step, else the next startable one,
            # else where it was last worked on, else still at the counter (label printed)
            active = [t for t in steps if t.state in (TaskState.IN_PROGRESS, TaskState.RUNNING)]
            queued = [t for t in steps if t.state in (TaskState.ASSIGNED, TaskState.READY)]
            done_steps = [t for t in steps if t.state == TaskState.DONE]
            loc = active[0] if active else queued[0] if queued else done_steps[-1] if done_steps else None
            station = loc.station if loc else "pos"
            state = ("in_progress" if active and active[0].state == TaskState.IN_PROGRESS else
                     "running" if active else "assigned" if queued and queued[0].state == TaskState.ASSIGNED else "waiting")
            nxt_info = {"task_id": nxt.id, "label": nxt.label, "station": nxt.station, "state": nxt.state.value,
                        "assigned_to": nxt.assigned_to, "machine_until": nxt.machine_until}
        else:
            ready = o.status in (OrderStatus.READY, OrderStatus.PICKED_UP)
            state = "collected" if o.status == OrderStatus.PICKED_UP else "ready" if ready else "made"
            station, nxt_info = "pack", None
        done = sum(t.state == TaskState.DONE for t in steps)
        return {"code": u["code"], "order": o.short_code, "order_id": o.id, "unit": unit, "channel": o.channel.value,
                "summary": u["summary"], "chips": u["chips"], "name": u["name"], "menu_id": u["menu_id"],
                "mods": u["mods"], "station": station, "state": state,
                "progress": round(done / max(len(steps), 1), 2), "next": nxt_info,
                "payload": cup_payload(u["code"])}

    def world(self) -> dict:
        """Everything a simulated shop scene needs: every open cup, equipment, bins."""
        h, st, now = self.hub, self.hub.state, self.hub.now()
        cups = []
        for o in st.orders.values():
            if o.channel.is_internal or o.status == OrderStatus.CANCELLED:
                continue
            if o.status == OrderStatus.PICKED_UP and now - (o.picked_up_at or now) > 20:
                continue
            for u in o.units:
                cups.append(self.cup_status(o, u["unit"]))
        eq = []
        for e in st.equipment.values():
            running = sorted(t.machine_until for t in (st.tasks[i] for i in st.active)
                             if t.equipment == e.type and t.state == TaskState.RUNNING and t.machine_until)
            eq.append({"type": e.type, "capacity": e.capacity, "in_use": e.in_use, "down": e.down,
                       "timers": [round(x - now, 1) for x in running]})
        workers = [{"id": w.id, "name": w.name, "station": w.home_station, "bot": w.bot, "active": w.active,
                    "doing": st.tasks[w.current_task_id].station if w.current_task_id else None}
                   for w in st.workers.values()]
        return {"cups": cups[-60:], "equipment": eq, "bins": list(st.holding_stats(now).values()),
                "workers": workers, "stations": h.stations}

    # ------------------------------------------------------------------ HUD
    def card(self, tv: dict) -> dict:
        cup = tv.get("cup")
        speak = tv["label"]
        if cup:
            speak = f"Cup {cup['code']}. {cup['summary'].replace(' · ', ', ')}. {tv['label']}."
        return {
            "task_id": tv["id"], "title": tv["label"], "station": tv["station"],
            "station_name": STATION_NAMES.get(tv["station"], tv["station"]), "state": tv["state"],
            "reason": tv["reason"], "micro": tv["micro"], "timer_until": tv["machine_until"],
            "order": tv["order"], "orders": tv["orders"], "channel": tv["channel"], "cup": cup,
            "verify": "cup" if cup and tv["type"] in CUP_VERIFY_TYPES else "none",
            "hands_sec": tv["hands_sec"], "batch": tv["batch_size"],
            "items": tv["items"], "speak": speak,
        }

    def bins_for(self, wid: str, now: float) -> list[dict]:
        st = self.hub.state
        w = st.workers[wid]
        out = []
        for b in st.holding.values():
            if b.station not in w.skills and "prep" not in w.skills:
                continue
            snap = b.snapshot(now)
            open_ = st.open_prep(b.item)
            snap["cooking"] = len(open_)
            snap["ready_in"] = round(min(o.pred_p50 for o in open_)) if open_ else None
            tte = snap["time_to_empty"]
            snap["status"] = ("out" if snap["qty"] < 1 else "low" if (tte is not None and tte < 900) or snap["fill"] < 0.2
                              else "ok")
            out.append(snap)
        rank = {"out": 0, "low": 1, "ok": 2}
        out.sort(key=lambda b: (rank[b["status"]], b["time_to_empty"] if b["time_to_empty"] is not None else 1e9))
        return out[:6]

    def station_context(self, wid: str, station: str, now: float) -> dict:
        h, st = self.hub, self.hub.state
        w = st.workers[wid]
        mine = [self.card(h.task_view(t.id)) for t in st.worker_queue(wid) if t.station == station]
        eq = []
        for e_type in sorted(h.station_equipment.get(station, set())):
            e = st.equipment.get(e_type)
            if not e:
                continue
            running = sorted(t.machine_until - now for t in (st.tasks[i] for i in st.active)
                             if t.equipment == e_type and t.state == TaskState.RUNNING and t.machine_until)
            eq.append({"type": e_type, "capacity": e.capacity, "in_use": e.in_use, "down": e.down,
                       "timers": [round(x, 1) for x in running]})
        bins = [b.snapshot(now) for b in st.holding.values() if b.station == station]
        waiting = sum(1 for t in (st.tasks[i] for i in st.active) if t.station == station and t.state == TaskState.READY)
        hint = None
        if w.current_task_id:
            cur = st.tasks[w.current_task_id]
            if cur.station != station:
                hint = f"Your task is at {STATION_NAMES.get(cur.station, cur.station)}"
        return {"station": station, "name": STATION_NAMES.get(station, station), "mine": mine, "equipment": eq,
                "bins": bins, "waiting": waiting, "hint": hint, "payload": station_payload(station), "t": now}

    def hud(self, wid: str) -> dict:
        h, now = self.hub, self.hub.now()
        s = self.session(wid)
        v = h.worker_view(wid)
        v["type"] = "hud"
        v["v"] = PROTOCOL_VERSION
        v["clock_base_hour"] = h.start_hour
        v["shop"] = h.shop
        v["focus"] = self.card(v["current"]) if v["current"] else None
        v["queue"] = [self.card(p) for p in v["paused"]] + [{"title": n["label"], "order": n["order"], "reason": n["reason"]}
                                                           for n in v["next_up"]]
        v["bins"] = self.bins_for(wid, now) if h.state.holding else []
        v["station"] = (self.station_context(wid, s.last_station, now)
                        if s.last_station and now - (s.last_station_at or -1e9) <= STATION_TTL else None)
        v["seen_cup"] = s.last_cup if s.last_cup_at is not None and now - s.last_cup_at <= VERIFY_WINDOW_SEC else None
        v["pending_confirm"] = s.pending_confirm
        v["feed"] = list(h.feed)[-5:]
        v["alerts"] = [a for a in s.alerts if now - a["t"] <= ALERT_TTL]
        v["verify"] = self.verify
        if s.sim:
            v["world"] = self.world()
        return v

    # ------------------------------------------------------------------ inputs
    async def on_input(self, wid: str, msg: dict) -> list[dict]:
        h, st, now = self.hub, self.hub.state, self.hub.now()
        s = self.session(wid)
        op = msg.get("op")
        key = msg.get("key")
        w = st.workers[wid]
        tid = msg.get("task_id") or w.current_task_id
        if op in ("repeat", "read"):
            cur = h.task_view(w.current_task_id) if w.current_task_id else None
            return [{"type": "say", "text": self.card(cur)["speak"] if cur else "No task right now."}]
        if op in ("orders", "whats_new"):
            feed = list(h.feed)[-3:]
            text = ". ".join(f"Order {f['code']}, {f['cups']} {'drink' if f['cups'] == 1 else 'drinks'}" for f in feed) or "No new orders."
            return [{"type": "say", "text": text}]
        if op == "confirm":
            pc = s.pending_confirm
            if not pc:
                return [{"type": "ack", "key": key, "ok": False, "error": "nothing to confirm"}]
            tid, op = pc["task_id"], "done"
            self.stats["overrides"] += 1
            h._sink("glass_override", now, {"worker_id": wid, **pc})
            s.pending_confirm = None
        elif op == "done":
            if not tid or tid not in st.tasks:
                return [{"type": "ack", "key": key, "ok": False, "error": "no current task"}]
            t = st.tasks[tid]
            expected = self.cup_code(t) if t.type in CUP_VERIFY_TYPES else None
            res = verify_cup(expected, s.last_cup, s.last_cup_at, now)
            if self.verify and res == "mismatch":
                s.pending_confirm = {"task_id": tid, "expected": expected, "seen": s.last_cup, "at": now}
                self.stats["wrong_cup_caught"] += 1
                a = s.alert("error", f"Wrong cup? You're holding {s.last_cup}; this step is for {expected}. "
                                     f"Say 'confirm' to override.", now, "wrong_cup", expected=expected, seen=s.last_cup)
                h._sink("glass_wrong_cup", now, {"worker_id": wid, "task_id": tid, "expected": expected, "seen": s.last_cup})
                return [{"type": "ack", "key": key, "ok": False, "error": "wrong_cup", "alert": a}]
            self.stats[{"match": "verified_done", "unseen": "unverified_done", "n/a": "done_no_cup"}[res]] += 1
            s.pending_confirm = None
            s.alerted_cup = None
        if not tid:
            return [{"type": "ack", "key": key, "ok": False, "error": "no current task"}]
        res = await self.act(tid, op, wid, key)
        return [{"type": "ack", "key": key, **res}]

    async def on_vision(self, wid: str, msg: dict) -> list[dict]:
        h, st, now = self.hub, self.hub.state, self.hub.now()
        s = self.session(wid)
        kind, value = msg.get("kind"), msg.get("value")
        if msg.get("payload"):
            m = parse_payload(msg["payload"])
            kind, value = m.kind, m.value
        if kind == "station":
            fresh = not (s.last_station == value and now - (s.last_station_at or -1e9) < DEDUPE_SEC)
            s.last_station, s.last_station_at = value, now
            if not fresh:
                return []
            self.stats["markers_seen"] += 1
            return [{"type": "vision_ack", "kind": "station", "value": value,
                     "station": self.station_context(wid, value, now)}]
        if kind != "cup" or not value:
            self.stats["unknown_seen"] += 1
            return [{"type": "vision_ack", "kind": "unknown", "value": value}]
        fresh = not (s.last_cup == value and now - (s.last_cup_at or -1e9) < DEDUPE_SEC)
        s.last_cup, s.last_cup_at = value, now
        if not fresh:
            return []
        self.stats["cups_seen"] += 1
        found = self.find_cup(value)
        if not found:
            a = s.alert("warn", f"Unknown cup label {value}", now, "unknown_cup")
            return [{"type": "vision_ack", "kind": "cup", "value": value, "result": "unknown", "alert": a}]
        o, unit = found
        status = self.cup_status(o, unit)
        w = st.workers[wid]
        cur = st.tasks[w.current_task_id] if w.current_task_id else None
        new_sight = s.alerted_cup != value     # staring at the same cup must not spam alerts
        a = None
        if cur is not None and self.cup_code(cur) == value:
            result = "match"
            self.stats["cup_match"] += 1
            if s.pending_confirm and s.pending_confirm.get("expected") == value:
                s.pending_confirm = None
                a = s.alert("ok", f"Right cup {value} - say 'done'", now, "cup_ok")
            elif new_sight:
                a = s.alert("ok", f"✓ {value} · {status['summary']}", now, "cup_ok")
            if cur.state == TaskState.ASSIGNED and self.autostart:
                try:
                    await self.act(cur.id, "start", wid, None)
                    self.stats["auto_start"] += 1
                except HTTPException:
                    pass
        else:
            result = "other"
            if new_sight:
                nxt = status["next"]
                if nxt:
                    where = STATION_NAMES.get(nxt["station"], nxt["station"])
                    who = "you, next" if nxt["assigned_to"] == wid else (nxt["assigned_to"] or "unassigned")
                    text = f"{value}: {nxt['label']} at {where} ({who})"
                else:
                    text = f"{value}: {status['state']}"
                a = s.alert("info", text, now, "cup_info")
        s.alerted_cup = value
        return [{"type": "vision_ack", "kind": "cup", "value": value, "result": result, "cup": status, "alert": a}]

    # ------------------------------------------------------------------ transport
    async def serve(self, ws: WebSocket, wid: str) -> None:
        h = self.hub
        if wid not in h.state.workers or h.network_down:
            await ws.close(code=1013)
            return
        await ws.accept()
        self.sockets.setdefault(wid, set()).add(ws)
        h.last_seen[wid] = time.monotonic()
        h._last_push.pop(("glass", wid), None)
        try:
            await ws.send_json(self.hud(wid))
            while True:
                msg = await ws.receive_json()
                h.last_seen[wid] = time.monotonic()
                kind = msg.get("type") or ("input" if "op" in msg else "")
                out: list[dict] = []
                try:
                    if kind == "ping" or msg.get("op") == "ping":
                        out = [{"type": "pong", "now": h.now()}]
                    elif kind == "hello":
                        s = self.session(wid)
                        s.device = msg.get("device") or {}
                        s.sim = bool(msg.get("sim"))
                        h._sink("glass_hello", h.now(), {"worker_id": wid, "device": s.device, "sim": s.sim})
                        out = [self.hud(wid)]
                    elif h.network_down:
                        raise HTTPException(503, "hub unreachable")
                    elif kind == "input":
                        out = await self.on_input(wid, msg)
                    elif kind == "vision":
                        out = await self.on_vision(wid, msg)
                except HTTPException as e:
                    out = [{"type": "ack", "key": msg.get("key"), "ok": False, "error": e.detail, "status": e.status_code}]
                for m in out:
                    await ws.send_json(m)
                h._last_push.pop(("glass", wid), None)
                await h.push()
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            self.sockets.get(wid, set()).discard(ws)

    def labels(self) -> dict:
        """Printable QR payloads: one marker per station + one sticker per open cup."""
        h = self.hub
        stations = [{"station": s, "name": STATION_NAMES.get(s, s), "payload": station_payload(s)} for s in h.stations]
        cups = []
        for o in h.state.orders.values():
            if o.channel.is_internal or o.status in (OrderStatus.PICKED_UP, OrderStatus.CANCELLED):
                continue
            for u in o.units:
                cups.append({"code": u["code"], "payload": cup_payload(u["code"]), "summary": u["summary"],
                             "chips": u["chips"], "order": o.short_code, "channel": o.channel.value})
        return {"stations": stations, "cups": cups}

    async def broadcast(self) -> None:
        if not self.events:
            return
        events, self.events = self.events, []
        for socks in self.sockets.values():
            for ws in list(socks):
                for e in events:
                    with contextlib.suppress(Exception):
                        await ws.send_json(e)

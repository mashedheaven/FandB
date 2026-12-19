"""Virtual employees. Each bot connects over the SAME WebSocket API as a real device.

Plain bots use the employee app's ``/ws/worker/{id}``; *glass bots* wear simulated
smart glasses and use the Glass Protocol at ``/ws/glass/{id}``: they "look at" each
cup's label (a ``vision`` event) when they pick it up and before they say "done".

Behaviour (env):
  ACK_DELAY       seconds to read the screen before starting (default 3)
  TASK_SIGMA      lognormal noise on task time (default 0.25)
  ERROR_RATE      probability a built item is wrong -> remake (default 0.02)
  MISSED_TAP      probability of forgetting to tap Done for 20-60 s (default 0.03)
  GLASS_BOTS      "all" | "none" | comma list of worker ids wearing glasses (default none)
  WRONG_CUP_RATE  probability of picking up the wrong cup at a cup step (default 0.03)
  SEE_RATE        probability the camera reads the right label in time (default 0.92)

With glasses, a wrong cup is caught by the hub (``wrong_cup``) and corrected; without
glasses it would go out wrong. Both are counted so a SIL run measures what the camera
check is worth. Bots queue actions with idempotency keys while disconnected and replay
them on reconnect - the same contract as the PWA.

Run: uvicorn sil.staff_sim:app  (it polls the hub and spawns one bot per bot worker)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import random
import uuid
from typing import Optional

import httpx
import websockets
from fastapi import FastAPI

from kitchen_core.clock import RemoteClock

from .common import HUB_URL, make_clock

log = logging.getLogger("staff-sim")
clock = make_clock()

ACK_DELAY = float(os.environ.get("ACK_DELAY", "3"))
TASK_SIGMA = float(os.environ.get("TASK_SIGMA", "0.25"))
ERROR_RATE = float(os.environ.get("ERROR_RATE", "0.02"))
MISSED_TAP = float(os.environ.get("MISSED_TAP", "0.03"))
SWITCH_COST = float(os.environ.get("SWITCH_COST", "20"))
WRONG_CUP_RATE = float(os.environ.get("WRONG_CUP_RATE", "0.03"))
SEE_RATE = float(os.environ.get("SEE_RATE", "0.92"))
SEED = int(os.environ.get("SEED", "1"))
WS_URL = HUB_URL.replace("http://", "ws://").replace("https://", "wss://")
REMAKE_TYPES = ("assemble", "build_drink")
from kitchen_core.glass_protocol import CUP_VERIFY_TYPES as CUP_STEPS  # noqa: E402  (labelled-cup steps)


def wears_glasses(wid: str) -> bool:
    g = os.environ.get("GLASS_BOTS", "none").strip().lower()
    return g == "all" or wid.lower() in {x.strip() for x in g.split(",")}


class Bot:
    def __init__(self, wid: str, run_id: str, glass: bool = False):
        self.wid = wid
        self.glass = glass
        self.rng = random.Random(f"{SEED}-{wid}-{run_id}")
        self.factor = math.exp(self.rng.gauss(0, 0.10))
        self.view: Optional[dict] = None
        self.pending: dict[str, dict] = {}       # key -> message (unacked)
        self.outbox: asyncio.Queue = asyncio.Queue()
        self.ws = None
        self.remaining: dict[str, float] = {}
        self.started: set[str] = set()
        self.finished: set[str] = set()
        self.blocked: set[str] = set()           # task ids whose "done" the hub rejected as wrong cup
        self.stats = {"tasks": 0, "remakes": 0, "missed_taps": 0, "reconnects": 0, "replayed": 0, "rejected_acks": 0,
                      "glass": glass, "cups_shown": 0, "wrong_cup_made": 0, "wrong_cup_caught": 0,
                      "wrong_cup_shipped": 0}

    # ------------------------------------------------------------------ transport
    def send(self, op: str, task_id: str) -> None:
        key = f"{self.wid}-{op}-{task_id}-{uuid.uuid4().hex[:6]}"
        msg = {"op": op, "task_id": task_id, "key": key}
        if self.glass:
            msg["type"] = "input"
        self.pending[key] = msg
        self.outbox.put_nowait(msg)

    async def show_cup(self, code: str) -> None:
        """Glass bots: the camera reads a cup label (ephemeral, not queued while offline)."""
        if self.ws is None:
            return
        with contextlib.suppress(Exception):
            await self.ws.send(json.dumps({"type": "vision", "kind": "cup", "value": code}))
            self.stats["cups_shown"] += 1

    async def connection(self):
        backoff = 0.5
        path = f"/ws/glass/{self.wid}" if self.glass else f"/ws/worker/{self.wid}"
        while True:
            try:
                async with websockets.connect(f"{WS_URL}{path}", open_timeout=3) as ws:
                    self.ws = ws
                    backoff = 0.5
                    if self.glass:
                        await ws.send(json.dumps({"type": "hello", "device": {"kind": "bot", "profile": "sim-bot"}}))
                    for msg in list(self.pending.values()):   # replay unacked actions (idempotent)
                        self.stats["replayed"] += 1
                        await ws.send(json.dumps(msg))
                    sender = asyncio.create_task(self._sender(ws))
                    try:
                        async for raw in ws:
                            m = json.loads(raw)
                            t = m.get("type")
                            if t in ("view", "hud"):
                                self.view = m
                            elif t == "ack":
                                msg = self.pending.pop(m.get("key"), None)
                                if not m.get("ok"):
                                    self.stats["rejected_acks"] += 1
                                    if m.get("error") == "wrong_cup" and msg:
                                        self.blocked.add(msg["task_id"])
                    finally:
                        sender.cancel()
            except Exception:
                pass
            self.ws = None
            self.stats["reconnects"] += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 5.0)

    async def _sender(self, ws):
        while True:
            msg = await self.outbox.get()
            if msg["key"] in self.pending:
                await ws.send(json.dumps(msg))

    # ------------------------------------------------------------------ behaviour
    def _wrong_code(self, code: str) -> str:
        order, _, unit = code.partition("-")
        try:
            return f"{(int(order) % 999) + 1:03d}-{unit or 1}"
        except ValueError:
            return f"{code}x"

    async def _finish_cup_step(self, cur: dict) -> None:
        """Say 'done' on a cup step, possibly holding the wrong cup."""
        tid, code = cur["id"], cur["cup"]["code"]
        wrong = self.rng.random() < WRONG_CUP_RATE
        if wrong:
            self.stats["wrong_cup_made"] += 1
            if not self.glass:
                self.stats["wrong_cup_shipped"] += 1   # nobody checks: the wrong drink goes out
                self.send("done", tid)
                return
            await self.show_cup(self._wrong_code(code))
            self.send("done", tid)
            for _ in range(40):                          # wait for the hub's verdict
                if tid in self.blocked or not any(m["task_id"] == tid for m in self.pending.values()):
                    break
                await asyncio.sleep(0.05)
            if tid in self.blocked:
                self.stats["wrong_cup_caught"] += 1
                self.blocked.discard(tid)
                await clock.sleep(5.0)                   # put it down, find the right cup
                await self.show_cup(code)
                self.send("done", tid)
            else:
                self.stats["wrong_cup_shipped"] += 1
            return
        if self.glass and self.rng.random() < SEE_RATE:
            await self.show_cup(code)
        self.send("done", tid)

    async def work(self):
        last: Optional[str] = None
        while True:
            cur = (self.view or {}).get("current")
            if not cur or cur["id"] in self.finished:
                await clock.sleep(1.0)
                continue
            tid = cur["id"]
            if last and last != tid and self.remaining.get(last, 0) > 0 and cur.get("micro"):
                await clock.sleep(SWITCH_COST / 2)          # put the current job down safely
            last = tid
            if tid not in self.started:
                await clock.sleep(ACK_DELAY)
                self.started.add(tid)
                if self.glass and cur.get("cup") and self.rng.random() < SEE_RATE:
                    await self.show_cup(cur["cup"]["code"])  # picking the cup up starts the step
                if cur["state"] == "assigned":
                    self.send("start", tid)
            if tid not in self.remaining:
                self.remaining[tid] = cur["hands_sec"] * self.factor * math.exp(self.rng.gauss(0, TASK_SIGMA))
            step = min(1.0, self.remaining[tid])
            await clock.sleep(step)
            self.remaining[tid] -= step
            if self.remaining[tid] > 1e-6:
                continue
            if self.rng.random() < MISSED_TAP:
                self.stats["missed_taps"] += 1
                await clock.sleep(self.rng.uniform(20, 60))
            self.finished.add(tid)
            if cur.get("cup") and cur["type"] in CUP_STEPS:
                await self._finish_cup_step(cur)
            else:
                self.send("done", tid)
            self.stats["tasks"] += 1
            if cur["type"].startswith(REMAKE_TYPES) and self.rng.random() < ERROR_RATE:
                self.stats["remakes"] += 1
                await clock.sleep(5.0)                          # noticed the wrong item at the pass
                self.finished.discard(tid)
                self.started.discard(tid)
                self.remaining.pop(tid, None)
                self.send("remake", tid)
            # wait for the hub to move us on (or give up after a few seconds)
            for _ in range(30):
                c2 = (self.view or {}).get("current")
                if not c2 or c2["id"] != tid:
                    break
                await asyncio.sleep(0.05)
            if cur.get("micro"):
                await clock.sleep(SWITCH_COST / 2)              # pick the original job back up

    async def run(self):
        await asyncio.gather(self.connection(), self.work())


class Supervisor:
    def __init__(self):
        self.run_id: Optional[str] = None
        self.bots: dict[str, Bot] = {}
        self.tasks: list[asyncio.Task] = []

    async def loop(self):
        async with httpx.AsyncClient(timeout=3.0) as c:
            while True:
                try:
                    h = (await c.get(f"{HUB_URL}/health")).json()
                    if h["run_id"] != self.run_id:
                        for t in self.tasks:
                            t.cancel()
                        self.tasks, self.bots = [], {}
                        self.run_id = h["run_id"]
                        workers = (await c.get(f"{HUB_URL}/api/workers")).json()
                        for w in workers:
                            if w["bot"]:
                                b = Bot(w["id"], self.run_id, glass=wears_glasses(w["id"]))
                                self.bots[w["id"]] = b
                                self.tasks.append(asyncio.create_task(b.run()))
                        log.info("run %s: spawned %d bots (%d with glasses)", self.run_id, len(self.bots),
                                 sum(b.glass for b in self.bots.values()))
                except Exception as e:
                    log.debug("hub not reachable: %s", e)
                await asyncio.sleep(1.0)


sup = Supervisor()


@contextlib.asynccontextmanager
async def lifespan(app):
    ts = [asyncio.create_task(sup.loop())]
    if isinstance(clock, RemoteClock):
        ts.append(asyncio.create_task(clock.run_sync()))
    yield
    for t in ts + sup.tasks:
        t.cancel()


app = FastAPI(title="SIL staff simulator", lifespan=lifespan)


@app.get("/stats")
async def stats():
    return {"run_id": sup.run_id, "bots": {w: {**b.stats, "factor": round(b.factor, 3), "connected": b.ws is not None,
                                               "pending": len(b.pending)} for w, b in sup.bots.items()}}

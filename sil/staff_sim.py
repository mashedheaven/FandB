"""Virtual employees. Each bot connects over the SAME WebSocket API as the React app.

Behaviour (configurable via env):
  ACK_DELAY      seconds to read the screen before tapping Start (default 3)
  TASK_SIGMA     lognormal noise on task time (default 0.25)
  ERROR_RATE     probability an assembled item is wrong -> remake (default 0.02)
  MISSED_TAP     probability of forgetting to tap Done for 20-60 s (default 0.03)
Bots queue Start/Done actions with idempotency keys while disconnected (e.g. the
network_drop scenario) and replay them on reconnect - the same contract as the PWA.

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
SEED = int(os.environ.get("SEED", "1"))
WS_URL = HUB_URL.replace("http://", "ws://").replace("https://", "wss://")


class Bot:
    def __init__(self, wid: str, run_id: str):
        self.wid = wid
        self.rng = random.Random(f"{SEED}-{wid}-{run_id}")
        self.factor = math.exp(self.rng.gauss(0, 0.10))
        self.view: Optional[dict] = None
        self.pending: dict[str, dict] = {}       # key -> message (unacked)
        self.outbox: asyncio.Queue = asyncio.Queue()
        self.ws = None
        self.remaining: dict[str, float] = {}
        self.started: set[str] = set()
        self.finished: set[str] = set()
        self.stats = {"tasks": 0, "remakes": 0, "missed_taps": 0, "reconnects": 0, "replayed": 0, "rejected_acks": 0}

    def send(self, op: str, task_id: str) -> None:
        key = f"{self.wid}-{op}-{task_id}-{uuid.uuid4().hex[:6]}"
        msg = {"op": op, "task_id": task_id, "key": key}
        self.pending[key] = msg
        self.outbox.put_nowait(msg)

    async def connection(self):
        backoff = 0.5
        while True:
            try:
                async with websockets.connect(f"{WS_URL}/ws/worker/{self.wid}", open_timeout=3) as ws:
                    self.ws = ws
                    backoff = 0.5
                    for msg in list(self.pending.values()):   # replay unacked actions (idempotent)
                        self.stats["replayed"] += 1
                        await ws.send(json.dumps(msg))
                    sender = asyncio.create_task(self._sender(ws))
                    try:
                        async for raw in ws:
                            m = json.loads(raw)
                            if m.get("type") == "view":
                                self.view = m
                            elif m.get("type") == "ack":
                                self.pending.pop(m.get("key"), None)
                                if not m.get("ok"):
                                    self.stats["rejected_acks"] += 1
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
            self.send("done", tid)
            self.stats["tasks"] += 1
            if cur["type"].startswith("assemble") and self.rng.random() < ERROR_RATE:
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
                                b = Bot(w["id"], self.run_id)
                                self.bots[w["id"]] = b
                                self.tasks.append(asyncio.create_task(b.run()))
                        log.info("run %s: spawned %d bots", self.run_id, len(self.bots))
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

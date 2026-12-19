"""Order generator: replays a scenario's order stream on the virtual clock.

In-store orders -> hub POS API; GrabFood/foodpanda orders -> the mock platforms, which
deliver them to the hub via webhooks. Scenario perturbations (fryer down, stock-out,
staff off, network drop) are applied through hub admin endpoints at their times.

Uses kitchen_core.scenarios.generate_orders, i.e. exactly the stream the SimPy lab sees
for the same (scenario, seed).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

import httpx
from fastapi import FastAPI, HTTPException

from kitchen_core.clock import RemoteClock
from kitchen_core.models import Channel
from kitchen_core.scenarios import get_scenario, generate_orders

from .common import FOODPANDA_URL, GRAB_URL, HUB_URL, make_clock

log = logging.getLogger("order-gen")
clock = make_clock()
RUN: dict = {"task": None, "status": "idle"}


async def _post(c, url, json):
    for attempt in range(5):
        try:
            r = await c.post(url, json=json)
            return r
        except httpx.HTTPError as e:
            log.warning("POST %s failed: %s", url, e)
            await asyncio.sleep(0.5 * 2**attempt)
    return None


async def run(scenario: str, seed: int, duration: float | None = None):
    sc = get_scenario(scenario)
    specs = [s for s in generate_orders(sc, seed) if duration is None or s.t < duration]
    events = sorted(sc.events, key=lambda e: e.t)
    timeline = [(s.t, "order", s) for s in specs] + [(e.t, "event", e) for e in events]
    timeline.sort(key=lambda x: x[0])
    RUN.update(status="running", scenario=scenario, seed=seed, total=len(specs), sent=0, rejected=0, events_applied=0)
    async with httpx.AsyncClient(timeout=5.0) as c:
        for t, kind, obj in timeline:
            await clock.sleep(max(0.0, t - clock.now()))
            if kind == "order":
                s = obj
                if s.channel.is_delivery:
                    base = GRAB_URL if s.channel == Channel.GRABFOOD else FOODPANDA_URL
                    await _post(c, f"{base}/sim/orders", s.to_wire())
                else:
                    r = await _post(c, f"{HUB_URL}/api/pos/orders", {
                        "channel": s.channel.value, "external_id": f"POS-{s.seq}",
                        "items": [{"menu_id": it[0], "qty": it[1], "mods": (it[2] if len(it) > 2 else {}) or {}}
                                  for it in s.items],
                        "promise_sec": s.promise_offset})
                    if r is not None and r.status_code == 409:
                        RUN["rejected"] += 1
                RUN["sent"] += 1
            else:
                e = obj
                p = e.params
                if e.kind == "equipment_capacity":
                    await _post(c, f"{HUB_URL}/api/equipment/{p['type']}", {"delta": p["delta"]})
                elif e.kind in ("equipment_down", "equipment_up"):
                    await _post(c, f"{HUB_URL}/api/equipment/{p['type']}", {"down": e.kind == "equipment_down"})
                elif e.kind == "stockout":
                    await _post(c, f"{HUB_URL}/api/inventory/{p['ingredient']}", {"set": 0})
                elif e.kind in ("worker_off", "worker_on"):
                    await _post(c, f"{HUB_URL}/api/workers/{p['worker']}/active", {"active": e.kind == "worker_on"})
                elif e.kind == "network_drop":
                    await _post(c, f"{HUB_URL}/admin/network", {"duration": p.get("duration", 180)})
                elif e.kind == "bin_empty":
                    await _post(c, f"{HUB_URL}/api/holding/{p['item']}", {"empty": True})
                RUN["events_applied"] += 1
    RUN["status"] = "done"
    RUN["finished_at"] = clock.now()


@contextlib.asynccontextmanager
async def lifespan(app):
    t = asyncio.create_task(clock.run_sync()) if isinstance(clock, RemoteClock) else None
    yield
    if t:
        t.cancel()


app = FastAPI(title="SIL order generator", lifespan=lifespan)


@app.post("/run")
async def start(body: dict):
    if RUN.get("task") and not RUN["task"].done():
        RUN["task"].cancel()
    try:
        get_scenario(body.get("scenario", "normal_lunch"))
    except KeyError as e:
        raise HTTPException(422, str(e))
    RUN["task"] = asyncio.create_task(run(body.get("scenario", "normal_lunch"), int(body.get("seed", 1000)),
                                          body.get("duration")))
    return {"ok": True}


@app.post("/stop")
async def stop():
    if RUN.get("task"):
        RUN["task"].cancel()
    RUN["status"] = "stopped"
    return {"ok": True}


@app.get("/status")
async def status():
    return {k: v for k, v in RUN.items() if k != "task"}

"""Mock delivery platforms (GrabFood, foodpanda) for the contained SIL restaurant.

Each mock:
  * accepts scenario orders from order-gen (POST /sim/orders),
  * pushes them to the hub's integration webhook (with occasional duplicate retries,
    as real platforms do),
  * allocates a rider, pushes the ETA, and simulates arrival / handoff,
  * exposes the partner endpoints the hub calls (OAuth2 client-credentials token,
    mark-ready, ready-time update, availability) and records them,
  * reports rider-wait stats measured from the *platform's* side.

Payload shapes are modelled on the published partner APIs and simplified; times are
virtual seconds on the shared clock (real APIs use ISO-8601 timestamps).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import random
import secrets
from dataclasses import dataclass, field
from typing import Optional

import httpx
from fastapi import FastAPI, Header, HTTPException, Request

from kitchen_core.boba import mods_to_modifiers
from kitchen_core.clock import RemoteClock

from .common import HUB_URL, make_clock, webhook_headers

HANDOFF_SEC = 20.0


@dataclass
class Trip:
    ext_id: str
    placed: float
    eta: float
    arrival_at: float
    accepted: Optional[bool] = None
    arrived: Optional[float] = None
    ready_marked: Optional[float] = None
    collected: Optional[float] = None
    readytime_updates: int = 0


@dataclass
class Variant:
    name: str                 # grabfood | foodpanda
    prefix: str
    token_path: str
    webhook_path: str
    status_path: str

    def order_payload(self, ext_id: str, spec: dict, client_id: str) -> dict: ...
    def status_payload(self, ext_id: str, state: str, **kw) -> dict: ...


class GrabVariant(Variant):
    def order_payload(self, ext_id, spec, client_id):
        return {
            "orderID": ext_id, "shortOrderNumber": ext_id[-5:], "merchantID": "SIL-MERCHANT",
            "partnerMerchantID": "sil-outlet-1", "paymentType": "CASHLESS", "orderTime": spec["t"],
            "items": [{"id": it[0], "quantity": it[1], "price": 0,
                       "modifiers": mods_to_modifiers(it[2]) if len(it) > 2 and it[2] else []} for it in spec["items"]],
            "sil": {"driverETAOffset": spec["rider_eta_offset"], "seq": spec["seq"]},
        }

    def status_payload(self, ext_id, state, **kw):
        p = {"orderID": ext_id, "state": {"allocated": "DRIVER_ALLOCATED", "arrived": "DRIVER_ARRIVED",
                                          "collected": "COLLECTED", "cancelled": "CANCELLED"}[state]}
        if "eta" in kw:
            p["driverETA"] = kw["eta"]
        return p


class PandaVariant(Variant):
    def order_payload(self, ext_id, spec, client_id):
        return {
            "code": ext_id, "token": secrets.token_hex(8), "expeditionType": "delivery",
            "platformRestaurant": {"id": "sil-outlet-1"}, "createdAt": spec["t"],
            "products": [{"remote_code": it[0], "quantity": it[1],
                          "toppings": [{"type": x["groupID"], "remote_code": x["id"]} for x in mods_to_modifiers(it[2])]
                          if len(it) > 2 and it[2] else []} for it in spec["items"]],
            "sil": {"rider_eta_offset": spec["rider_eta_offset"], "seq": spec["seq"]},
        }

    def status_payload(self, ext_id, state, **kw):
        p = {"code": ext_id, "status": {"allocated": "RIDER_ASSIGNED", "arrived": "RIDER_AT_VENDOR",
                                        "collected": "PICKED_UP", "cancelled": "CANCELLED"}[state]}
        if "eta" in kw:
            p["rider_eta"] = kw["eta"]
        return p


def create_app(variant: Variant) -> FastAPI:
    log = logging.getLogger(f"mock.{variant.name}")
    clock = make_clock()
    dup_rate = float(os.environ.get("DUPLICATE_WEBHOOK_RATE", "0.05"))
    S: dict = {}

    def reset_state():
        S.update(trips={}, tokens=set(), calls=[], duplicates=0, rejected=0, auth_failures=0,
                 availability=[], seq=0, tasks=set(), rng=random.Random(int(os.environ.get("SEED", "1"))))

    reset_state()

    @contextlib.asynccontextmanager
    async def lifespan(app):
        t = asyncio.create_task(clock.run_sync()) if isinstance(clock, RemoteClock) else None
        yield
        if t:
            t.cancel()

    app = FastAPI(title=f"mock {variant.name}", lifespan=lifespan)

    def _auth(authorization: Optional[str]):
        tok = (authorization or "").removeprefix("Bearer ").strip()
        if tok not in S["tokens"]:
            S["auth_failures"] += 1
            raise HTTPException(401, "invalid token")

    async def _post(c: httpx.AsyncClient, path: str, payload: dict) -> Optional[httpx.Response]:
        for attempt in range(6):
            try:
                r = await c.post(f"{HUB_URL}{path}", json=payload, headers=webhook_headers())
                if r.status_code < 500:
                    return r
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.3 * 2**attempt)   # platform retry with backoff
        return None

    async def trip_proc(spec: dict):
        S["seq"] += 1
        ext = f"{variant.prefix}-{spec['seq']:05d}"
        now = clock.now()
        trip = Trip(ext, now, now + spec["rider_eta_offset"], now + spec["rider_actual_offset"])
        S["trips"][ext] = trip
        async with httpx.AsyncClient(timeout=5.0) as c:
            payload = variant.order_payload(ext, spec, "sil")
            r = await _post(c, variant.webhook_path, payload)
            if S["rng"].random() < dup_rate:      # duplicate delivery of the same webhook
                S["duplicates"] += 1
                await _post(c, variant.webhook_path, payload)
            trip.accepted = bool(r is not None and r.status_code == 200)
            if not trip.accepted:
                S["rejected"] += 1
                return
            await _post(c, variant.status_path, variant.status_payload(ext, "allocated", eta=trip.eta))
            await clock.sleep(max(0.0, trip.arrival_at - clock.now()))
            trip.arrived = clock.now()
            await _post(c, variant.status_path, variant.status_payload(ext, "arrived"))
            while trip.ready_marked is None:
                await clock.sleep(2.0)
                if clock.now() - trip.arrived > 3600:
                    log.warning("order %s never marked ready", ext)
                    return
            await clock.sleep(HANDOFF_SEC)
            trip.collected = clock.now()
            await _post(c, variant.status_path, variant.status_payload(ext, "collected"))

    def _spawn(coro):
        t = asyncio.create_task(coro)
        S["tasks"].add(t)
        t.add_done_callback(S["tasks"].discard)

    @app.post("/sim/orders")
    async def sim_order(spec: dict):
        _spawn(trip_proc(spec))
        return {"ok": True}

    @app.post("/sim/reset")
    async def sim_reset():
        for t in list(S["tasks"]):
            t.cancel()
        reset_state()
        return {"ok": True}

    @app.get("/sim/stats")
    async def stats():
        trips = [t for t in S["trips"].values() if t.accepted]
        arrived = [t for t in trips if t.arrived is not None and t.ready_marked is not None]
        waits = [max(0.0, t.ready_marked - t.arrived) for t in arrived]
        return {
            "platform": variant.name, "orders": len(S["trips"]), "accepted": len(trips),
            "rejected": S["rejected"], "duplicates_sent": S["duplicates"], "collected": sum(t.collected is not None for t in trips),
            "rider_wait_mean": sum(waits) / len(waits) if waits else None,
            "rider_wait_max": max(waits) if waits else None,
            "rider_waited_share": sum(w > 0 for w in waits) / len(waits) if waits else None,
            "ready_before_arrival_share": sum(t.ready_marked <= t.arrived for t in arrived) / len(arrived) if arrived else None,
            "readytime_updates": sum(t.readytime_updates for t in trips),
            "availability_updates": len(S["availability"]), "auth_failures": S["auth_failures"],
        }

    # ---- partner API (called by the hub)
    @app.post(variant.token_path)
    async def token(request: Request):
        form = await request.form()
        if form.get("grant_type") != "client_credentials":
            raise HTTPException(400, "unsupported grant_type")
        tok = secrets.token_urlsafe(16)
        S["tokens"].add(tok)
        return {"access_token": tok, "token_type": "Bearer", "expires_in": 3600}

    def _mark_ready(ext: str):
        trip = S["trips"].get(ext)
        if not trip:
            raise HTTPException(404, "unknown order")
        if trip.ready_marked is None:
            trip.ready_marked = clock.now()
        S["calls"].append(("ready", ext, clock.now()))

    if variant.name == "grabfood":
        @app.post("/partner/v1/orders/mark")
        async def grab_mark(body: dict, authorization: Optional[str] = Header(None)):
            _auth(authorization)
            if body.get("markStatus") != 1:
                raise HTTPException(400, "markStatus must be 1 (READY)")
            _mark_ready(body["orderID"])
            return {}

        @app.put("/partner/v1/order/readytime")
        async def grab_readytime(body: dict, authorization: Optional[str] = Header(None)):
            _auth(authorization)
            t = S["trips"].get(body["orderID"])
            if t:
                t.readytime_updates += 1
            return {}

        @app.put("/partner/v1/menu/availability")
        async def grab_avail(body: dict, authorization: Optional[str] = Header(None)):
            _auth(authorization)
            S["availability"].append(body)
            return {}
    else:
        @app.put("/v2/orders/{code}/status")
        async def fp_status(code: str, body: dict, authorization: Optional[str] = Header(None)):
            _auth(authorization)
            if body.get("status") != "READY_FOR_PICKUP":
                raise HTTPException(400, "unsupported status")
            _mark_ready(code)
            return {"status": "OK"}

        @app.put("/v2/catalog/availability")
        async def fp_avail(body: dict, authorization: Optional[str] = Header(None)):
            _auth(authorization)
            S["availability"].append(body)
            return {"status": "OK"}

    return app

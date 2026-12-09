"""Outbound calls to delivery platforms (mark ready, update ready time).

Endpoint paths and payloads are *modelled on* the published GrabFood Partner API and
Delivery Hero (foodpanda) Partner API docs/SDKs, simplified for the contained SIL
environment. Verify every field against the official SDK schemas before connecting to
a real staging/sandbox environment.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Optional

import httpx

log = logging.getLogger("hub.platforms")


class _OAuthClient:
    def __init__(self, base: str, token_path: str, client_id: str, secret: str, scope: str = ""):
        self.base = base.rstrip("/")
        self.token_path = token_path
        self.client_id, self.secret, self.scope = client_id, secret, scope
        self._token: Optional[str] = None
        self._exp = 0.0

    def invalidate(self) -> None:
        self._token = None

    async def token(self, c: httpx.AsyncClient) -> str:
        if self._token and time.monotonic() < self._exp - 30:
            return self._token
        r = await c.post(f"{self.base}{self.token_path}", data={
            "grant_type": "client_credentials", "client_id": self.client_id,
            "client_secret": self.secret, "scope": self.scope})
        r.raise_for_status()
        j = r.json()
        self._token = j["access_token"]
        self._exp = time.monotonic() + float(j.get("expires_in", 3600))
        return self._token


class PlatformClient:
    def __init__(self):
        self.grab_url = os.environ.get("GRAB_URL", "")
        self.fp_url = os.environ.get("FOODPANDA_URL", "")
        self.grab = _OAuthClient(self.grab_url, "/grabid/v1/oauth2/token",
                                 os.environ.get("GRAB_CLIENT_ID", "sil-client"),
                                 os.environ.get("GRAB_CLIENT_SECRET", "sil-secret"), "food.partner_api") if self.grab_url else None
        self.fp = _OAuthClient(self.fp_url, "/v2/oauth/token",
                               os.environ.get("FOODPANDA_CLIENT_ID", "sil-client"),
                               os.environ.get("FOODPANDA_CLIENT_SECRET", "sil-secret")) if self.fp_url else None
        self.sent: list[dict] = []   # for tests / debugging
        self.failures = 0

    async def _call(self, method: str, client: _OAuthClient, path: str, json: dict) -> None:
        for attempt in range(4):
            try:
                async with httpx.AsyncClient(timeout=3.0) as c:
                    tok = await client.token(c)
                    r = await c.request(method, f"{client.base}{path}", json=json,
                                        headers={"Authorization": f"Bearer {tok}"})
                    if r.status_code == 401:
                        client.invalidate()          # token revoked/rotated: re-authenticate
                    r.raise_for_status()
                    return
            except Exception as e:  # retry with backoff; the platform call must never block the kitchen
                log.warning("platform call %s %s failed (%s), attempt %d", method, path, e, attempt + 1)
                await asyncio.sleep(0.5 * 2**attempt)
        self.failures += 1

    def _fire(self, coro) -> None:
        try:
            asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            pass

    def mark_ready(self, channel: str, external_id: str) -> None:
        self.sent.append({"op": "ready", "channel": channel, "id": external_id})
        if channel == "grabfood" and self.grab:
            self._fire(self._call("POST", self.grab, "/partner/v1/orders/mark",
                                  {"orderID": external_id, "markStatus": 1}))
        elif channel == "foodpanda" and self.fp:
            self._fire(self._call("PUT", self.fp, f"/v2/orders/{external_id}/status",
                                  {"status": "READY_FOR_PICKUP"}))

    def update_ready_time(self, channel: str, external_id: str, ready_at_virtual: float) -> None:
        self.sent.append({"op": "readytime", "channel": channel, "id": external_id, "t": ready_at_virtual})
        if channel == "grabfood" and self.grab:
            self._fire(self._call("PUT", self.grab, "/partner/v1/order/readytime",
                                  {"orderID": external_id, "newOrderReadyTime": ready_at_virtual}))

    def set_availability(self, unavailable: list[str]) -> None:
        """Auto-86 on both platforms (menu/availability update)."""
        self.sent.append({"op": "86", "items": unavailable})
        if self.grab:
            self._fire(self._call("PUT", self.grab, "/partner/v1/menu/availability",
                                  {"unavailableItemIDs": unavailable}))
        if self.fp:
            self._fire(self._call("PUT", self.fp, "/v2/catalog/availability",
                                  {"unavailable_products": unavailable}))

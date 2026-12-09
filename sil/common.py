"""Shared helpers for SIL services: env, clock, logging."""

from __future__ import annotations

import logging
import os

from kitchen_core.clock import RemoteClock, VirtualClock

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

HUB_URL = os.environ.get("HUB_URL", "http://localhost:8000")
CLOCK_URL = os.environ.get("CLOCK_URL", "http://localhost:8001")
GRAB_URL = os.environ.get("GRAB_URL", "http://localhost:8002")
FOODPANDA_URL = os.environ.get("FOODPANDA_URL", "http://localhost:8003")
WEBHOOK_TOKEN = os.environ.get("WEBHOOK_TOKEN", "")


def make_clock():
    """All SIL services follow the shared clock service (falls back to a local virtual clock)."""
    if os.environ.get("CLOCK_MODE", "remote") == "remote":
        return RemoteClock(CLOCK_URL)
    return VirtualClock(float(os.environ.get("CLOCK_SCALE", "1")))


def webhook_headers() -> dict:
    return {"X-Webhook-Token": WEBHOOK_TOKEN} if WEBHOOK_TOKEN else {}

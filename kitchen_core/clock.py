"""Clock abstraction. Every SIL service reads time through a Clock, never the system clock.

- ``RealClock``: wall time (production).
- ``VirtualClock``: local accelerated clock (scale x), pausable.
- ``RemoteClock``: mirrors the shared ``clock`` service so all containers agree on time.

Virtual time is seconds since the scenario's virtual epoch (e.g. 0 = 11:00).
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float: ...
    async def sleep(self, seconds: float) -> None: ...


class RealClock:
    def now(self) -> float:
        return time.time()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))


@dataclass
class ClockState:
    sim_epoch: float = 0.0      # virtual time at wall_epoch
    wall_epoch: float = 0.0     # monotonic wall time anchor
    scale: float = 1.0
    paused: bool = False
    generation: int = 0         # bumps on reset so clients can detect a new run

    def now(self, wall: float | None = None) -> float:
        if self.paused:
            return self.sim_epoch
        wall = time.monotonic() if wall is None else wall
        return self.sim_epoch + (wall - self.wall_epoch) * self.scale

    def as_wire(self) -> dict:
        # send "now" + scale rather than monotonic anchors (not comparable across hosts)
        return {"now": self.now(), "scale": self.scale, "paused": self.paused, "generation": self.generation}


class VirtualClock:
    def __init__(self, scale: float = 1.0, start: float = 0.0):
        self.state = ClockState(sim_epoch=start, wall_epoch=time.monotonic(), scale=scale)

    def now(self) -> float:
        return self.state.now()

    def reset(self, start: float = 0.0, scale: float | None = None) -> None:
        self.state = ClockState(sim_epoch=start, wall_epoch=time.monotonic(),
                                scale=scale if scale is not None else self.state.scale,
                                generation=self.state.generation + 1)

    def set_scale(self, scale: float) -> None:
        now = self.now()
        self.state.sim_epoch, self.state.wall_epoch, self.state.scale = now, time.monotonic(), scale

    def pause(self) -> None:
        self.state.sim_epoch = self.now()
        self.state.paused = True

    def resume(self) -> None:
        self.state.wall_epoch = time.monotonic()
        self.state.paused = False

    def step(self, seconds: float) -> None:
        self.state.sim_epoch = self.now() + seconds
        self.state.wall_epoch = time.monotonic()

    async def sleep(self, seconds: float) -> None:
        target = self.now() + seconds
        while True:
            remaining = target - self.now()
            if remaining <= 0:
                return
            if self.state.paused:
                await asyncio.sleep(0.05)
                continue
            await asyncio.sleep(min(remaining / self.state.scale, 0.25))


class RemoteClock(VirtualClock):
    """Follows the clock service. Call ``sync()`` periodically (``run_sync`` does it)."""

    def __init__(self, url: str):
        super().__init__()
        self.url = url.rstrip("/")

    def apply(self, wire: dict) -> None:
        self.state = ClockState(sim_epoch=float(wire["now"]), wall_epoch=time.monotonic(),
                                scale=float(wire["scale"]), paused=bool(wire["paused"]),
                                generation=int(wire.get("generation", 0)))

    async def sync(self, client) -> None:
        r = await client.get(f"{self.url}/clock")
        r.raise_for_status()
        self.apply(r.json())

    async def run_sync(self, interval: float = 0.5) -> None:
        import httpx

        async with httpx.AsyncClient(timeout=2.0) as client:
            while True:
                try:
                    await self.sync(client)
                except Exception:
                    pass
                await asyncio.sleep(interval)


def make_clock(mode: str = "real", url: str | None = None, scale: float = 1.0) -> Clock:
    if mode == "real":
        return RealClock()
    if mode == "remote" and url:
        return RemoteClock(url)
    return VirtualClock(scale=scale)

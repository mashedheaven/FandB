"""Virtual-clock service: the single source of time for every SIL container.

GET  /clock                     -> {now, scale, paused, generation}
POST /clock/reset {start, scale}
POST /clock/pause | /clock/resume | /clock/scale {scale} | /clock/step {seconds}

Acceleration of 5-20x is fine for HTTP/WebSocket flows; beyond that network latency
and timeouts distort results, so run soak tests at 1x.
"""

from fastapi import FastAPI

from kitchen_core.clock import VirtualClock

app = FastAPI(title="SIL clock")
clock = VirtualClock(scale=1.0)
clock.pause()


@app.get("/clock")
def get_clock():
    return clock.state.as_wire()


@app.post("/clock/reset")
def reset(body: dict):
    clock.reset(float(body.get("start", 0.0)), float(body.get("scale", 10.0)))
    if body.get("paused"):
        clock.pause()
    return clock.state.as_wire()


@app.post("/clock/pause")
def pause():
    clock.pause()
    return clock.state.as_wire()


@app.post("/clock/resume")
def resume():
    clock.resume()
    return clock.state.as_wire()


@app.post("/clock/scale")
def scale(body: dict):
    clock.set_scale(float(body["scale"]))
    return clock.state.as_wire()


@app.post("/clock/step")
def step(body: dict):
    clock.step(float(body["seconds"]))
    return clock.state.as_wire()

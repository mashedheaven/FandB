"""Scenario runner for the contained SIL restaurant.

    python -m sil.runner --scenario normal_lunch --policy hub --seed 1000 --scale 10
    python -m sil.runner --scenario network_drop --humans w4      # w4 is a human on a tablet

Steps: reset clock (paused) -> reset hub (policy, roster) + mocks -> start order-gen ->
resume clock -> wait for the service period and drain -> collect hub metrics, platform
stats, bot stats -> run SimPy with the same (scenario, policy, seed) for a sim-vs-SIL
consistency check -> write reports/sil-*.json and .md.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import httpx

from kitchen_core.scenarios import get_scenario

from .common import CLOCK_URL, FOODPANDA_URL, GRAB_URL, HUB_URL

STAFF_URL = __import__("os").environ.get("STAFF_URL", "http://localhost:8005")
ORDERGEN_URL = __import__("os").environ.get("ORDERGEN_URL", "http://localhost:8004")

COMPARE = ["instore_wait_mean", "instore_wait_p95", "delivery_late_mean", "rider_wait_mean",
           "food_idle_mean", "delivery_e2e_mean", "small_order_wait_mean", "pearls_empty_min", "portions_wasted"]


def wait_for(url: str, timeout: float = 60.0) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise SystemExit(f"service not reachable: {url}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="normal_lunch")
    ap.add_argument("--policy", default="hub")
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--scale", type=float, default=10.0)
    ap.add_argument("--humans", default="", help="comma-separated worker ids driven by people, e.g. w4")
    ap.add_argument("--duration", type=float, default=None, help="override service duration (virtual s)")
    ap.add_argument("--no-sim", action="store_true", help="skip the SimPy consistency run")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)

    sc = get_scenario(a.scenario)
    duration = a.duration or sc.duration
    for u in (f"{HUB_URL}/health", f"{CLOCK_URL}/clock", f"{GRAB_URL}/sim/stats", f"{FOODPANDA_URL}/sim/stats",
              f"{ORDERGEN_URL}/status", f"{STAFF_URL}/stats"):
        wait_for(u)

    c = httpx.Client(timeout=10)
    c.post(f"{ORDERGEN_URL}/stop")
    c.post(f"{CLOCK_URL}/clock/reset", json={"start": 0.0, "scale": a.scale, "paused": True})
    time.sleep(1.5)   # let every service pick up the new clock generation
    humans = [h for h in a.humans.split(",") if h]
    run_id = c.post(f"{HUB_URL}/admin/reset", json={"scenario": a.scenario, "policy": a.policy, "humans": humans}).json()["run_id"]
    c.post(f"{GRAB_URL}/sim/reset")
    c.post(f"{FOODPANDA_URL}/sim/reset")
    # wait for staff-sim to attach bots to this run
    for _ in range(30):
        s = c.get(f"{STAFF_URL}/stats").json()
        if s["run_id"] == run_id and s["bots"]:
            break
        time.sleep(0.5)
    c.post(f"{ORDERGEN_URL}/run", json={"scenario": a.scenario, "seed": a.seed, "duration": duration})
    c.post(f"{CLOCK_URL}/clock/resume")
    wall0 = time.time()
    print(f"run {run_id}: {a.scenario} / {a.policy} / seed {a.seed} at {a.scale}x "
          f"(~{duration / a.scale / 60:.1f} min wall + drain)")

    last = 0.0
    while True:
        time.sleep(2)
        now = c.get(f"{CLOCK_URL}/clock").json()["now"]
        og = c.get(f"{ORDERGEN_URL}/status").json()
        m = c.get(f"{HUB_URL}/api/metrics").json()
        if time.time() - last > 15:
            last = time.time()
            print(f"  t={now/60:6.1f} min  sent={og.get('sent', 0)}/{og.get('total', '?')}  "
                  f"open={m['open_orders']}  completed={m['completed']}")
        if og.get("status") == "done" and now >= duration and m["open_orders"] == 0:
            g, p = c.get(f"{GRAB_URL}/sim/stats").json(), c.get(f"{FOODPANDA_URL}/sim/stats").json()
            if g["collected"] + p["collected"] >= g["accepted"] + p["accepted"]:
                break                       # every rider has collected

        if now > duration + 3600:
            print("  drain timeout: stopping with open orders")
            break

    hub_m = c.get(f"{HUB_URL}/api/metrics").json()
    grab = c.get(f"{GRAB_URL}/sim/stats").json()
    fp = c.get(f"{FOODPANDA_URL}/sim/stats").json()
    staff = c.get(f"{STAFF_URL}/stats").json()
    c.post(f"{CLOCK_URL}/clock/pause")

    result = {"run_id": run_id, "scenario": a.scenario, "policy": a.policy, "seed": a.seed, "scale": a.scale,
              "wall_sec": time.time() - wall0, "hub": hub_m, "grabfood": grab, "foodpanda": fp, "staff": staff}

    if not a.no_sim:
        from dataclasses import replace

        from kitchen_core.scenarios import generate_orders
        from sim.model import KitchenSim
        specs = [s for s in generate_orders(sc, a.seed) if s.t < duration]   # identical stream to order-gen
        result["simpy"] = KitchenSim(replace(sc, duration=duration), a.policy, a.seed, specs=specs).run().metrics

    records = httpx.get(f"{HUB_URL}/api/records", timeout=10).json()
    by_ch = {ch: sum(r["channel"] == ch for r in records) for ch in ("grabfood", "foodpanda")}
    checks = {
        # every generated order is either in the hub or was explicitly rejected (86'd)
        "no_lost_orders": hub_m["orders"] + (hub_m.get("rejected") or 0) == og.get("total"),
        "all_completed": hub_m["unfinished"] == 0,
        # duplicate webhooks did not create duplicate orders
        "no_duplicate_orders": by_ch["grabfood"] == grab["accepted"] and by_ch["foodpanda"] == fp["accepted"],
        # every accepted delivery order was marked ready and collected by its rider
        "all_collected": (grab["collected"] + fp["collected"]) == (grab["accepted"] + fp["accepted"]),
    }
    result["checks"] = checks
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"sil-{a.scenario}-{a.policy}-{a.seed}-{time.strftime('%Y%m%d-%H%M%S')}"
    stem.with_suffix(".json").write_text(json.dumps(result, indent=2, default=str))

    def f(x):
        return "-" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.1f}"

    lines = [f"# SIL run {run_id}", "", f"{a.scenario} / {a.policy} / seed {a.seed} / {a.scale}x, "
             f"{result['wall_sec'] / 60:.1f} min wall", "",
             "| metric | SIL (hub) | SimPy | diff % |", "|---|---|---|---|"]
    for k in COMPARE:
        sv = result.get("simpy", {}).get(k)
        hv = hub_m.get(k)
        d = f"{100 * (hv - sv) / sv:+.0f}%" if hv is not None and sv and not math.isnan(sv) else "-"
        lines.append(f"| {k} | {f(hv)} | {f(sv)} | {d} |")
    lines += ["", f"- orders: {hub_m['orders']} (rejected {hub_m.get('rejected')}), unfinished {hub_m['unfinished']}",
              f"- GrabFood: {grab['accepted']} accepted, {grab['duplicates_sent']} duplicate webhooks, "
              f"rider wait (platform view) {f(grab['rider_wait_mean'])} s",
              f"- foodpanda: {fp['accepted']} accepted, {fp['duplicates_sent']} duplicate webhooks, "
              f"rider wait (platform view) {f(fp['rider_wait_mean'])} s",
              f"- bots: " + ", ".join(f"{w}{' (glasses)' if b.get('glass') else ''}: {b['tasks']} tasks, "
                                     f"{b['reconnects']} reconnects, {b['replayed']} replayed"
                                     for w, b in staff["bots"].items())]
    bots = staff["bots"].values()
    made = sum(b.get("wrong_cup_made", 0) for b in bots)
    if made or any(b.get("glass") for b in bots):
        caught = sum(b.get("wrong_cup_caught", 0) for b in bots)
        shipped = sum(b.get("wrong_cup_shipped", 0) for b in bots)
        g = hub_m.get("glass") or {}
        lines += ["", "## Smart-glasses cup check", "",
                  f"- wrong cups picked up by bots: {made} -> caught by the camera check: {caught}, "
                  f"went out wrong: {shipped}",
                  f"- hub: {g.get('verified_done', 0)} steps verified by camera, {g.get('unverified_done', 0)} unverified, "
                  f"{g.get('wrong_cup_caught', 0)} wrong-cup blocks, {g.get('overrides', 0)} overrides, "
                  f"{g.get('auto_start', 0)} hands-free starts, {g.get('cups_seen', 0)} cup sightings"]
    lines += ["", "Checks: " + ", ".join(f"{k}={'PASS' if v else 'FAIL'}" for k, v in checks.items()), ""]
    md = "\n".join(lines)
    stem.with_suffix(".md").write_text(md)
    print(md)
    print(f"-> {stem}.json / .md")


if __name__ == "__main__":
    main()

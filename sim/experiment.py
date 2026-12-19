"""Experiment runner: replications x policies x scenarios with common random numbers.

    python -m sim.experiment --policies fcfs,hub --scenarios normal_lunch,delivery_surge --reps 30
    python -m sim.experiment --policies hub --sweep K=1,2,4 --reps 20
    python -m sim.experiment --policies fcfs,hub --noise 0.3      # prediction error robustness

Each (policy, scenario, seed) is an independent terminating replication; the same seed
gives every policy the identical order stream and task-time noise (CRN), so we report
paired-difference confidence intervals against the baseline policy.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

import numpy as np
from scipy import stats

from kitchen_core.policy import get_policy
from kitchen_core.scenarios import SCENARIOS, get_scenario

from .model import SimConfig, run_once

# metric -> direction (+1: higher is better, -1: lower is better)
KEY_METRICS = {
    "delivery_late_mean": -1,
    "rider_wait_mean": -1,
    "rider_wait_p90": -1,
    "food_idle_mean": -1,
    "delivery_e2e_mean": -1,
    "instore_wait_mean": -1,
    "instore_wait_p95": -1,
    "instore_wait_max": -1,
    "small_order_wait_mean": -1,
    "large_order_wait_mean": -1,
    "util_spread": -1,
    "micro_per_worker_h": 0,
    # holding bins (bubble tea): minutes the pearl bin was empty, portions thrown away
    "pearls_empty_min": -1,
    "stock_empty_min": -1,
    "portions_wasted": -1,
}
NAN = float("nan")


def _job(args):
    sc_name, pol_name, overrides, seed, simcfg = args
    pol = get_policy(pol_name, **overrides)
    m = run_once(get_scenario(sc_name), pol, seed, SimConfig(**simcfg))
    return sc_name, pol_name, json.dumps(overrides, sort_keys=True), seed, m


def paired_ci(a: list[float], b: list[float], level: float = 0.95) -> tuple[float, float, float]:
    """Mean of (a - b) with a t-based CI. NaN pairs are dropped."""
    d = np.array([x - y for x, y in zip(a, b) if not (math.isnan(x) or math.isnan(y))])
    if len(d) < 2:
        return float("nan"), float("nan"), float("nan")
    m, se = float(d.mean()), float(d.std(ddof=1) / math.sqrt(len(d)))
    h = float(stats.t.ppf(0.5 + level / 2, len(d) - 1)) * se
    return m, m - h, m + h


def run_grid(policies, scenarios, reps, base_seed=1000, overrides_list=None, simcfg=None, workers=None):
    overrides_list = overrides_list or [{}]
    simcfg = asdict(simcfg or SimConfig())
    jobs = [(sc, pol, ov, base_seed + r, simcfg)
            for sc in scenarios for pol in policies for ov in overrides_list for r in range(reps)]
    rows = []
    with ProcessPoolExecutor(max_workers=workers or os.cpu_count()) as ex:
        for sc, pol, ov, seed, m in ex.map(_job, jobs, chunksize=2):
            rows.append({"scenario": sc, "policy": pol, "overrides": ov, "seed": seed, **m})
    return rows


def summarise(rows, baseline: str):
    """Per scenario & policy: mean of each metric and paired diff vs baseline."""
    out = []
    by = {}
    for r in rows:
        by.setdefault((r["scenario"], r["policy"], r["overrides"]), {})[r["seed"]] = r
    for (sc, pol, ov), runs in sorted(by.items()):
        base = by.get((sc, baseline, "{}"))
        seeds = sorted(runs)
        entry = {"scenario": sc, "policy": pol, "overrides": ov, "n": len(seeds)}
        for k in KEY_METRICS:
            vals = [runs[s].get(k, NAN) for s in seeds]
            if not any(not math.isnan(v) for v in vals):
                continue          # metric not applicable to this scenario (e.g. no holding bins)
            entry[k] = float(np.nanmean(vals))
            if base and (pol != baseline or ov != "{}"):
                common = [s for s in seeds if s in base]
                entry[k + "_diff"] = paired_ci([runs[s].get(k, NAN) for s in common], [base[s].get(k, NAN) for s in common])
        out.append(entry)
    return out


def gate(summary, baseline: str, policy: str, overrides: str = "{}") -> dict:
    """The simulation-to-pilot gate (criterion 2 of the plan) for one policy."""
    res = {}
    for e in summary:
        if e["policy"] != policy or e["overrides"] != overrides:
            continue
        def improved(k):
            d = e.get(k + "_diff")
            return d is not None and not math.isnan(d[2]) and d[2] < 0       # CI entirely below zero
        def not_worse(k):
            d = e.get(k + "_diff")
            return d is not None and not math.isnan(d[1]) and d[1] <= 0      # CI not entirely above zero
        res[e["scenario"]] = {
            "delivery_lateness_improved": improved("delivery_late_mean"),
            "rider_wait_improved": improved("rider_wait_mean"),
            "food_idle_improved": improved("food_idle_mean"),
            "instore_p95_not_worse": not_worse("instore_wait_p95"),
            "instore_max_not_worse": not_worse("instore_wait_max"),
        }
    return res


def fmt(x):
    return "-" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.1f}"


def report_md(summary, baseline, reps, args_line, gate_results) -> str:
    lines = [f"# Policy lab report", "", f"`{args_line}`", "",
             f"{reps} replications per cell, common random numbers, 95% paired CIs vs **{baseline}**. Times in seconds.", ""]
    scenarios = sorted({e["scenario"] for e in summary})
    base_show = ["delivery_late_mean", "rider_wait_mean", "food_idle_mean", "delivery_e2e_mean",
                 "instore_wait_mean", "instore_wait_p95", "instore_wait_max", "small_order_wait_mean", "large_order_wait_mean"]
    for sc in scenarios:
        rows = [e for e in summary if e["scenario"] == sc]
        show = base_show + [k for k in ("pearls_empty_min", "portions_wasted") if any(k in e for e in rows)]
        lines += [f"## {sc}", "", f"_{SCENARIOS[sc].description}_", ""]
        lines.append("| policy | " + " | ".join(show) + " |")
        lines.append("|---|" + "---|" * len(show))
        for e in [e for e in summary if e["scenario"] == sc]:
            label = e["policy"] + ("" if e["overrides"] == "{}" else f" {e['overrides']}")
            cells = []
            for k in show:
                d = e.get(k + "_diff")
                if d and not math.isnan(d[0]):
                    sig = "**" if (d[1] > 0 or d[2] < 0) else ""
                    cells.append(f"{fmt(e.get(k))} ({sig}{d[0]:+.1f} [{d[1]:+.1f}, {d[2]:+.1f}]{sig})")
                else:
                    cells.append(fmt(e.get(k)))
            lines.append(f"| {label} | " + " | ".join(cells) + " |")
        lines.append("")
    if gate_results:
        lines += ["## Simulation-to-pilot gate (criterion 2)", "",
                  "Pass = delivery lateness AND rider wait improve (CI < 0) without in-store p95/max getting significantly worse, in >= 6 scenarios.", ""]
        for pol, res in gate_results.items():
            passed = [sc for sc, r in res.items()
                      if r["delivery_lateness_improved"] and r["rider_wait_improved"]
                      and r["instore_p95_not_worse"] and r["instore_max_not_worse"]]
            lines.append(f"- **{pol}**: passes in {len(passed)}/{len(res)} scenarios "
                         f"({', '.join(passed) or 'none'}) -> **{'PASS' if len(passed) >= 6 else 'NOT YET'}**")
            for sc, r in res.items():
                lines.append(f"  - {sc}: " + ", ".join(f"{k}={'yes' if v else 'no'}" for k, v in r.items()))
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--policies", default="fcfs,spt,fcfs_jit,atc_rules,atc_jit,hub")
    ap.add_argument("--baseline", default="fcfs")
    ap.add_argument("--scenarios", default="normal_lunch,delivery_surge,staff_sick,fryer_down,catering,stockout,platform_glitch")
    ap.add_argument("--reps", type=int, default=30)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--sweep", action="append", default=[], help="param=v1,v2 (applies to non-baseline policies)")
    ap.add_argument("--noise", type=float, default=0.0, help="lognormal sd of prediction error")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--workers", type=int, default=None)
    a = ap.parse_args(argv)

    policies = [p for p in a.policies.split(",") if p]
    if a.baseline not in policies:
        policies.insert(0, a.baseline)
    scenarios = [s for s in a.scenarios.split(",") if s]
    overrides_list = [{}]
    for sw in a.sweep:
        key, vals = sw.split("=")

        def cast(v: str):
            if v.lower() in ("true", "false"):
                return v.lower() == "true"
            try:
                return float(v)
            except ValueError:
                return v          # string-valued knobs, e.g. prep_mode=reactive

        overrides_list += [{key: cast(v)} for v in vals.split(",")]
    simcfg = SimConfig(prediction_noise=a.noise)

    t0 = time.time()
    rows = run_grid([p for p in policies if p != a.baseline], scenarios, a.reps, a.seed, overrides_list, simcfg, a.workers)
    rows += run_grid([a.baseline], scenarios, a.reps, a.seed, [{}], simcfg, a.workers)
    summary = summarise(rows, a.baseline)
    gates = {p: gate(summary, a.baseline, p) for p in policies if p != a.baseline}

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    with open(out / f"runs-{stamp}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    md = report_md(summary, a.baseline, a.reps, "python -m sim.experiment " + " ".join(argv or sys.argv[1:]), gates)
    (out / f"report-{stamp}.md").write_text(md)
    print(md)
    print(f"\n{len(rows)} runs in {time.time() - t0:.0f}s -> {out}/report-{stamp}.md")


if __name__ == "__main__":
    main()

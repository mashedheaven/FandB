# FandB – AI Kitchen Hub

A **kitchen dispatcher** for quick-service restaurants that take counter, kiosk, QR, GrabFood and
foodpanda orders at the same time. It breaks every order into a task graph, predicts prep time,
and tells each worker what to do next ("right task, right person, right time"). It also
**releases delivery orders just in time** for rider arrival instead of first-come-first-served.

It ships with two shop types: a burger QSR, and a **bubble tea shop** with per-cup
customisation (size, sugar, ice, toppings) and prep bins (tapioca pearls, brewed tea, cheese
foam) that must be cooked ahead. Workers can follow it on a tablet or hands-free on **smart
glasses**: a device-agnostic HUD that reads cup labels with the camera and catches wrong cups
([docs/ar-glasses.md](docs/ar-glasses.md)).

The repo implements phases 1–4 of the research plan:

| Layer | What | Where |
|---|---|---|
| Shared policy | ATC + aging + max-wait guard, JIT release, batching, Hungarian assignment, micro-task rules, worker override | [`kitchen_core/`](kitchen_core) |
| A. Policy lab | SimPy discrete-event model, replications with common random numbers, paired CIs, sim-to-pilot gate, M/M/c verification | [`sim/`](sim) |
| Hub | FastAPI: POS + platform ingestion, dispatcher loop, WebSockets, event log (SQLite/Postgres), auto-86 | [`hub/`](hub) |
| Employee app | React PWA: worker screen (one task + next up, reason codes, offline outbox), customer status board, manager console | [`employee-app/`](employee-app) |
| B. SIL restaurant | Virtual clock, mock GrabFood/foodpanda partner APIs, order generator, virtual staff over the real WebSocket API, scenario runner | [`sil/`](sil), [`docker-compose.yml`](docker-compose.yml) |
| Learning | Quantile gradient-boosting prep-time model, per-worker speed factors with shrinkage | [`kitchen_core/ml.py`](kitchen_core/ml.py), [`kitchen_core/predict.py`](kitchen_core/predict.py) |
| Bubble tea | Per-cup recipes from modifiers, holding bins with shelf life, forecast vs reactive prep, 3-person roster, shaker/sealer/pot equipment | [`kitchen_core/boba.py`](kitchen_core/boba.py), [`kitchen_core/holding.py`](kitchen_core/holding.py) |
| Smart glasses | Glass Protocol v1 gateway (HUD, cup/station QR sightings, wrong-cup block), glass simulator with 4 device profiles, camera QR reading, voice, WebXR AR | [`hub/glass.py`](hub/glass.py), [`employee-app/src/glass/`](employee-app/src/glass), [`docs/ar-glasses.md`](docs/ar-glasses.md) |

The key design rule: **the SimPy lab and the hub import the same `kitchen_core.KitchenState`**,
so the policy you test is the policy you ship.

## Quick start

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                       # 39 tests
(cd employee-app && npm install && npm run build)    # web app, served by the hub
```

### Smart glasses demo (bubble tea)

```bash
scripts/demo-glass.sh w2 2       # bubble tea rush at 2x, you wear w2's glasses, bots run the rest
```

Open <http://localhost:8000/#/glass/w2>. Look around the simulated shop (drag, or ←→↑↓,
1–6 for stations). Press **F** to pick up your cup (the camera reads its label and the step
starts), **Enter** for done, **G** to grab a wrong cup and see the block, and **C** to confirm.
Switch the device profile between monocular / binocular / spatial / lite, or choose
**Real camera** on a phone and point it at labels printed from `#/labels`. Details and the
protocol for native ports are in [docs/ar-glasses.md](docs/ar-glasses.md).

### Layer A – policy lab

```bash
PYTHONPATH=. .venv/bin/python -m sim.validate        # M/M/c vs Erlang C, Little's law
PYTHONPATH=. .venv/bin/python -m sim.experiment --reps 30          # all policies x 7 scenarios -> reports/
PYTHONPATH=. .venv/bin/python -m sim.experiment --policies fcfs,hub --sweep K=1,2,4 --sweep W_max_instore=300,480
PYTHONPATH=. .venv/bin/python -m sim.experiment --policies fcfs,hub --noise 0.3   # robustness to bad predictions
PYTHONPATH=. .venv/bin/python -m sim.train_prep_model                       # phase-4 prep-time model
```

Policies (`kitchen_core/policy.py`): `fcfs` (baseline), `spt`, `edd`, and ablations `fcfs_jit`,
`atc_rules`, `atc_jit`, plus `hub` (everything). Scenarios (`kitchen_core/scenarios.py`):
`normal_lunch`, `delivery_surge`, `staff_sick`, `fryer_down`, `catering`, `stockout`,
`network_drop`, `platform_glitch`, `quiet`. Bubble tea: `boba_afternoon`, `boba_rush`,
`boba_sealer_jam`, `boba_pearls_burnt`, `boba_quiet`. Try
`--scenarios boba_afternoon --sweep prep_mode=reactive` to separate prep forecasting from
scheduling.

### Layer B – contained virtual restaurant

With Docker:

```bash
docker compose up -d --build
docker compose run --rm runner --scenario normal_lunch --policy hub --scale 10
```

Without Docker (six local uvicorn processes):

```bash
scripts/dev-sil.sh start
PYTHONPATH=. .venv/bin/python -m sil.runner --scenario network_drop --policy hub --scale 20 --duration 6000
scripts/dev-sil.sh stop
```

Open <http://localhost:8000> for the employee app (pick a worker), `#/board` (customer board) and
`#/manager`. Add yourself to a run as a human worker with `--humans w4`; the bots drive the rest.
For UI development: `cd employee-app && npm install && npm run dev` (proxies to the hub on :8000).

Each run writes `reports/sil-*.json|md` with hub metrics, platform-side rider waits, bot stats,
a **SimPy run with the identical order stream** for a sim-vs-SIL consistency check, and
integrity checks (no lost orders, no duplicate orders from webhook retries, every rider collected).

## How the dispatcher decides

For each ready task of order *j* at time *t* (`kitchen_core/policy.py`):

- `slack = due − t − p̂50`, where due = rider ETA − 60 s (delivery) or the promised time (in-store)
- `ATC = (w / p_order) · exp(−max(slack,0) / (K · p̄))`, computed per order. It is then split across
  the order's tasks by **critical-path share**, so the long-cook item starts first and sides finish
  together.
- `score = ATC · (crit_floor + share) · (1 + a · wait / W_ref)` (aging), and `+∞` past `W_max`
  (starvation guard)
- **JIT gate**: delivery tasks are held until `due − p̂80`, unless their station would sit idle
  (and only within 4 min of start-by)
- **Batching**: same-type queued tasks share a fryer basket or grill slot, and held delivery tasks
  releasing within 90 s may join
- **Assignment**: Hungarian over ready units × idle workers. Cost = hands-on time × speed factor
  + rank + off-station + hygiene-zone change + fairness. Unqualified or declined pairs are
  forbidden.
- **Micro-tasks**: ≤ 40 s, only into a *pausable* task with time left, same zone, benefit >
  switch cost, max 2 per worker per 10 min. Everything else waits for a free worker.

Equipment time doesn't occupy the worker: "Loaded – start fryer timer" frees them, and the
follow-up task appears when the timer ends.

## Current findings (simulated, placeholder task times)

Full tables: [`docs/policy-lab-report.md`](docs/policy-lab-report.md) (7 scenarios × 4 policies, 12
replications, CRN, 95% paired CIs vs FCFS; both policies batch fries).

- **JIT release cuts food idle-before-pickup by 128–222 s (~60%) in all 7 scenarios**, without
  making riders wait longer (rider-wait change is −5 to +1 s, never significant). This is the
  most robust win.
- **In-store mean wait drops 7–19 s in every scenario** and small-order wait drops 7–25 s
  (critical-path ATC + Hungarian assignment). In `staff_sick` and `catering`, in-store p95 also
  drops (−49 s, −56 s).
- **Delivery lateness drops significantly** in `catering`, `delivery_surge` and `staff_sick`
  (−5 to −7 s), and non-significantly elsewhere.
- **Trade-off:** in-store *max* wait still gets worse in `catering` (+100 s) and
  `platform_glitch` (+65 s), i.e. bursts with one very large order or many orders at once. That
  is the conservation-law tail. Next levers to try: a lower `W_max` under surge, or a surge-mode
  quick lane.
- **Sim-to-pilot gate: not yet passed.** Rider wait under FCFS is already low here (FCFS starts
  delivery on arrival and the mean rider ETA is 10 min), so "rider wait improves significantly"
  rarely clears. Revisit with real ETA distributions; the Grab 6–11 min figure implies real
  baselines are far worse than this model.
- **Prep-time model:** the quantile GBM cuts p50 error 110 → 93 s MAE and removes most of the
  bias (−75 → −30 s) vs standard times. p80 coverage is 77%.
- **Sim vs SIL** ([`docs/sil-consistency-normal_lunch.md`](docs/sil-consistency-normal_lunch.md)):
  at 10× with bot errors off, the Docker-style restaurant reproduces SimPy within 1–4% on in-store
  and food-idle metrics, and within ~20% on delivery metrics (40 delivery orders, real webhook
  latency). A 3-minute hub outage ([`docs/sil-network_drop.md`](docs/sil-network_drop.md)) lost no
  orders. Bots reconnected and replayed queued taps, and duplicate platform webhooks were
  absorbed.
- **The SIL run caught two real bugs before any pilot.** (1) The hub kept using a revoked
  platform OAuth token, so it never marked delivery orders ready; it now re-authenticates on 401.
  (2) The predictor counted fryer/grill timer seconds as worker backlog, inflating ETAs and
  starting JIT orders late.

### Bubble tea shop

Full tables: [`docs/policy-lab-boba.md`](docs/policy-lab-boba.md) (12 replications, CRN, 95% paired
CIs vs FCFS with a static reorder point for pearls/tea; both use the same two pearl pots).

- **In a boba shop the bottleneck is prepared stock, not the order queue.** On the afternoon
  peak, the hub's forecast-driven prep keeps pearls in stock (empty 40.6 → 5.6 min, with no
  extra waste). Together with the scheduler, it cuts in-store mean wait 371 → 188 s, the p95
  tail by 752 s, and rider wait by 101 s. Similar in the sealer-jam scenario.
- **Prep forecasting is the essential piece.** The same hub with reactive "cook when it looks
  low" prep is *worse* than FCFS for riders (+88 s), because JIT release delays starts in a
  kitchen that keeps stalling on pearls. JIT alone (`fcfs_jit`) cuts food idle time by ~230 s
  but adds ~30 s of rider wait here. Holding orders back only pays when stock is reliable.
- A ruined pot of pearls (`boba_pearls_burnt`) can't be rescued by scheduling: results are not
  significant, with very wide CIs. A 40-minute lead time is a 40-minute lead time.
- **Smart glasses** ([`docs/sil-boba-glasses.md`](docs/sil-boba-glasses.md)): in a 45-min SIL
  rush, the two glass-wearing bots verified 219 cup steps by camera and started 267 steps
  hands-free. They picked up 5 wrong cups (5% injected rate) and the hub blocked all 5; the bot
  without glasses sent 3 of 3 out wrong. The simulated camera always reads the label in hand,
  so this shows the mechanism, not a real-world catch rate.

**None of this is evidence about a real kitchen.** Task times are placeholders. Calibrate with
time-and-motion data (30–50 observations per task family) and validate FCFS against observed ticket
times (mean and p90 within ~10%) before comparing policies.

## Deliberate simplifications

- **Single hub process.** Kitchen state lives in memory; the append-only event log goes to
  SQLite (edge default) or Postgres (compose). Redis Streams and a separate dispatcher worker
  are omitted until there is a reason to scale out. Restart recovery by replaying the event log
  is not implemented yet.
- **Platform contracts are approximations** of the published GrabFood Partner API and the Delivery
  Hero Partner API, and times are virtual seconds. Verify every field against the official SDKs
  before requesting sandbox access, e.g. via an aggregator or POS partner.
- **Holding bins exist for the bubble tea shop only.** Burger fries are still cooked to order
  (batched); a fries holding bin is a natural next step for that menu.
- **CP-SAT re-planner and GNN dispatcher** are not implemented. Rules come first, and both should
  be benchmarked in `sim/` before they go anywhere near the hub.
- **Wastage tracking** is out of scope by design. Holding bins do count portions that expire
  (pearls past their shelf life), since that's part of the prep trade-off.
- **Glasses are web-first.** The simulator, phone camera mode and the WebXR path are built; no
  head-worn hardware was tested. Native ports implement the same protocol
  ([docs/ar-glasses.md](docs/ar-glasses.md)).

## Before a real pilot

- PDPA: notify staff of what is collected and why. Per-worker speed factors are used only for
  assignment and ETAs, never for ranking. Show workers their own data.
- Validate micro-task rules against SFA food-hygiene requirements and the outlet's HACCP/SOPs.
- Run Wizard-of-Oz and human-in-the-loop sessions, then shadow mode (the hub recommends and staff
  use the existing KDS) before live assignment on one station.

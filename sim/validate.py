"""Model verification: run the shared KitchenState in M/M/c mode and compare with Erlang C.

    python -m sim.validate

Single task type, exponential service, c identical workers, Poisson arrivals, FCFS.
The simulated mean queueing delay should match the analytic Erlang-C value, and
Little's law (L = lambda W) should hold. This checks the dispatcher/sim plumbing; it is
NOT a validation against a real kitchen (that needs time-and-motion data).
"""

from __future__ import annotations

import math

import numpy as np
import simpy

from kitchen_core.menu import MenuItem, TaskGraphBuilder, TaskTemplate
from kitchen_core.models import Channel, Order, OrderItem, TaskState, Worker
from kitchen_core.policy import get_policy
from kitchen_core.state import KitchenState


def erlang_c_wq(lam: float, mu: float, c: int) -> float:
    a = lam / mu
    rho = a / c
    s = sum(a**k / math.factorial(k) for k in range(c))
    pc = (a**c / math.factorial(c)) / (1 - rho)
    p_wait = pc / (s + pc)
    return p_wait / (c * mu - lam)


def run_mmc(lam: float, mu: float, c: int, n_orders: int = 20000, seed: int = 1) -> dict:
    rng = np.random.default_rng(seed)
    menu = {"x": MenuItem("x", "X", (TaskTemplate("x", "serve", "serve", "assembly", 1.0 / mu),))}
    workers = [Worker(f"w{i}", f"W{i}", {"assembly"}, "assembly") for i in range(c)]
    pol = get_policy("fcfs", batching=False)
    st = KitchenState(workers, [], pol, builder=TaskGraphBuilder(menu, pack=False))
    env = simpy.Environment()
    inbox = {w.id: simpy.Store(env) for w in workers}
    waits, systimes = [], []

    def dispatch():
        for a in st.dispatch(env.now):
            inbox[a.worker_id].put(a)

    def source():
        for i in range(n_orders):
            yield env.timeout(rng.exponential(1 / lam))
            o = Order(f"o{i}", Channel.COUNTER, [OrderItem("x")], env.now, env.now + 1e6)
            st.submit(o, env.now)
            dispatch()

    def worker(wid):
        while True:
            a = yield inbox[wid].get()
            t = st.tasks[a.task_ids[0]]
            st.start(t.id, wid, env.now)
            o = st.orders[t.order_id]
            waits.append(env.now - o.placed_at)
            yield env.timeout(rng.exponential(1 / mu))
            st.complete(t.id, wid, env.now)
            systimes.append(env.now - o.placed_at)
            dispatch()

    for w in workers:
        env.process(worker(w.id))
    env.process(source())
    env.run()
    warm = len(waits) // 10
    wq = float(np.mean(waits[warm:]))
    W = float(np.mean(systimes[warm:]))
    return {"sim_wq": wq, "erlang_wq": erlang_c_wq(lam, mu, c), "sim_W": W, "rho": lam / (c * mu)}


def main():
    print(f"{'lam':>6} {'mu':>6} {'c':>2} {'rho':>5} {'sim Wq':>8} {'Erlang C':>9} {'err%':>6}")
    ok = True
    for lam, mu, c in [(0.05, 1 / 60, 4), (0.06, 1 / 60, 4), (0.03, 1 / 45, 2), (0.1, 1 / 40, 5)]:
        runs = [run_mmc(lam, mu, c, seed=s) for s in range(1, 6)]   # average 5 seeds
        r = {k: float(np.mean([x[k] for x in runs])) for k in runs[0]}
        err = 100 * (r["sim_wq"] - r["erlang_wq"]) / r["erlang_wq"]
        ok &= abs(err) < 10
        print(f"{lam:6.3f} {mu:6.4f} {c:2d} {r['rho']:5.2f} {r['sim_wq']:8.1f} {r['erlang_wq']:9.1f} {err:6.1f}")
    print("PASS" if ok else "FAIL: simulated Wq deviates >10% from Erlang C")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

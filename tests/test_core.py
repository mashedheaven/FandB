"""Unit tests for the shared dispatch policy (kitchen_core)."""

import math

import pytest

from kitchen_core.menu import TaskGraphBuilder
from kitchen_core.models import Channel, Equipment, Order, OrderItem, TaskState, Worker
from kitchen_core.policy import get_policy, score
from kitchen_core.scenarios import default_equipment, default_roster, generate_orders, get_scenario
from kitchen_core.state import KitchenState


def mk_state(policy="hub", n=5, **ov):
    return KitchenState(default_roster(n), default_equipment(), get_policy(policy, **ov))


def order(oid, ch, items, now=0.0, due=300.0, eta=None):
    return Order(oid, ch, [OrderItem(m, q) for m, q in items], now, due, rider_eta=eta)


def test_task_graph_has_precedence_and_pack():
    o = order("o1", Channel.COUNTER, [("burger", 1), ("fries", 1), ("drink", 1)])
    tasks = TaskGraphBuilder().build(o)
    types = [t.type for t in tasks]
    assert types[-1] == "pack_order"
    pack = tasks[-1]
    assert len(pack.preds) == 3 and pack.state == TaskState.BLOCKED
    assert {t.type for t in tasks if t.state == TaskState.READY} == {"grill_patty", "fry_fries", "pour_drink"}


def test_starvation_guard_returns_inf():
    st = mk_state()
    o = order("o1", Channel.COUNTER, [("drink", 1)])
    st.submit(o, 0.0)
    t = st.tasks[o.task_ids[0]]
    assert score(t, o, 1000.0, 60.0, st.policy) == math.inf


def test_jit_gate_holds_far_delivery_and_releases_near_due():
    cfg = get_policy("hub", jit_idle_override=False)
    st = KitchenState(default_roster(), default_equipment(), cfg)
    o = order("d1", Channel.GRABFOOD, [("burger", 1)], due=1500.0, eta=1560.0)
    st.submit(o, 0.0)
    t = st.tasks[o.task_ids[0]]
    assert score(t, o, 0.0, 60.0, cfg) is None
    assert score(t, o, o.due_at - o.pred_p80 + 1, 60.0, cfg) is not None


def test_fcfs_never_holds_delivery():
    st = mk_state("fcfs")
    o = order("d1", Channel.GRABFOOD, [("burger", 1)], due=1500.0, eta=1560.0)
    st.submit(o, 0.0)
    assert st.dispatch(0.0), "FCFS starts delivery orders immediately"


def test_critical_path_task_outranks_side_in_same_order():
    st = mk_state()
    o = order("o1", Channel.COUNTER, [("chicken_burger", 1), ("drink", 1)])
    st.submit(o, 0.0)
    from kitchen_core.dispatch import _scored, _eligible
    scored = _scored(st, _eligible(st, 0.0), 0.0, st.policy)
    assert scored[0][1].type == "fry_chicken"


def test_batching_merges_fries_across_orders_up_to_cap():
    st = mk_state()
    for i in range(6):
        st.submit(order(f"o{i}", Channel.COUNTER, [("fries", 1)]), 0.0)
    asg = st.dispatch(0.0)
    fry = [a for a in asg if st.tasks[a.task_ids[0]].type == "fry_fries"]
    assert fry and len(fry[0].task_ids) == 4   # basket capacity
    assert st.equipment["fryer"].in_use == len(fry)


def test_equipment_capacity_respected_and_down_blocks():
    st = mk_state()
    st.set_equipment_down("fryer", True, 0.0)
    st.submit(order("o1", Channel.COUNTER, [("fries", 1)]), 0.0)
    assert not any(st.tasks[a.task_ids[0]].type == "fry_fries" for a in st.dispatch(0.0))


def test_skills_respected_by_hungarian():
    st = mk_state()
    st.submit(order("o1", Channel.COUNTER, [("burger", 2), ("drink", 2)]), 0.0)
    for a in st.dispatch(0.0):
        t = st.tasks[a.task_ids[0]]
        assert t.station in st.workers[a.worker_id].skills


def test_machine_phase_frees_worker_then_timer_completes():
    st = mk_state()
    o = order("o1", Channel.COUNTER, [("fries", 1)])
    st.submit(o, 0.0)
    a = next(a for a in st.dispatch(0.0) if st.tasks[a.task_ids[0]].type == "fry_fries")
    st.start(a.task_ids[0], a.worker_id, 0.0)
    st.complete(a.task_ids[0], a.worker_id, 10.0)
    t = st.tasks[a.task_ids[0]]
    assert t.state == TaskState.RUNNING and st.workers[a.worker_id].current_task_id is None
    st.finalize_due(t.machine_until)
    assert t.state == TaskState.DONE
    bag = next(x for x in st.order_tasks(o) if x.type == "bag_fries")
    assert bag.state == TaskState.READY


def test_micro_task_inserted_only_at_safe_pause():
    st = mk_state("hub", n=2)  # w1 grill, w2 fry
    big = order("big", Channel.COUNTER, [("drink", 12)], due=2000)
    st.submit(big, 0.0)
    # finish all drinks quickly so the (pausable) pack task becomes ready
    for _ in range(20):
        for a in st.dispatch(0.0):
            t = st.tasks[a.task_ids[0]]
            if t.type == "pack_order":
                break
            st.start(t.id, a.worker_id, 0.0)
            st.complete(t.id, a.worker_id, 0.0)
    pack = next(t for t in st.order_tasks(big) if t.type == "pack_order")
    if pack.state == TaskState.READY:
        st.dispatch(0.0)
    assert pack.state == TaskState.ASSIGNED and pack.pausable
    packer = st.workers[pack.assigned_to]
    st.start(pack.id, packer.id, 0.0)
    other = next(w for w in st.workers.values() if w.id != packer.id)
    other.active = False   # nobody else free -> waiting would be long
    small = order("s", Channel.COUNTER, [("drink", 1)], now=5.0, due=200)
    st.submit(small, 5.0)
    packer.zone = "rte"
    asg = st.dispatch(5.0)
    assert any(a.micro and a.worker_id == packer.id for a in asg)
    assert packer.paused_task_ids == [pack.id]


def test_order_stream_is_deterministic_and_policy_independent():
    sc = get_scenario("normal_lunch")
    a, b = generate_orders(sc, 7), generate_orders(sc, 7)
    assert [(s.t, s.items) for s in a] == [(s.t, s.items) for s in b]
    assert generate_orders(sc, 8)[0].t != a[0].t


def test_decline_blocks_reassignment_to_same_worker():
    st = mk_state()
    st.submit(order("o1", Channel.COUNTER, [("drink", 1)]), 0.0)
    a = st.dispatch(0.0)[0]
    assert st.decline(a.task_ids[0], a.worker_id, 1.0)
    for b in st.dispatch(1.0):
        if b.task_ids[0] == a.task_ids[0]:
            assert b.worker_id != a.worker_id

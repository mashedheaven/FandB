"""Bubble tea domain: per-cup recipes, holding bins, prep orders."""

import pytest

from kitchen_core.boba import BOBA_MENU, boba_equipment, boba_holding, boba_roster
from kitchen_core.holding import HoldingBin
from kitchen_core.menu import TaskGraphBuilder
from kitchen_core.models import Channel, Order, OrderItem, OrderStatus, TaskState
from kitchen_core.policy import get_policy
from kitchen_core.scenarios import generate_orders, get_scenario
from kitchen_core.state import KitchenState
from sim.model import run_once


def boba_state(policy="hub", **ov):
    return KitchenState(boba_roster(3), boba_equipment(), get_policy(policy, **ov),
                        builder=TaskGraphBuilder(BOBA_MENU), holding=boba_holding(0.0))


def cup_order(oid="o1", mods=None, menu_id="classic_milk_tea", code="001"):
    return Order(oid, Channel.COUNTER, [OrderItem(menu_id, 1, mods or {})], 0.0, 300.0, short_code=code)


def types(tasks):
    return [t.type for t in tasks]


def test_milk_tea_graph_toppings_parallel_then_shake_pour_seal():
    o = cup_order(mods={"size": "L", "sugar": 25, "ice": "less", "toppings": ["pearls"]})
    tasks = TaskGraphBuilder(BOBA_MENU).build(o)
    assert types(tasks) == ["add_toppings", "build_drink", "shake", "pour_cup", "seal_cup", "pack_order"]
    by = {t.type: t for t in tasks}
    assert set(by["pour_cup"].preds) == {by["shake"].id, by["add_toppings"].id}
    assert by["add_toppings"].consumes == {"pearls": 1.4}          # large cup uses more
    assert "25% sugar" in by["build_drink"].label and "Less ice" in by["build_drink"].label
    assert o.units[0]["code"] == "001-1"
    assert {"k": "sugar", "v": "25%"} in o.units[0]["chips"]


def test_hot_drink_skips_shaker_and_cheese_foam_gets_dome_lid():
    hot = TaskGraphBuilder(BOBA_MENU).build(cup_order(mods={"ice": "hot", "toppings": []}))
    assert "shake" not in types(hot)
    foam = TaskGraphBuilder(BOBA_MENU).build(cup_order(mods={"toppings": ["cheese_foam"]}))
    assert "dome_lid" in types(foam) and "seal_cup" not in types(foam)


def test_holding_bin_fifo_expiry_and_empty_time():
    b = HoldingBin("pearls", "Pearls", "toppings", max_hold_sec=100, batch_size=10, prep=())
    b.add_batch(0, 3)
    b.add_batch(50, 10)
    assert b.take(4, 60) and b.qty == pytest.approx(9)
    assert b.batches[0][1] == 50                 # oldest batch used up first
    assert not b.take(100, 60)                   # all-or-nothing
    assert b.expire(151) == pytest.approx(9)     # batch made at 50 expires after 100 s
    assert b.qty == 0 and b.wasted == pytest.approx(9)
    b.add_batch(171, 10)
    assert b.empty_seconds(171) == pytest.approx(20)


def test_reorder_rules_reactive_static_vs_forecast_dynamic():
    b = boba_holding(0.0)["pearls"]
    b.batches = [[50.0, 0.0]]
    # quiet prior: static reorder point (30) not reached -> no prep; forecast covers ~42 min lead
    assert not b.needs_prep(0.0, "reactive", 0, 300)
    b.expected_rate = 100 / 3600            # busy: 100 portions/h
    assert b.needs_prep(0.0, "forecast", 0, 300)
    assert not b.needs_prep(0.0, "forecast", 2, 300)   # both pots already busy


def test_empty_bin_blocks_toppings_and_triggers_prep_that_refills_it():
    st = boba_state()
    st.holding["pearls"].batches.clear()
    o = cup_order(mods={"toppings": ["pearls"]})
    st.submit(o, 0.0)
    assigned = {st.tasks[a.task_ids[0]].type for a in st.dispatch(0.0)}
    assert "add_toppings" not in assigned and "build_drink" in assigned
    created = st.check_holding(0.0)
    prep = next(p for p in created if p.prep_bin == "pearls")
    assert prep.channel == Channel.PREP and st.open_prep("pearls")
    # run the prep chain to completion by hand
    now = 0.0
    for _ in range(10):
        for t in st.order_tasks(prep):
            if t.state == TaskState.READY:
                t.state = TaskState.ASSIGNED
                t.assigned_to = "w2"
            if t.state == TaskState.ASSIGNED:
                st.start(t.id, "w2", now)
                st.complete(t.id, "w2", now + t.hands_sec)
                now += t.hands_sec
        now += 3000
        st.finalize_due(now)
    assert prep.status == OrderStatus.PICKED_UP
    assert st.holding["pearls"].qty == pytest.approx(80)
    assert st.stock_ok(next(t for t in st.order_tasks(o) if t.type == "add_toppings"))


def test_declined_task_returns_reserved_portions():
    st = boba_state()
    before = st.holding["pearls"].qty
    st.submit(cup_order(mods={"toppings": ["pearls"]}), 0.0)
    a = next(a for a in st.dispatch(0.0) if st.tasks[a.task_ids[0]].type == "add_toppings")
    assert st.holding["pearls"].qty == pytest.approx(before - 1)
    st.decline(a.task_ids[0], a.worker_id, 1.0)
    assert st.holding["pearls"].qty == pytest.approx(before)


def test_boba_order_stream_has_custom_cups():
    specs = generate_orders(get_scenario("boba_afternoon"), 3)
    cups = [it for s in specs for it in s.items]
    assert all(len(c) == 3 and c[0] in BOBA_MENU for c in cups)
    assert {c[2]["size"] for c in cups} == {"M", "L"}
    assert any("pearls" in c[2]["toppings"] for c in cups)


def test_boba_sim_completes_and_reports_stock():
    m = run_once(get_scenario("boba_quiet"), "hub", 2)
    assert m["unfinished"] == 0 and m["cups"] > m["orders"]
    assert "pearls_empty_min" in m and m["portions_wasted"] >= 0

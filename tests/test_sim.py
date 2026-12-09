"""SimPy lab smoke tests: runs complete, Little's law holds, CRN determinism."""

from kitchen_core.scenarios import get_scenario
from sim.model import KitchenSim, run_once


def test_quiet_run_completes_all_orders_and_littles_law():
    m = run_once(get_scenario("quiet"), "hub", 3)
    assert m["unfinished"] == 0 and m["orders"] > 10
    assert abs(m["little_L"] - m["little_lambdaW"]) / m["little_L"] < 0.01


def test_same_seed_same_result():
    a = run_once(get_scenario("quiet"), "fcfs", 5)
    b = run_once(get_scenario("quiet"), "fcfs", 5)
    assert a == b


def test_policies_see_identical_order_streams():
    s1 = KitchenSim(get_scenario("quiet"), "fcfs", 9).specs
    s2 = KitchenSim(get_scenario("quiet"), "hub", 9).specs
    assert [(x.t, x.items) for x in s1] == [(x.t, x.items) for x in s2]

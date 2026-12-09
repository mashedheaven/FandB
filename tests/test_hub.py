"""Hub integration tests (in-process, virtual clock)."""

import os

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("CLOCK_MODE", "virtual")

import pytest
from fastapi.testclient import TestClient

from hub.app import app


@pytest.fixture()
def client():
    with TestClient(app) as c:
        c.post("/admin/reset", json={"scenario": "normal_lunch", "policy": "hub", "bots": False})
        yield c


def _clock(c):
    from hub import app as m
    return m.hub.clock


def test_pos_order_creates_tasks_and_assigns(client):
    r = client.post("/api/pos/orders", json={"channel": "counter", "items": [{"menu_id": "burger_meal", "qty": 1}]})
    assert r.status_code == 200, r.text
    st = client.get("/api/state").json()
    assert len(st["orders"]) == 1
    assigned = [w for w in st["workers"] if w["current"]]
    assert assigned, "dispatcher should assign ready tasks to idle workers"


def test_grab_webhook_is_idempotent(client):
    payload = {"orderID": "GF-1", "items": [{"id": "fries", "quantity": 1}], "sil": {"driverETAOffset": 600}}
    a = client.post("/integrations/grabfood/orders", json=payload).json()
    b = client.post("/integrations/grabfood/orders", json=payload).json()
    assert a["partnerOrderID"] == b["partnerOrderID"]
    assert len(client.get("/api/records").json()) == 1


def test_jit_holds_delivery_until_start_by(client):
    # rider 20 min away: nothing should start yet (no idle-station override that far ahead)
    client.post("/integrations/grabfood/orders", json={"orderID": "GF-2", "items": [{"id": "burger", "quantity": 1}],
                                                       "sil": {"driverETAOffset": 1200}})
    st = client.get("/api/state").json()
    assert st["orders"][0]["jit_hold"] is True
    assert not any(w["current"] for w in st["workers"])


def test_full_task_flow_to_ready(client):
    clock = _clock(client)
    client.post("/api/pos/orders", json={"channel": "kiosk", "items": [{"menu_id": "drink", "qty": 1}]})
    for _ in range(10):
        st = client.get("/api/state").json()
        if not st["orders"]:
            break
        for w in st["workers"]:
            cur = w["current"]
            if cur and cur["state"] == "assigned":
                assert client.post(f"/api/tasks/{cur['id']}/start", json={"worker_id": w["id"]}).status_code == 200
                clock.step(cur["hands_sec"])
                r = client.post(f"/api/tasks/{cur['id']}/done", json={"worker_id": w["id"], "key": f"k-{cur['id']}"})
                assert r.status_code == 200
                # replayed offline event is a no-op
                assert client.post(f"/api/tasks/{cur['id']}/done", json={"worker_id": w["id"], "key": f"k-{cur['id']}"}).json()["duplicate"]
    recs = client.get("/api/records").json()
    assert recs[0]["ready"] is not None


def test_decline_reassigns_to_someone_else(client):
    client.post("/api/pos/orders", json={"channel": "counter", "items": [{"menu_id": "drink", "qty": 1}]})
    st = client.get("/api/state").json()
    w = next(w for w in st["workers"] if w["current"] and w["current"]["type"] == "pour_drink")
    tid = w["current"]["id"]
    assert client.post(f"/api/tasks/{tid}/decline", json={"worker_id": w["id"]}).status_code == 200
    st = client.get("/api/state").json()
    holder = [x for x in st["workers"] if x["current"] and x["current"]["id"] == tid]
    assert holder and holder[0]["id"] != w["id"]


def test_stockout_auto_86_rejects(client):
    client.post("/api/inventory/beef_patty", json={"set": 0})
    assert "burger" in client.get("/api/inventory").json()["unavailable"]
    r = client.post("/api/pos/orders", json={"channel": "counter", "items": [{"menu_id": "burger", "qty": 1}]})
    assert r.status_code == 409


def test_websocket_pushes_view(client):
    client.post("/api/pos/orders", json={"channel": "counter", "items": [{"menu_id": "fries", "qty": 1}]})
    with client.websocket_connect("/ws/worker/w2") as ws:
        v = ws.receive_json()
        assert v["type"] == "view"
        assert v["current"] and v["current"]["type"] == "fry_fries"
        ws.send_json({"op": "start", "task_id": v["current"]["id"], "key": "x1"})
        msgs = [ws.receive_json() for _ in range(2)]
        assert any(m.get("type") == "ack" and m.get("ok") for m in msgs)

"""Glass Protocol v1 over the hub's WebSocket (in-process, virtual clock)."""

import os

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("CLOCK_MODE", "virtual")

import pytest
from fastapi.testclient import TestClient

from hub.app import app
from kitchen_core.glass_protocol import cup_payload, parse_payload, station_payload, verify_cup

MILK_TEA = {"menu_id": "classic_milk_tea", "qty": 1,
            "mods": {"size": "L", "sugar": 25, "ice": "less", "toppings": ["pearls"]}}


@pytest.fixture()
def client():
    with TestClient(app) as c:
        c.post("/admin/reset", json={"scenario": "boba_quiet", "policy": "hub", "bots": False})
        yield c


def recv_until(ws, pred, limit=30):
    for _ in range(limit):
        m = ws.receive_json()
        if pred(m):
            return m
    raise AssertionError("expected message not received")


def order(c, items=None):
    r = c.post("/api/pos/orders", json={"channel": "counter", "items": items or [MILK_TEA]})
    assert r.status_code == 200, r.text
    return r.json()


def worker_with(c, task_type):
    st = c.get("/api/state").json()
    return next(w for w in st["workers"] if w["current"] and w["current"]["type"] == task_type)


def test_payload_helpers():
    assert parse_payload(station_payload("sealer")).kind == "station"
    m = parse_payload(cup_payload("023-2"))
    assert (m.kind, m.value) == ("cup", "023-2")
    assert parse_payload("hello").kind == "unknown"
    assert verify_cup("023-2", "023-2", 10, 15) == "match"
    assert verify_cup("023-2", "031-1", 10, 15) == "mismatch"
    assert verify_cup("023-2", "031-1", 0, 100) == "unseen"
    assert verify_cup(None, "031-1", 10, 15) == "n/a"


def test_hud_has_focus_card_with_cup_chips_and_world(client):
    o = order(client)
    w = worker_with(client, "build_drink")
    with client.websocket_connect(f"/ws/glass/{w['id']}") as ws:
        ws.send_json({"type": "hello", "device": {"profile": "monocular"}, "sim": True})
        hud = recv_until(ws, lambda m: m.get("type") == "hud" and m.get("world"))
        assert hud["v"] == 1 and hud["shop"] == "boba"
        f = hud["focus"]
        assert f["cup"]["code"] == f"{o['code']}-1" and f["verify"] == "cup"
        assert {"k": "sugar", "v": "25%"} in f["cup"]["chips"]
        assert "Cup" in f["speak"]
        assert any(c["code"] == f"{o['code']}-1" for c in hud["world"]["cups"])
        assert any(b["item"] == "black_tea" for b in hud["bins"])


def test_new_order_is_broadcast_to_glasses(client):
    with client.websocket_connect("/ws/glass/w3") as ws:
        recv_until(ws, lambda m: m.get("type") == "hud")
        o = order(client)
        ev = recv_until(ws, lambda m: m.get("type") == "event")
        assert ev["event"] == "new_order" and ev["code"] == o["code"] and ev["cups"] == 1
        assert "New counter order" in ev["speak"]


def test_seeing_the_right_cup_starts_the_step(client):
    o = order(client)
    w = worker_with(client, "build_drink")
    with client.websocket_connect(f"/ws/glass/{w['id']}") as ws:
        recv_until(ws, lambda m: m.get("type") == "hud")
        ws.send_json({"type": "vision", "payload": cup_payload(f"{o['code']}-1")})
        ack = recv_until(ws, lambda m: m.get("type") == "vision_ack")
        assert ack["result"] == "match" and ack["alert"]["level"] == "ok"
    st = client.get("/api/state").json()
    cur = next(x for x in st["workers"] if x["id"] == w["id"])["current"]
    assert cur["state"] == "in_progress"
    assert client.get("/api/metrics").json()["glass"]["auto_start"] == 1


def test_wrong_cup_blocks_done_until_confirm(client):
    o1 = order(client)
    o2 = order(client)
    w = worker_with(client, "build_drink")
    with client.websocket_connect(f"/ws/glass/{w['id']}") as ws:
        hud = recv_until(ws, lambda m: m.get("type") == "hud")
        mine = hud["focus"]["cup"]["code"]
        other = f"{o2['code']}-1" if mine == f"{o1['code']}-1" else f"{o1['code']}-1"
        ws.send_json({"type": "vision", "kind": "cup", "value": other})
        recv_until(ws, lambda m: m.get("type") == "vision_ack")
        ws.send_json({"type": "input", "op": "done", "key": "k1"})
        ack = recv_until(ws, lambda m: m.get("type") == "ack")
        assert ack["ok"] is False and ack["error"] == "wrong_cup"
        assert ack["alert"]["expected"] == mine and ack["alert"]["seen"] == other
        ws.send_json({"type": "input", "op": "confirm", "key": "k2"})
        ack = recv_until(ws, lambda m: m.get("type") == "ack")
        assert ack["ok"] is True
    g = client.get("/api/metrics").json()["glass"]
    assert g["wrong_cup_caught"] == 1 and g["overrides"] == 1


def test_station_marker_returns_context(client):
    order(client)
    with client.websocket_connect("/ws/glass/w2") as ws:
        recv_until(ws, lambda m: m.get("type") == "hud")
        ws.send_json({"type": "vision", "payload": station_payload("toppings")})
        ack = recv_until(ws, lambda m: m.get("type") == "vision_ack")
        ctx = ack["station"]
        assert ctx["name"] == "Toppings" and any(b["item"] == "pearls" for b in ctx["bins"])
        ws.send_json({"type": "vision", "payload": station_payload("sealer")})
        ctx = recv_until(ws, lambda m: m.get("type") == "vision_ack")["station"]
        assert ctx["equipment"][0]["type"] == "sealer"


def test_labels_and_world_endpoints(client):
    o = order(client, [MILK_TEA, {"menu_id": "mango_smoothie", "qty": 1}])
    labels = client.get("/api/glass/labels").json()
    assert {s["payload"] for s in labels["stations"]} >= {"KH:S:tea_bar", "KH:S:sealer"}
    codes = {c["code"] for c in labels["cups"]}
    assert codes == {f"{o['code']}-1", f"{o['code']}-2"}
    world = client.get("/api/glass/world").json()
    assert {e["type"] for e in world["equipment"]} >= {"shaker", "sealer", "pearl_pot"}


def test_emptied_pearl_bin_triggers_prep(client):
    client.post("/api/holding/pearls", json={"empty": True})
    prep = client.get("/api/holding").json()["prep"]
    assert any(p["item"] == "pearls" for p in prep)
    st = client.get("/api/state").json()
    assert any(o["channel"] == "prep" for o in st["orders"])


def test_platform_modifiers_become_custom_cups(client):
    payload = {"orderID": "GF-9", "sil": {"driverETAOffset": 900}, "items": [
        {"id": "jasmine_milk_tea", "quantity": 1, "modifiers": [
            {"groupID": "size", "id": "size_L"}, {"groupID": "sugar", "id": "sugar_0"},
            {"groupID": "ice", "id": "ice_none"}, {"groupID": "toppings", "id": "top_pudding"}]}]}
    assert client.post("/integrations/grabfood/orders", json=payload).json()["accepted"]
    cups = client.get("/api/glass/labels").json()["cups"]
    assert "0% sugar" in cups[0]["summary"] and "Pudding" in cups[0]["summary"]

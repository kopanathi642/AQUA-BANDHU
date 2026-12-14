"""End-to-end API tests. Each test session runs against a throwaway copy of aquabandhu.db.

Run with:  pip install -r requirements-dev.txt  &&  pytest -q
"""
import os
import shutil
import sqlite3
import tempfile
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_tmp = tempfile.mkdtemp()
os.environ["AQUA_DB_PATH"] = os.path.join(_tmp, "test.db")
os.environ["AQUA_GPS_INTERVAL"] = "3600"       # tests drive the GPS simulator by hand
os.environ["AQUA_WRITE_RATE_LIMIT"] = "0"     # rate limit tested separately
os.environ["AQUA_AUTO_PROCUREMENT"] = "0"     # auto-restocking is switched on only in its own tests
shutil.copy(os.path.join(ROOT, "aquabandhu.db"), os.environ["AQUA_DB_PATH"])

from fastapi.testclient import TestClient  # noqa: E402

from app import ai_engine, main, orchestrator  # noqa: E402

ai_engine.STEP_DELAY_S = 0.01


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def db():
    conn = sqlite3.connect(os.environ["AQUA_DB_PATH"])
    conn.row_factory = sqlite3.Row
    return conn


def inv(name):
    with db() as conn:
        return dict(conn.execute("SELECT * FROM inventory WHERE name = ?", (name,)).fetchone())


def listing(lid):
    with db() as conn:
        return dict(conn.execute("SELECT * FROM listings WHERE id = ?", (lid,)).fetchone())


def wait_status(client, order_id, status, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        o = client.get(f"/api/v1/orders/{order_id}").json()["order"]
        if o["status"] == status:
            return o
        time.sleep(0.05)
    raise AssertionError(f"order {order_id} never reached {status} (last: {o['status']})")


def order(client, listing_id="lst_01", qty=200, **extra):
    return client.post("/api/v1/orders", json={"listing_id": listing_id, "quantity_kg": qty,
                                               "buyer_name": "Test Buyer", "buyer_id": "usr_test", **extra})


# ------------------------------------------------------------------ pages and health
def test_pages_and_health(client):
    for path in ["/", "/buyer", "/ops", "/split"]:
        r = client.get(path)
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
        assert r.headers["x-content-type-options"] == "nosniff"
    h = client.get("/api/v1/health").json()
    assert h["status"] == "ok" and h["database"] == "ok"


def test_listings_match_inventory_on_startup(client):
    for l in client.get("/api/v1/marketplace").json()["listings"]:
        assert l["available_kg"] == inv(l["product_name"])["available_kg"]


def test_users_endpoint_hides_contact_details(client):
    for u in client.get("/api/v1/users").json()["users"]:
        assert "email" not in u and "phone" not in u


# ------------------------------------------------------------------ orders
def test_order_full_lifecycle_moves_stock_correctly(client):
    before = inv("Vannamei Prawns")
    r = order(client, qty=200)
    assert r.status_code == 200, r.text
    o = r.json()["order"]
    assert o["status"] == "CONFIRMED" and o["total_amount"] == 84000

    reserved = inv("Vannamei Prawns")
    assert reserved["available_kg"] == before["available_kg"] - 200
    assert reserved["reserved_kg"] == before["reserved_kg"] + 200
    assert listing("lst_01")["available_kg"] == reserved["available_kg"]

    done = wait_status(client, o["id"], "IN_TRANSIT")
    assert done["payment_verified"] == 1 and done["quality_passed"] == 1 and done["truck_id"]
    assert done["shipment"]["status"] == "In Transit"
    shipped = inv("Vannamei Prawns")
    assert shipped["reserved_kg"] == before["reserved_kg"]          # reservation released on dispatch
    assert shipped["total_kg"] == before["total_kg"] - 200          # stock physically left
    assert shipped["available_kg"] == before["available_kg"] - 200

    # drive the truck until it arrives
    for _ in range(200):
        _, delivered = main._telemetry_tick()
        if any(d["order_id"] == o["id"] for d in delivered):
            break
    final = client.get(f"/api/v1/orders/{o['id']}").json()["order"]
    assert final["status"] == "DELIVERED" and final["shipment"]["status"] == "Delivered"


@pytest.mark.parametrize("payload,code,text", [
    ({"listing_id": "lst_05", "quantity_kg": 5}, 400, "Minimum order"),
    ({"listing_id": "lst_01", "quantity_kg": 999999}, 422, "Quantity"),
    ({"listing_id": "lst_01", "quantity_kg": -1}, 422, "Quantity"),
    ({"listing_id": "nope", "quantity_kg": 100}, 404, "not found"),
    ({"listing_id": "lst_01", "quantity_kg": 100, "buyer_name": " "}, 422, "Buyer name"),
    ({"listing_id": "lst_01", "quantity_kg": 100, "priority": "Whatever"}, 422, "priority"),
])
def test_order_validation(client, payload, code, text):
    body = {"buyer_name": "Test Buyer", **payload}
    r = client.post("/api/v1/orders", json=body)
    assert r.status_code == code, r.text
    assert isinstance(r.json()["detail"], str) and text.lower() in r.json()["detail"].lower()


def test_cannot_oversell(client):
    avail = inv("Seabass")["available_kg"]
    r = order(client, "lst_04", avail + 1)
    assert r.status_code == 400 and "Insufficient stock" in r.json()["detail"]
    assert inv("Seabass")["available_kg"] == avail


def test_concurrent_orders_never_oversell(client):
    avail = inv("Tilapia")["available_kg"]            # 950 kg, min order 100
    n = int(avail // 100) + 5                           # more orders than there is stock for
    results = []

    def buy():
        results.append(order(client, "lst_03", 100).status_code)

    threads = [threading.Thread(target=buy) for _ in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    ok = results.count(200)
    assert ok == int(avail // 100)
    assert results.count(400) == n - ok
    assert inv("Tilapia")["available_kg"] >= 0
    assert listing("lst_03")["available_kg"] == inv("Tilapia")["available_kg"]


def test_idempotency_key_prevents_double_orders(client):
    h = {"Idempotency-Key": "test-key-123"}
    a = client.post("/api/v1/orders", headers=h, json={"listing_id": "lst_02", "quantity_kg": 50, "buyer_name": "Twice"})
    b = client.post("/api/v1/orders", headers=h, json={"listing_id": "lst_02", "quantity_kg": 50, "buyer_name": "Twice"})
    assert a.status_code == b.status_code == 200
    assert a.json()["order"]["id"] == b.json()["order"]["id"]


def test_order_list_newest_first_and_filters(client):
    orders = client.get("/api/v1/orders").json()["orders"]
    nums = [int(o["order_number"][2:]) for o in orders]
    assert nums[0] == max(nums)
    mine = client.get("/api/v1/orders?buyer_id=usr_test").json()["orders"]
    assert mine and all(o["buyer_id"] == "usr_test" for o in mine)


# ------------------------------------------------------------------ warehouse
def test_harvest_adds_stock_and_keeps_grade(client):
    before = inv("Crab")
    r = client.post("/api/v1/inventory/harvest", json={
        "product_name": "Crab", "quantity_kg": 30, "farm_source": "Farm - Kakinada",
        "storage_location_id": "loc_farm_kakinada", "grade_size": "30-40 pcs/kg"})
    assert r.status_code == 200, r.text
    after = inv("Crab")
    assert after["available_kg"] == before["available_kg"] + 30
    assert after["avg_grade_size"] == before["avg_grade_size"]      # form default must not overwrite it
    assert listing("lst_06")["available_kg"] == after["available_kg"]


def test_harvest_rejects_unknown_location_and_over_capacity(client):
    r = client.post("/api/v1/inventory/harvest", json={"product_name": "Crab", "quantity_kg": 10,
                                                       "storage_location_id": "loc_mars"})
    assert r.status_code == 404
    r = client.post("/api/v1/inventory/harvest", json={"product_name": "Crab", "quantity_kg": 99999,
                                                       "storage_location_id": "loc_cold_hyd"})
    assert r.status_code == 400 and "room" in r.json()["detail"]


def test_stock_out_cannot_touch_reserved_stock(client):
    i = inv("Pomfret")
    r = client.post("/api/v1/inventory/stock-out", json={"product_name": "Pomfret",
                                                         "quantity_kg": i["available_kg"] + 1, "destination": "Local"})
    assert r.status_code == 400 and "reserved" in r.json()["detail"]
    r = client.post("/api/v1/inventory/stock-out", json={"product_name": "Pomfret", "quantity_kg": 10,
                                                         "destination": "Local Market"})
    assert r.status_code == 200
    after = inv("Pomfret")
    assert after["available_kg"] == i["available_kg"] - 10 and after["reserved_kg"] == i["reserved_kg"]
    assert listing("lst_05")["available_kg"] == after["available_kg"]


def test_stock_out_unknown_product(client):
    r = client.post("/api/v1/inventory/stock-out", json={"product_name": "Unicorn Fish", "quantity_kg": 1,
                                                         "destination": "Local"})
    assert r.status_code == 404


# ------------------------------------------------------------------ realtime
def test_websocket_receives_order_events(client):
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "connected"
        oid = order(client, "lst_01", 100).json()["order"]["id"]
        seen = set()
        for _ in range(300):
            msg = ws.receive_json()
            seen.add(msg["type"])
            if msg["type"] == "refresh_all" and msg["data"].get("order_id") == oid:
                break
        assert {"order_created", "ai_log", "order_updated", "refresh_all"} <= seen


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(main, "WRITE_RATE_LIMIT", 3)
    main._hits.clear()
    codes = [client.post("/api/v1/inventory/stock-out", json={"product_name": "x", "quantity_kg": 0}).status_code
             for _ in range(5)]
    assert codes[-1] == 429
    main._hits.clear()


# ------------------------------------------------------------------ inventory optimization engine
def test_optimizer_plan_has_every_product_with_sound_numbers(client):
    plan = client.get("/api/v1/optimizer/plan").json()
    names = {i["name"] for i in client.get("/api/v1/inventory").json()["items"]}
    assert {p["product_name"] for p in plan["products"]} == names
    for p in plan["products"]:
        assert p["status"] in ("Restock now", "Watch", "Overstock", "Healthy")
        assert p["forecast_daily_kg"] > 0 and p["eoq_kg"] > 0
        assert p["reorder_point_kg"] >= p["forecast_daily_kg"] * plan["settings"]["lead_time_days"] - 0.2
        if p["status"] == "Restock now":
            assert p["available_kg"] <= p["reorder_point_kg"] and p["suggested_order_kg"] > 0
    assert all(0 <= l["utilization_pct"] for l in plan["locations"])


def test_best_location_prefers_own_room_then_roomiest():
    from app.optimizer import best_location
    rooms = [{"id": "a", "name": "A", "capacity_kg": 100, "current_stock_kg": 95, "temperature_c": -2},
             {"id": "b", "name": "B", "capacity_kg": 100, "current_stock_kg": 10, "temperature_c": -2}]
    assert best_location(rooms, "a", 5) == ("a", 5)
    assert best_location(rooms, "a", 50) == ("b", 50)
    assert best_location(rooms, "a", 500) == ("b", 90)


# ------------------------------------------------------------------ supplier negotiation
def test_negotiation_rounds_converge_and_award_cheapest(client, monkeypatch):
    monkeypatch.setattr(orchestrator, "SUPPLY_ARRIVAL_S", 3600)   # receive is tested separately
    r = client.post("/api/v1/procurement/negotiate", json={"product_name": "Seabass", "quantity_kg": 300})
    assert r.status_code == 200, r.text
    req = r.json()["request"]
    assert req["status"] in ("Awarded", "Partially awarded", "No deal")
    assert req["rounds"] and req["target_price"] <= req["ceiling_price"]
    by_supplier = {}
    for x in req["rounds"]:
        by_supplier.setdefault(x["supplier_id"], []).append(x)
    for rounds in by_supplier.values():
        offers = [x["buyer_offer"] for x in rounds]
        asks = [x["supplier_ask"] for x in rounds]
        assert offers == sorted(offers) and asks == sorted(asks, reverse=True)
        assert max(offers) <= req["ceiling_price"] + 0.01
    prices = [a["price"] for a in req["awarded"]]
    assert prices == sorted(prices)
    assert sum(a["kg"] for a in req["awarded"]) <= 300
    # A second purchase of the same product is refused while the first is open.
    if req["status"] != "No deal":
        again = client.post("/api/v1/procurement/negotiate", json={"product_name": "Seabass", "quantity_kg": 100})
        assert again.status_code == 400
    listed = client.get("/api/v1/procurement").json()["requests"]
    assert listed[0]["id"] == req["id"]


def test_won_supply_is_received_into_stock(client, monkeypatch):
    monkeypatch.setattr(orchestrator, "SUPPLY_ARRIVAL_S", 0.05)
    before = inv("Tilapia")
    req = client.post("/api/v1/procurement/negotiate", json={"product_name": "Tilapia", "quantity_kg": 200}).json()["request"]
    if req["status"] == "No deal":
        pytest.skip("suppliers refused this time")
    end = time.time() + 5
    while time.time() < end:
        cur = client.get(f"/api/v1/procurement/{req['id']}").json()["request"]
        if cur["status"] == "Received":
            break
        time.sleep(0.05)
    assert cur["status"] == "Received"
    after = inv("Tilapia")
    assert after["available_kg"] == pytest.approx(before["available_kg"] + req["awarded_kg"])
    assert listing_for("Tilapia")["available_kg"] == after["available_kg"]


def listing_for(product):
    with db() as conn:
        return dict(conn.execute("SELECT * FROM listings WHERE product_name = ?", (product,)).fetchone())


def test_order_below_reorder_point_triggers_auto_procurement(client, monkeypatch):
    monkeypatch.setattr(orchestrator, "AUTO_PROCUREMENT", True)
    monkeypatch.setattr(orchestrator, "SUPPLY_ARRIVAL_S", 0.05)
    lst = listing_for("Pomfret")
    qty = max(lst["min_order_kg"], lst["available_kg"] - 5)
    o = order(client, lst["id"], qty).json()["order"]
    wait_status(client, o["id"], "IN_TRANSIT")
    end = time.time() + 5
    req = None
    while time.time() < end:
        reqs = [r for r in client.get("/api/v1/procurement").json()["requests"] if r["species"] == "Pomfret"]
        if reqs and reqs[0]["trigger_source"].startswith("auto") and reqs[0]["status"] in ("Received", "No deal"):
            req = reqs[0]
            break
        time.sleep(0.05)
    assert req is not None, "the optimizer did not start a purchase"
    logs = client.get("/api/v1/ai/agents").json()["logs"]
    assert any(l["agent_name"] == "Inventory Optimizer" for l in logs)
    assert any(l["agent_name"].startswith("Supplier Agent") for l in logs)


def test_orchestrator_graph(client):
    g = client.get("/api/v1/ai/orchestrator").json()
    names = {x["agent"] for x in g["graph"]}
    assert {"Inventory Optimizer", "Procurement Agent", "Supplier Agents", "Logistics Dispatch Agent"} <= names
    assert any(a["id"] == "agt_optimizer" for a in g["agents"])


# ------------------------------------------------------------------ digital twin
def test_twin_state_mirrors_live_data(client):
    st = client.get("/api/v1/twin/state").json()
    assert set(st["order_stages"]) == {"CONFIRMED", "PAID", "QUALITY_CHECK", "IN_TRANSIT", "DELIVERED"}
    assert st["fleet_size"] == len(ai_engine.TRUCK_POOL) and st["locations"]


def test_twin_simulation_is_deterministic_and_shows_shortages(client):
    body = {"days": 30, "demand_multiplier": 5, "lead_time_days": 7, "supplier_price_change_pct": 20,
            "trucks": 1, "auto_restock": False}
    a = client.post("/api/v1/twin/simulate", json=body).json()
    b = client.post("/api/v1/twin/simulate", json=body).json()
    assert a["scenario"] == b["scenario"]
    assert a["scenario"]["lost_sales_kg"] > 0 and a["scenario"]["fill_rate_pct"] < 100
    assert len(a["daily"]) == 30 and a["insights"]
    normal = client.post("/api/v1/twin/simulate", json={"days": 30}).json()
    assert normal["scenario"]["fill_rate_pct"] >= a["scenario"]["fill_rate_pct"]
    bad = client.post("/api/v1/twin/simulate", json={"days": 1})
    assert bad.status_code == 422 and "Days" in bad.json()["detail"]

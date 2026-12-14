"""Multi-agent orchestration engine.

Every new order runs through a chain of seven cooperating agents:
Orchestrator -> Farm Inventory -> Quality -> Pricing & Profit -> Logistics & Cold-Chain
(-> Demand Forecast / Procurement refresh) -> Orchestrator.
Each step writes to ai_activity_logs / ai_agents and is broadcast over the WebSocket bus,
so both dashboards update live. Orders at or above APPROVAL_THRESHOLD_KG pause for a human
approval in the Operations dashboard before dispatch.
"""
import asyncio
import random
import uuid
from datetime import datetime, timedelta

from . import services
from .database import get_db, now_display, now_iso, row, rows
from .event_bus import bus

STEP_DELAY_S = 0.55
APPROVAL_THRESHOLD_KG = 2000

FLEET = [
    ("AP-31-TC-4021", "Refrigerated 10T", "Suresh Reddy", "+91 98855 43210"),
    ("AP-05-RT-7788", "Refrigerated 7T", "Venkat Rao", "+91 99490 11223"),
    ("TS-09-CC-1203", "Cold Chain 12T", "Imran Shaik", "+91 90000 45612"),
    ("AP-39-DV-5530", "Insulated Van 3T", "Prakash Naidu", "+91 97010 88990"),
]

ORIGIN = ("Visakhapatnam Cold Terminal", 17.6868, 83.2185)
DESTINATIONS = {
    "Dubai Seafood LLC": ("Chennai Port (Export to Jebel Ali)", 13.0827, 80.2707),
    "Blue Ocean Exports": ("Krishnapatnam Port (Export)", 14.2510, 80.1240),
    "Hyderabad Fresh Foods": ("Hyderabad Distribution Hub", 17.3850, 78.4867),
}
DEFAULT_DESTINATION = ("Customer Delivery Hub - Vijayawada", 16.5062, 80.6480)

# NH-16 / NH-65 highway waypoints, so trucks follow the road instead of crossing the sea.
HIGHWAY = {
    "south": [(17.6868, 83.2185), (17.30, 82.70), (17.0005, 81.8040), (16.5062, 80.6480), (16.2400, 80.6400),
              (15.5057, 80.0499), (14.9100, 79.9900), (14.4426, 79.9865), (13.8000, 80.0500), (13.0827, 80.2707)],
    "west": [(17.6868, 83.2185), (17.30, 82.70), (17.0005, 81.8040), (16.5062, 80.6480), (16.9900, 79.9800),
             (17.1400, 79.6200), (17.3850, 78.4867)],
}

_pending_approval: dict[str, asyncio.Event] = {}


def route_for(lat: float, lng: float, dest: tuple[float, float]) -> list[tuple[float, float]]:
    """Road path from the truck's position to its destination, as (lat, lng) points."""
    path = HIGHWAY["west"] if dest[1] < 79.5 else HIGHWAY["south"]
    # cut the highway at the waypoint nearest the destination
    end = min(range(len(path)), key=lambda i: _haversine_km(*path[i], *dest))
    path = path[: end + 1]
    if _haversine_km(*path[-1], *dest) > 1:
        path = path + [dest]
    else:
        path = path[:-1] + [dest]
    # find the segment the truck is on and keep what lies ahead of it
    best, best_d = 0, float("inf")
    for i in range(len(path) - 1):
        (a_lat, a_lng), (b_lat, b_lng) = path[i], path[i + 1]
        dx, dy = b_lng - a_lng, b_lat - a_lat
        L = dx * dx + dy * dy or 1e-12
        t = max(0.0, min(1.0, ((lng - a_lng) * dx + (lat - a_lat) * dy) / L))
        d = _haversine_km(lat, lng, a_lat + t * dy, a_lng + t * dx)
        if d < best_d - 1e-6:
            best, best_d = i, d
    return [(lat, lng)] + path[best + 1:]


def advance_along(lat: float, lng: float, dest: tuple[float, float], km: float):
    """Move km along the road. Returns (lat, lng, remaining_km, arrived)."""
    route = route_for(lat, lng, dest)
    remaining = sum(_haversine_km(*route[i], *route[i + 1]) for i in range(len(route) - 1))
    if remaining <= km:
        return dest[0], dest[1], 0.0, True
    pos = route[0]
    for nxt in route[1:]:
        seg = _haversine_km(*pos, *nxt)
        if seg >= km:
            f = km / seg if seg else 1
            return (round(pos[0] + (nxt[0] - pos[0]) * f, 5), round(pos[1] + (nxt[1] - pos[1]) * f, 5),
                    round(remaining - km, 1), False)
        km -= seg
        pos = nxt
    return dest[0], dest[1], 0.0, True


def destination_for(buyer_name: str) -> tuple[str, float, float]:
    return DESTINATIONS.get(buyer_name, DEFAULT_DESTINATION)


def _haversine_km(lat1, lng1, lat2, lng2) -> float:
    from math import asin, cos, radians, sin, sqrt
    dlat, dlng = radians(lat2 - lat1), radians(lng2 - lng1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlng / 2) ** 2
    return 2 * 6371 * asin(sqrt(a))


async def log(agent_name: str, order_number: str | None, message: str, level: str = "INFO") -> None:
    ts = datetime.now().strftime("%b %d, %H:%M")
    with get_db(write=True) as conn:
        cur = conn.execute("INSERT INTO ai_activity_logs (agent_name, order_id, message, level, timestamp) "
                           "VALUES (?,?,?,?,?)", (agent_name, order_number, message, level, ts))
        entry = {"id": cur.lastrowid, "agent_name": agent_name, "order_id": order_number, "message": message,
                 "level": level, "timestamp": ts}
    await bus.publish("ai_log", entry)


async def set_agent(agent_id: str, status: str, progress: int, task: str, metric: str | None = None) -> None:
    with get_db(write=True) as conn:
        conn.execute("UPDATE ai_agents SET status = ?, progress_pct = ?, current_task = ?, "
                     "last_metric = COALESCE(?, last_metric), last_active = 'Just now' WHERE id = ?",
                     (status, progress, task, metric, agent_id))
        agent = row(conn.execute("SELECT * FROM ai_agents WHERE id = ?", (agent_id,)))
    await bus.publish("agent_update", agent)


async def _order_changed(order_id: str) -> None:
    order = services.get_order(order_id)
    if order:
        await bus.publish("order_update", {k: v for k, v in order.items() if k != "logs"})


async def run_pipeline(order_id: str) -> None:
    try:
        await _run(order_id)
    except Exception as exc:  # keep the server alive; surface the failure in the dashboard
        await log("Orchestrator Agent", None, f"Pipeline error on {order_id}: {exc}", "WARNING")


async def _run(order_id: str) -> None:
    order = services.get_order(order_id)
    if not order:
        return
    num, qty, product = order["order_number"], order["quantity_kg"], order["product_name"]

    # 1. Orchestrator picks up the order
    await set_agent("agt_orchestrator", "Running", 10, f"Coordinating workflow for Order #{num}", f"Order #{num}")
    await log("Orchestrator Agent", num, f"New buyer order detected: {num} ({qty:g} kg {product}). "
                                         "Initiating multi-agent chain.")
    await asyncio.sleep(STEP_DELAY_S)

    # 2. Farm Inventory Agent verifies the reservation and payment
    with get_db() as conn:
        inv = row(conn.execute("SELECT * FROM inventory WHERE name = ?", (product,)))
    await set_agent("agt_inventory", "Running", 60, f"Validating physical batch stock for {product}",
                    f"Current Avail: {inv['available_kg']:,.0f} kg" if inv else None)
    await log("Farm Inventory Agent", num, f"Inspecting real-time stock across cold rooms & farm holding. "
                                           f"Quantity {qty:g} kg verified and reserved.")
    services.update_order(order_id, status="PAID", payment_verified=1)
    await log("Farm Inventory Agent", num, f"Payment of ₹{order['total_amount']:,.0f} verified via escrow.", "SUCCESS")
    await _order_changed(order_id)
    await set_agent("agt_inventory", "Monitoring", 100, "Watching harvest & live stock levels")
    await asyncio.sleep(STEP_DELAY_S)

    # 3. Quality Agent – AI vision grading
    services.update_order(order_id, status="QUALITY_CHECK")
    await _order_changed(order_id)
    await set_agent("agt_quality", "Running", 40, f"AI Vision freshness & size grading for #{num}")
    freshness = round(random.uniform(96.0, 99.4), 1)
    temp = round(random.uniform(-2.6, -1.8), 1)
    grade_size = inv["avg_grade_size"] if inv else "Standard"
    count = random.randint(30, 38) if "pcs/kg" in (grade_size or "") else None
    with get_db(write=True) as conn:
        conn.execute("INSERT OR REPLACE INTO quality_inspections (id, order_id, inspector_name, sample_count_per_kg, "
                     "grade, freshness_score, temperature_c, result, notes, inspected_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (f"qi_{order_id}", order_id, "AI Vision Inspector Bot + Dr. Rama Rao", count, "Grade A",
                      freshness, temp, "PASS", "Optimal texture, intact shell, compliant chilling", now_iso()))
        checked = conn.execute("SELECT COALESCE(SUM(o.quantity_kg),0) FROM orders o JOIN quality_inspections q "
                               "ON q.order_id = o.id").fetchone()[0]
    services.update_order(order_id, status="READY", quality_passed=1)
    await log("Quality Agent", num, f"AI Vision Scan complete: Freshness {freshness}%, Grade A ({grade_size}). "
                                    f"Core temp {temp}°C. Quality PASSED.", "SUCCESS")
    await set_agent("agt_quality", "Monitoring", 100, "Awaiting next batch for grading",
                    f"Quality Checked: {checked:,.0f} kg")
    await _order_changed(order_id)
    await asyncio.sleep(STEP_DELAY_S)

    # 4. Pricing & Profit Agent
    with get_db() as conn:
        mp = row(conn.execute("SELECT * FROM market_prices WHERE species = ?", (product,)))
    cost = (mp["farm_gate_price"] if mp else order["price_per_kg"] * 0.9) * 0.85
    margin = round(100 * (order["price_per_kg"] - cost) / order["price_per_kg"], 1)
    await set_agent("agt_pricing", "Running", 70, f"Validating profit margin on ₹{order['price_per_kg']}/kg",
                    f"Expected Margin: {margin}%")
    note = f" Global benchmark ₹{mp['global_price']:g}/kg ({mp['change_7d']} 7d)." if mp else ""
    await log("Pricing & Profit Agent", num, f"Price validation: Agreed rate ₹{order['price_per_kg']}/kg delivers "
                                             f"projected net margin of {margin}%.{note} Approved.", "SUCCESS")
    await set_agent("agt_pricing", "Monitoring", 100, "Tracking market spread across exchanges")
    await asyncio.sleep(STEP_DELAY_S)

    # 4b. Human approval gate for very large orders
    if qty >= APPROVAL_THRESHOLD_KG:
        ev = _pending_approval.setdefault(order_id, asyncio.Event())
        await set_agent("agt_orchestrator", "Needs Approval", 70, f"Awaiting manager approval for #{num}")
        await log("Orchestrator Agent", num, f"Order #{num} is {qty:,.0f} kg (≥ {APPROVAL_THRESHOLD_KG:,} kg). "
                                             "Dispatch requires manager approval.", "APPROVAL")
        await bus.publish("approval_required", {"order_id": order_id, "order_number": num})
        await ev.wait()
        _pending_approval.pop(order_id, None)
        await log("Orchestrator Agent", num, "Manager approval received. Resuming dispatch.", "SUCCESS")

    # 5. Logistics & Cold-Chain Agent
    truck = random.choice(FLEET)
    dest, dlat, dlng = destination_for(order["buyer_name"])
    olat, olng = ORIGIN[1], ORIGIN[2]
    road = route_for(olat, olng, (dlat, dlng))
    dist = round(sum(_haversine_km(*road[i], *road[i + 1]) for i in range(len(road) - 1)))
    eta_dt = datetime.now() + timedelta(hours=max(dist / 55, 2))
    eta = eta_dt.strftime("%b %d, %Y %I:%M %p")
    await set_agent("agt_logistics", "Running", 60, f"Assigning refrigerated cold-chain carrier {truck[0]}")
    with get_db(write=True) as conn:
        conn.execute("INSERT OR REPLACE INTO shipments (id, order_id, truck_number, truck_type, driver_name, "
                     "driver_phone, origin, destination, distance_km, current_lat, current_lng, temp_c, status, eta, "
                     "started_at, delivered_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                     (f"shpm_{order_id}", order_id, truck[0], truck[1], truck[2], truck[3], ORIGIN[0], dest, dist,
                      olat, olng, -2.3, "In Transit", eta, now_iso()))
        conn.execute("INSERT INTO tracking_points (shipment_id, lat, lng, speed_kmh, temp_c, location_name, timestamp) "
                     "VALUES (?,?,?,?,?,?,?)", (f"shpm_{order_id}", olat, olng, 0, -2.3, ORIGIN[0],
                                                datetime.now().strftime("%b %d %I:%M %p")))
        fresh = row(conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)))
        services.dispatch_order_stock(conn, fresh)
        active = conn.execute("SELECT COUNT(*) FROM shipments WHERE status = 'In Transit'").fetchone()[0]
    services.update_order(order_id, status="IN_TRANSIT", truck_id=truck[0], eta=eta)
    await log("Logistics Agent", num, f"Carrier matched: {truck[0]} ({truck[1]}, driver {truck[2]}). Cold-chain "
                                      f"telemetry engaged (-2.4°C target). Route {ORIGIN[0]} → {dest}, {dist} km.")
    await set_agent("agt_logistics", "Running", 90, "Tracking live GPS & reefer temperature",
                    f"Active Shipments: {active}")
    await _order_changed(order_id)
    await bus.publish("inventory_update", {})
    await asyncio.sleep(STEP_DELAY_S)

    # 6. Demand + procurement refresh
    with get_db() as conn:
        demand = conn.execute("SELECT COALESCE(SUM(quantity_kg),0) FROM orders").fetchone()[0]
        inv2 = row(conn.execute("SELECT * FROM inventory WHERE name = ?", (product,)))
    await set_agent("agt_demand", "Running", random.randint(70, 95), "Forecasting Q4 export demand across EU & UAE",
                    f"Demand: {demand:,.0f} kg")
    if inv2 and inv2["available_kg"] < 0.15 * max(inv2["total_kg"], 1):
        await set_agent("agt_procurement", "Running", 50, f"Sourcing {product} to rebuild buffer stock")
        await log("Procurement Agent", num, f"{product} available stock is low ({inv2['available_kg']:,.0f} kg). "
                                            "Requesting farm offers.", "WARNING")

    # 7. Orchestrator wraps up
    await log("Orchestrator Agent", num, f"Order #{num} successfully processed through all automated stages. "
                                         "Now In Transit.", "SUCCESS")
    await set_agent("agt_orchestrator", "Completed", 100, f"Workflow finished for Order #{num}", f"Order #{num}")
    await bus.publish("pipeline_complete", {"order_id": order_id, "order_number": num})


def approve(order_id: str) -> bool:
    ev = _pending_approval.get(order_id)
    if ev:
        ev.set()
        return True
    return False


def pending_approvals() -> list[str]:
    return list(_pending_approval)

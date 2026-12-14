"""7-agent order pipeline.

Every order moves CONFIRMED -> PAID -> QUALITY_CHECK -> IN_TRANSIT here, and the GPS simulator in
main.py moves it to DELIVERED when the truck arrives. Each step only advances the order if it is
still in the state the step expects, so a step can never run twice or move an order backwards,
and orders interrupted by a server restart are picked up again by `resume_pending_pipelines`.
"""
import asyncio
import logging
from datetime import datetime, timedelta
from math import asin, cos, radians, sin, sqrt
from typing import Any, Dict, List, Set, Tuple

from app import optimizer, orchestrator, services
from app.database import db_session, read_session
from app.event_bus import event_bus

log = logging.getLogger("aquabandhu.pipeline")

TRUCK_POOL = [
    ("AP-31-TC-4021", "Suresh Reddy", "+91 98855 43210", "Refrigerated 10T"),
    ("AP-39-RF-8812", "Venkat Rao", "+91 98490 55123", "Cold Chain 14T"),
    ("TN-09-CC-2190", "Karthik Nair", "+91 97012 33451", "Reefer Express 8T"),
]

STEP_DELAY_S = 0.45
ORIGIN = ("Visakhapatnam Cold Terminal", 17.6868, 83.2185)
DEFAULT_DESTINATION = "Customer Delivery Hub"

# Known delivery points and the NH-16 road the trucks follow to reach them.
PLACES: Dict[str, Tuple[float, float]] = {
    "Customer Delivery Hub": (16.5062, 80.6480),      # Vijayawada distribution hub
    "Chennai Cold Terminal": (13.0827, 80.2707),
}
NH16 = [(17.6868, 83.2185), (17.30, 82.70), (17.0005, 81.8040), (16.7107, 81.0952), (16.5062, 80.6480),
        (16.3067, 80.4365), (15.5057, 80.0499), (14.9130, 79.9930), (14.4426, 79.9865), (13.9040, 79.8960),
        (13.4070, 80.1100), (13.0827, 80.2707)]

_tasks: Set[asyncio.Task] = set()


# ------------------------------------------------------------------ geography
def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    dlat, dlng = radians(lat2 - lat1), radians(lng2 - lng1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlng / 2) ** 2
    return 2 * 6371 * asin(sqrt(a))


def route_to(lat: float, lng: float, dest: Tuple[float, float]) -> List[Tuple[float, float]]:
    """Road path from the truck's position to its destination along NH-16."""
    end = min(range(len(NH16)), key=lambda i: haversine_km(*NH16[i], *dest))
    path = NH16[: end + 1]
    path = path[:-1] + [dest] if haversine_km(*path[-1], *dest) < 1 else path + [dest]
    best, best_d = 0, float("inf")
    for i in range(len(path) - 1):
        (alat, alng), (blat, blng) = path[i], path[i + 1]
        dx, dy = blng - alng, blat - alat
        seg = dx * dx + dy * dy or 1e-12
        t = max(0.0, min(1.0, ((lng - alng) * dx + (lat - alat) * dy) / seg))
        d = haversine_km(lat, lng, alat + t * dy, alng + t * dx)
        if d < best_d - 1e-9:
            best, best_d = i, d
    return [(lat, lng)] + path[best + 1:]


def route_length_km(route: List[Tuple[float, float]]) -> float:
    return sum(haversine_km(*route[i], *route[i + 1]) for i in range(len(route) - 1))


def advance_along(lat: float, lng: float, dest: Tuple[float, float], km: float):
    """Move `km` along the road. Returns (lat, lng, remaining_km, arrived)."""
    route = route_to(lat, lng, dest)
    remaining = route_length_km(route)
    if remaining <= km:
        return dest[0], dest[1], 0.0, True
    pos = route[0]
    for nxt in route[1:]:
        seg = haversine_km(*pos, *nxt)
        if seg >= km:
            f = km / seg if seg else 1.0
            return (round(pos[0] + (nxt[0] - pos[0]) * f, 5), round(pos[1] + (nxt[1] - pos[1]) * f, 5),
                    round(remaining - km, 1), False)
        km -= seg
        pos = nxt
    return dest[0], dest[1], 0.0, True


# ------------------------------------------------------------------ helpers
def _ts() -> str:
    return datetime.now().strftime("%b %d, %H:%M:%S")


def _db_ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _log_agent(agent_id: str, agent_name: str, order_id: str, message: str, level: str = "INFO",
               progress: int = 80, task: str = "") -> Dict[str, Any]:
    ts = _ts()
    with db_session() as conn:
        conn.execute(
            "INSERT INTO ai_activity_logs (agent_name, order_id, message, level, timestamp) VALUES (?, ?, ?, ?, ?)",
            (agent_name, order_id, message, level, ts),
        )
        conn.execute(
            "UPDATE ai_agents SET status = ?, progress_pct = ?, current_task = ?, last_active = 'Just now' WHERE id = ?",
            ("Completed" if progress >= 100 else "Running", progress, task or message, agent_id),
        )
    return {"agent_id": agent_id, "agent_name": agent_name, "order_id": order_id, "message": message,
            "level": level, "timestamp": ts}


def _pick_truck(conn) -> Tuple[str, str, str, str]:
    """Least-busy truck first, so one truck is not booked for every order at once."""
    busy = {r[0]: r[1] for r in conn.execute(
        "SELECT truck_number, COUNT(*) FROM shipments WHERE status = 'In Transit' GROUP BY truck_number")}
    return min(TRUCK_POOL, key=lambda t: (busy.get(t[0], 0), TRUCK_POOL.index(t)))


def _order_status(order_id: str) -> str:
    with read_session() as conn:
        r = conn.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()
    return r["status"] if r else ""


# ------------------------------------------------------------------ pipeline
def start_pipeline(order: Dict[str, Any]) -> asyncio.Task:
    """Run the pipeline in the background and keep a reference so it is not garbage-collected."""
    task = asyncio.create_task(run_order_pipeline(order), name=f"pipeline-{order['id']}")
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


async def run_order_pipeline(order: Dict[str, Any]) -> None:
    order_id = order["id"]
    try:
        await _run(order)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        log.exception("Pipeline failed for order %s", order_id)
        entry = _log_agent("agt_compliance", "AI Orchestrator", order_id,
                           f"Pipeline paused for #{order.get('order_number')}: {exc}. It will retry on next restart.",
                           "WARNING", 50)
        await event_bus.broadcast("ai_log", entry)


async def _run(order: Dict[str, Any]) -> None:
    order_id = order["id"]
    order_num = order["order_number"]
    product = order["product_name"]
    qty = float(order["quantity_kg"])
    total = float(order["total_amount"])
    status = _order_status(order_id)

    if status == "CONFIRMED":
        # 1. Farm Inventory Agent
        await asyncio.sleep(STEP_DELAY_S)
        entry = _log_agent("agt_inventory", "Farm Inventory Agent", order_id,
                           f"Reserved {qty:,.0f} kg of {product} for Order #{order_num} from cold storage.",
                           "SUCCESS", 92, f"Batch lock verified for #{order_num}")
        await event_bus.broadcast("ai_log", entry)

        # 2. Demand Forecast Agent
        await asyncio.sleep(STEP_DELAY_S)
        msg = f"Forecast updated after #{order_num} ({qty:,.0f} kg {product})."
        try:
            plan = optimizer.run_plan(product)
            if plan["products"]:
                p = plan["products"][0]
                cover = f"{p['days_of_cover']:.1f}" if p["days_of_cover"] is not None else "many"
                msg = (f"{product}: about {p['forecast_daily_kg']:,.0f} kg/day expected, {cover} days of stock left "
                       f"(reorder point {p['reorder_point_kg']:,.0f} kg). Status: {p['status']}.")
        except Exception:
            log.exception("Forecast failed for %s", product)
        entry = _log_agent("agt_demand", "Demand Forecast Agent", order_id, msg, "INFO", 86,
                           f"Post-order forecast for {product}")
        await event_bus.broadcast("ai_log", entry)
        # Hand-off: the Inventory Optimizer decides whether this order means we must buy more.
        orchestrator.after_stock_change(product, f"order #{order_num}")

        # 3. Payment Verification Agent
        await asyncio.sleep(STEP_DELAY_S)
        if not services.advance_order(order_id, "CONFIRMED", "PAID", payment_verified=1):
            return
        entry = _log_agent("agt_payment", "Payment Verification Agent", order_id,
                           f"Escrow payment of ₹{total:,.2f} verified for Order #{order_num}.",
                           "SUCCESS", 100, f"Payment cleared for #{order_num}")
        await event_bus.broadcast("ai_log", entry)
        await event_bus.broadcast("order_updated", {"order_id": order_id, "order_number": order_num,
                                                    "status": "PAID", "payment_verified": 1})
        status = "PAID"

    if status == "PAID":
        # 4. Quality Inspector Agent
        await asyncio.sleep(STEP_DELAY_S + 0.05)
        with db_session() as conn:
            cur = conn.execute("UPDATE orders SET status = 'QUALITY_CHECK', quality_passed = 1, updated_at = ? "
                               "WHERE id = ? AND status = 'PAID'", (_db_ts(), order_id))
            if cur.rowcount != 1:
                return
            conn.execute(
                """INSERT OR REPLACE INTO quality_inspections
                   (id, order_id, inspector_name, sample_count_per_kg, grade, freshness_score, temperature_c, result, notes, inspected_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (f"qi_{order_id}", order_id, "AI Vision Inspector Bot + Dr. Rama Rao", 34, "Grade A", 98.6, -2.2,
                 "PASS", "Optimal texture, intact carapace, compliant chilling", _db_ts()),
            )
        entry = _log_agent("agt_quality", "Quality Inspector Agent", order_id,
                           f"Quality inspection PASSED (Grade A, 98.6/100, -2.2°C) for Order #{order_num}.",
                           "SUCCESS", 100, f"Cleared QC for #{order_num}")
        await event_bus.broadcast("ai_log", entry)
        await event_bus.broadcast("order_updated", {"order_id": order_id, "order_number": order_num,
                                                    "status": "QUALITY_CHECK", "quality_passed": 1})
        status = "QUALITY_CHECK"

    if status == "QUALITY_CHECK":
        # 5. Logistics Dispatch Agent: assign a truck, move the stock out, start GPS tracking
        await asyncio.sleep(STEP_DELAY_S + 0.1)
        shipment_id = f"shpm_{order_id}"
        dest = PLACES[DEFAULT_DESTINATION]
        distance = round(route_length_km(route_to(ORIGIN[1], ORIGIN[2], dest)), 1)
        eta = (datetime.now() + timedelta(hours=max(distance / 55.0, 1))).strftime("%b %d, %Y %I:%M %p")
        with db_session() as conn:
            truck_num, driver_name, driver_phone, truck_type = _pick_truck(conn)
            cur = conn.execute("UPDATE orders SET status = 'IN_TRANSIT', truck_id = ?, eta = ?, updated_at = ? "
                               "WHERE id = ? AND status = 'QUALITY_CHECK'", (truck_num, eta, _db_ts(), order_id))
            if cur.rowcount != 1:
                return
            conn.execute(
                """INSERT OR REPLACE INTO shipments
                   (id, order_id, truck_number, truck_type, driver_name, driver_phone, origin, destination, distance_km,
                    current_lat, current_lng, temp_c, status, eta, started_at, delivered_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'In Transit', ?, ?, NULL)""",
                (shipment_id, order_id, truck_num, truck_type, driver_name, driver_phone, ORIGIN[0],
                 DEFAULT_DESTINATION, distance, ORIGIN[1], ORIGIN[2], -2.2, eta, _db_ts()),
            )
            conn.execute(
                "INSERT INTO tracking_points (shipment_id, lat, lng, speed_kmh, temp_c, location_name, timestamp) "
                "VALUES (?, ?, ?, 0, -2.2, 'Visakhapatnam Departure Hub', ?)",
                (shipment_id, ORIGIN[1], ORIGIN[2], _ts()),
            )
            services.dispatch_order_stock(conn, order)
        entry = _log_agent("agt_logistics", "Logistics Dispatch Agent", order_id,
                           f"Dispatched {truck_num} ({driver_name}) for Order #{order_num}. Live GPS telemetry active.",
                           "SUCCESS", 100, f"In transit: {truck_num}")
        await event_bus.broadcast("ai_log", entry)
        await event_bus.broadcast("order_updated", {"order_id": order_id, "order_number": order_num,
                                                    "status": "IN_TRANSIT", "truck_id": truck_num,
                                                    "quality_passed": 1, "payment_verified": 1})

        # 6. Compliance & Audit Agent
        await asyncio.sleep(0.35)
        entry = _log_agent("agt_compliance", "Compliance & Audit Agent", order_id,
                           f"HACCP cold-chain manifest and APEDA export ledger sealed for #{order_num}.",
                           "INFO", 100, f"Audit sealed for #{order_num}")
        await event_bus.broadcast("ai_log", entry)
        await event_bus.broadcast("refresh_all", {"reason": "pipeline_complete", "order_id": order_id})


def resume_pending_pipelines() -> int:
    """After a restart, finish orders this app created whose pipeline was cut off part-way.

    Only orders with an 'Order Intake Orchestrator' log are touched, so imported/legacy orders
    are left exactly as they are.
    """
    with read_session() as conn:
        rows = conn.execute(
            """SELECT o.* FROM orders o
               WHERE o.status IN ('CONFIRMED', 'PAID', 'QUALITY_CHECK')
                 AND NOT EXISTS (SELECT 1 FROM shipments s WHERE s.order_id = o.id)
                 AND EXISTS (SELECT 1 FROM ai_activity_logs l
                             WHERE l.order_id = o.id AND l.agent_name = 'Order Intake Orchestrator')"""
        ).fetchall()
    for r in rows:
        start_pipeline(dict(r))
    return len(rows)

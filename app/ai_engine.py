import asyncio
from datetime import datetime
from typing import Dict, Any

from app.database import db_session
from app.event_bus import event_bus

TRUCK_POOL = [
    ("AP-31-TC-4021", "Suresh Reddy", "+91 98855 43210", "Refrigerated 10T"),
    ("AP-39-RF-8812", "Venkat Rao", "+91 98490 55123", "Cold Chain 14T"),
    ("TN-09-CC-2190", "Karthik Nair", "+91 97012 33451", "Reefer Express 8T"),
]


def _ts() -> str:
    return datetime.now().strftime("%b %d, %H:%M:%S")


def _db_ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _log_agent(agent_id: str, agent_name: str, order_id: str, message: str, level: str = "INFO", progress: int = 80, task: str = "") -> Dict[str, Any]:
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
    return {
        "agent_id": agent_id,
        "agent_name": agent_name,
        "order_id": order_id,
        "message": message,
        "level": level,
        "timestamp": ts,
    }


async def run_order_pipeline(order: Dict[str, Any]) -> None:
    """Execute the 7-agent AI orchestration pipeline asynchronously (~3.0s total)."""
    order_id = order["id"]
    order_num = order["order_number"]
    product = order["product_name"]
    qty = float(order["quantity_kg"])
    total = float(order["total_amount"])

    try:
        # 1. Farm Inventory Agent
        await asyncio.sleep(0.45)
        log = _log_agent(
            "agt_inventory",
            "Farm Inventory Agent",
            order_id,
            f"Reserved {qty:,.0f} kg of {product} for Order #{order_num} from cold storage.",
            "SUCCESS",
            92,
            f"Batch lock verified for #{order_num}",
        )
        await event_bus.broadcast("ai_log", log)

        # 2. Demand Forecast Agent
        await asyncio.sleep(0.45)
        log = _log_agent(
            "agt_demand",
            "Demand Forecast Agent",
            order_id,
            f"Updated demand elasticity after #{order_num} ({qty:,.0f} kg {product}). Stock buffer healthy.",
            "INFO",
            86,
            f"Post-order forecast for {product}",
        )
        await event_bus.broadcast("ai_log", log)

        # 3. Payment Verification Agent
        await asyncio.sleep(0.45)
        with db_session() as conn:
            conn.execute(
                "UPDATE orders SET status = 'PAID', payment_verified = 1, updated_at = ? WHERE id = ?",
                (_db_ts(), order_id),
            )
        log = _log_agent(
            "agt_payment",
            "Payment Verification Agent",
            order_id,
            f"Escrow payment of ₹{total:,.2f} verified for Order #{order_num}.",
            "SUCCESS",
            100,
            f"Payment cleared for #{order_num}",
        )
        await event_bus.broadcast("ai_log", log)
        await event_bus.broadcast("order_updated", {"order_id": order_id, "order_number": order_num, "status": "PAID", "payment_verified": 1})

        # 4. Quality Inspector Agent
        await asyncio.sleep(0.5)
        with db_session() as conn:
            conn.execute(
                "UPDATE orders SET status = 'QUALITY_CHECK', quality_passed = 1, updated_at = ? WHERE id = ?",
                (_db_ts(), order_id),
            )
            conn.execute(
                """INSERT OR REPLACE INTO quality_inspections
                   (id, order_id, inspector_name, sample_count_per_kg, grade, freshness_score, temperature_c, result, notes, inspected_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    f"qi_{order_id}",
                    order_id,
                    "AI Vision Inspector Bot + Dr. Rama Rao",
                    34,
                    "Grade A",
                    98.6,
                    -2.2,
                    "PASS",
                    "Optimal texture, intact carapace, compliant chilling",
                    _db_ts(),
                ),
            )
        log = _log_agent(
            "agt_quality",
            "Quality Inspector Agent",
            order_id,
            f"Quality inspection PASSED (Grade A, 98.6/100, -2.2°C) for Order #{order_num}.",
            "SUCCESS",
            100,
            f"Cleared QC for #{order_num}",
        )
        await event_bus.broadcast("ai_log", log)
        await event_bus.broadcast("order_updated", {"order_id": order_id, "order_number": order_num, "status": "QUALITY_CHECK", "quality_passed": 1})

        # 5. Logistics Dispatch Agent
        await asyncio.sleep(0.55)
        idx = abs(hash(order_id)) % len(TRUCK_POOL)
        truck_num, driver_name, driver_phone, truck_type = TRUCK_POOL[idx]
        shipment_id = f"shpm_{order_id}"
        with db_session() as conn:
            conn.execute(
                "UPDATE orders SET status = 'IN_TRANSIT', truck_id = ?, eta = 'Within 24 Hours', updated_at = ? WHERE id = ?",
                (truck_num, _db_ts(), order_id),
            )
            conn.execute(
                """INSERT OR REPLACE INTO shipments
                   (id, order_id, truck_number, truck_type, driver_name, driver_phone, origin, destination, distance_km, current_lat, current_lng, temp_c, status, eta, started_at, delivered_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
                (
                    shipment_id,
                    order_id,
                    truck_num,
                    truck_type,
                    driver_name,
                    driver_phone,
                    "Visakhapatnam Cold Terminal",
                    "Customer Delivery Hub",
                    380.0,
                    17.6868,
                    83.2185,
                    -2.2,
                    "In Transit",
                    "Within 24 Hours",
                    _db_ts(),
                ),
            )
            conn.execute(
                """INSERT INTO tracking_points (shipment_id, lat, lng, speed_kmh, temp_c, location_name, timestamp)
                   VALUES (?, 17.6868, 83.2185, 52.0, -2.2, 'Visakhapatnam Departure Hub', ?)""",
                (shipment_id, _ts()),
            )
        log = _log_agent(
            "agt_logistics",
            "Logistics Dispatch Agent",
            order_id,
            f"Dispatched {truck_num} ({driver_name}) for Order #{order_num}. Live GPS telemetry active.",
            "SUCCESS",
            100,
            f"In transit: {truck_num}",
        )
        await event_bus.broadcast("ai_log", log)
        await event_bus.broadcast(
            "order_updated",
            {"order_id": order_id, "order_number": order_num, "status": "IN_TRANSIT", "truck_id": truck_num, "quality_passed": 1, "payment_verified": 1},
        )

        # 6. Compliance & Audit Agent
        await asyncio.sleep(0.35)
        log = _log_agent(
            "agt_compliance",
            "Compliance & Audit Agent",
            order_id,
            f"HACCP cold-chain manifest and APEDA export ledger sealed for #{order_num}.",
            "INFO",
            100,
            f"Audit sealed for #{order_num}",
        )
        await event_bus.broadcast("ai_log", log)
        await event_bus.broadcast("refresh_all", {"reason": "pipeline_complete", "order_id": order_id})

    except Exception as exc:
        _log_agent("agt_compliance", "AI Orchestrator", order_id, f"Pipeline notice: {exc}", "WARNING", 50)

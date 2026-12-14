import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.database import db_session, rows_to_dicts


def _now_display() -> str:
    return datetime.now().strftime("%b %d, %Y %I:%M %p")


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _generate_order_number(conn) -> str:
    rows = conn.execute("SELECT order_number FROM orders").fetchall()
    max_num = 200
    for r in rows:
        val = str(r["order_number"] or "")
        digits = "".join(ch for ch in val if ch.isdigit())
        if digits:
            max_num = max(max_num, int(digits))
    return f"AC{max_num + 1}"


def get_overview() -> Dict[str, Any]:
    with db_session() as conn:
        inv_totals = conn.execute(
            "SELECT COALESCE(SUM(total_kg),0) AS total_kg, COALESCE(SUM(available_kg),0) AS avail_kg, COALESCE(SUM(reserved_kg),0) AS res_kg FROM inventory"
        ).fetchone()
        active_orders = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE status NOT IN ('DELIVERED', 'COMPLETED', 'CANCELLED')"
        ).fetchone()[0]
        total_orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        revenue = conn.execute("SELECT COALESCE(SUM(total_amount),0) FROM orders").fetchone()[0]
        active_shipments = conn.execute(
            "SELECT COUNT(*) FROM shipments WHERE status = 'In Transit'"
        ).fetchone()[0]
        agents = rows_to_dicts(conn.execute("SELECT * FROM ai_agents").fetchall())
        recent_logs = rows_to_dicts(
            conn.execute("SELECT * FROM ai_activity_logs ORDER BY id DESC LIMIT 12").fetchall()
        )
        recent_orders = rows_to_dicts(
            conn.execute("SELECT * FROM orders ORDER BY rowid DESC LIMIT 8").fetchall()
        )
        storage = rows_to_dicts(conn.execute("SELECT * FROM storage_locations").fetchall())
        total_cap = sum(s["capacity_kg"] for s in storage) or 1
        total_used = sum(s["current_stock_kg"] for s in storage)

        return {
            "kpis": {
                "total_stock_kg": round(inv_totals["total_kg"], 1),
                "available_quantity_kg": round(inv_totals["avail_kg"], 1),
                "reserved_quantity_kg": round(inv_totals["res_kg"], 1),
                "active_orders": active_orders,
                "total_orders": total_orders,
                "total_revenue": round(revenue, 2),
                "active_shipments": active_shipments,
                "warehouse_utilization_pct": round((total_used / total_cap) * 100, 1),
                "active_agents": sum(1 for a in agents if a["status"] in ("Running", "Monitoring", "Completed")),
                "cold_chain_temp_c": -2.1,
            },
            "agents": agents,
            "recent_logs": recent_logs,
            "recent_orders": recent_orders,
            "storage_locations": storage,
        }


def get_marketplace() -> Dict[str, Any]:
    with db_session() as conn:
        listings = rows_to_dicts(
            conn.execute("SELECT * FROM listings ORDER BY id ASC").fetchall()
        )
        prices = rows_to_dicts(conn.execute("SELECT * FROM market_prices").fetchall())
        return {"listings": listings, "market_prices": prices}


def get_inventory() -> Dict[str, Any]:
    with db_session() as conn:
        items = rows_to_dicts(conn.execute("SELECT * FROM inventory ORDER BY name ASC").fetchall())
        storage = rows_to_dicts(conn.execute("SELECT * FROM storage_locations").fetchall())
        history = rows_to_dicts(
            conn.execute("SELECT * FROM stock_history ORDER BY rowid DESC LIMIT 20").fetchall()
        )
        return {"items": items, "storage_locations": storage, "stock_history": history}


def get_orders() -> Dict[str, Any]:
    with db_session() as conn:
        orders = rows_to_dicts(conn.execute("SELECT * FROM orders ORDER BY rowid DESC").fetchall())
        return {"orders": orders}


def get_order_detail(order_id: str) -> Optional[Dict[str, Any]]:
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE id = ? OR order_number = ?", (order_id, order_id)
        ).fetchone()
        if not row:
            return None
        order = dict(row)
        logs = rows_to_dicts(
            conn.execute(
                "SELECT * FROM ai_activity_logs WHERE order_id = ? OR order_id = ? ORDER BY id DESC",
                (order["id"], order["order_number"]),
            ).fetchall()
        )
        qc = conn.execute(
            "SELECT * FROM quality_inspections WHERE order_id = ? LIMIT 1", (order["id"],)
        ).fetchone()
        shipment = conn.execute(
            "SELECT * FROM shipments WHERE order_id = ? LIMIT 1", (order["id"],)
        ).fetchone()
        tracking = []
        if shipment:
            tracking = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM tracking_points WHERE shipment_id = ? ORDER BY id DESC LIMIT 15",
                    (shipment["id"],),
                ).fetchall()
            )
        order["logs"] = logs
        order["quality_inspection"] = dict(qc) if qc else None
        order["shipment"] = dict(shipment) if shipment else None
        order["tracking_points"] = tracking
        return order


def place_order(
    listing_id: str,
    quantity_kg: float,
    buyer_name: str = "Dubai Seafood LLC",
    buyer_id: str = "usr_buyer_dubai",
    priority: str = "High",
) -> Dict[str, Any]:
    if quantity_kg <= 0:
        raise ValueError("Quantity must be greater than zero.")

    with db_session() as conn:
        listing = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
        if not listing:
            raise ValueError(f"Listing '{listing_id}' not found.")
        min_kg = listing["min_order_kg"] or 0
        if quantity_kg < min_kg:
            raise ValueError(f"Minimum order for {listing['product_name']} is {min_kg:g} kg.")
        if listing["available_kg"] < quantity_kg:
            raise ValueError(
                f"Insufficient stock for {listing['product_name']}: requested {quantity_kg} kg, available {listing['available_kg']} kg."
            )

        order_id = f"ord_{uuid.uuid4().hex[:8]}"
        order_number = _generate_order_number(conn)
        price_per_kg = float(listing["price_per_kg"])
        total_amount = round(price_per_kg * quantity_kg, 2)
        now_iso = _now_iso()
        now_disp = _now_display()

        conn.execute(
            "UPDATE listings SET available_kg = available_kg - ? WHERE id = ?",
            (quantity_kg, listing_id),
        )
        conn.execute(
            "UPDATE inventory SET available_kg = MAX(0, available_kg - ?), reserved_kg = reserved_kg + ?, last_updated = ? WHERE name = ?",
            (quantity_kg, quantity_kg, now_disp, listing["product_name"]),
        )
        conn.execute(
            """INSERT INTO orders
               (id, order_number, buyer_id, buyer_name, product_name, species, quantity_kg, price_per_kg, total_amount, status, priority, farm_id, warehouse_id, truck_id, eta, payment_verified, quality_passed, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONFIRMED', ?, ?, 'loc_main_cold', NULL, 'Pending Dispatch', 0, 0, ?, ?)""",
            (
                order_id,
                order_number,
                buyer_id,
                buyer_name,
                listing["product_name"],
                listing["species"],
                quantity_kg,
                price_per_kg,
                total_amount,
                priority,
                listing["farm_id"],
                now_iso,
                now_iso,
            ),
        )
        conn.execute(
            """INSERT INTO stock_history (id, type, product_name, quantity_kg, source_destination, reference, status, timestamp)
               VALUES (?, 'Stock Out', ?, ?, ?, ?, 'Reserved', ?)""",
            (
                f"sh_{uuid.uuid4().hex[:8]}",
                listing["product_name"],
                quantity_kg,
                f"Order #{order_number} ({buyer_name})",
                f"ORD-{order_number}",
                now_disp,
            ),
        )
        conn.execute(
            """INSERT INTO audit_logs (actor, action, entity, entity_id, details, timestamp)
               VALUES (?, 'PLACE_ORDER', 'order', ?, ?, ?)""",
            (
                buyer_name,
                order_id,
                f"Purchased {quantity_kg}kg of {listing['product_name']} at ₹{price_per_kg}/kg (Total: ₹{total_amount:,.2f})",
                now_disp,
            ),
        )
        conn.execute(
            "INSERT INTO ai_activity_logs (agent_name, order_id, message, level, timestamp) VALUES (?, ?, ?, 'INFO', ?)",
            (
                "Order Intake Orchestrator",
                order_id,
                f"Order #{order_number} created by {buyer_name} ({quantity_kg:,.0f} kg {listing['product_name']}). Triggering 7-agent pipeline.",
                datetime.now().strftime("%b %d, %H:%M:%S"),
            ),
        )

        order = dict(conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())
        return order


def record_harvest(
    product_name: str,
    quantity_kg: float,
    farm_source: str = "Farm - Kakinada",
    grade_size: str = "30-40 pcs/kg",
    storage_location_id: str = "loc_main_cold",
    notes: str = "",
) -> Dict[str, Any]:
    if quantity_kg <= 0:
        raise ValueError("Harvest quantity must be greater than zero.")

    now_disp = _now_display()
    ref = f"HVST-{datetime.now().strftime('%Y-%m%d-%H%M%S')}"
    hist_id = f"sh_{uuid.uuid4().hex[:8]}"

    with db_session() as conn:
        inv = conn.execute("SELECT * FROM inventory WHERE name = ?", (product_name,)).fetchone()
        if inv:
            conn.execute(
                "UPDATE inventory SET total_kg = total_kg + ?, available_kg = available_kg + ?, avg_grade_size = ?, last_updated = ? WHERE id = ?",
                (quantity_kg, quantity_kg, grade_size or inv["avg_grade_size"], now_disp, inv["id"]),
            )
        else:
            conn.execute(
                """INSERT INTO inventory (id, product_code, name, species, total_kg, available_kg, reserved_kg, location_id, location_name, avg_grade_size, temp_c, image_url, last_updated)
                   VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, -2.0, '/static/assets/vannamei_prawns.jpg', ?)""",
                (
                    f"inv_{uuid.uuid4().hex[:6]}",
                    f"PRD-{uuid.uuid4().hex[:4].upper()}",
                    product_name,
                    product_name,
                    quantity_kg,
                    quantity_kg,
                    storage_location_id,
                    farm_source,
                    grade_size,
                    now_disp,
                ),
            )

        conn.execute(
            "UPDATE listings SET available_kg = available_kg + ? WHERE product_name = ?",
            (quantity_kg, product_name),
        )
        conn.execute(
            "UPDATE storage_locations SET current_stock_kg = current_stock_kg + ? WHERE id = ?",
            (quantity_kg, storage_location_id),
        )
        conn.execute(
            """INSERT INTO stock_history (id, type, product_name, quantity_kg, source_destination, reference, status, timestamp)
               VALUES (?, 'Stock In', ?, ?, ?, ?, 'Completed', ?)""",
            (hist_id, product_name, quantity_kg, farm_source, ref, now_disp),
        )
        conn.execute(
            "INSERT INTO ai_activity_logs (agent_name, order_id, message, level, timestamp) VALUES (?, NULL, ?, 'SUCCESS', ?)",
            (
                "Farm Inventory Agent",
                f"Stock In: +{quantity_kg:,.0f} kg {product_name} from {farm_source} ({ref}). {notes}".strip(),
                datetime.now().strftime("%b %d, %H:%M:%S"),
            ),
        )
        conn.execute(
            """INSERT INTO audit_logs (actor, action, entity, entity_id, details, timestamp)
               VALUES ('Warehouse Manager', 'STOCK_IN', 'inventory', ?, ?, ?)""",
            (ref, f"Added {quantity_kg} kg {product_name} from {farm_source}", now_disp),
        )

    return {
        "reference": ref,
        "product_name": product_name,
        "quantity_added": quantity_kg,
        "farm_source": farm_source,
        "storage_location_id": storage_location_id,
        "timestamp": now_disp,
    }


def record_stock_out(
    product_name: str,
    quantity_kg: float,
    destination: str = "Direct Dispatch",
    notes: str = "",
) -> Dict[str, Any]:
    if quantity_kg <= 0:
        raise ValueError("Quantity must be greater than zero.")

    now_disp = _now_display()
    ref = f"DISP-{datetime.now().strftime('%Y-%m%d-%H%M%S')}"
    hist_id = f"sh_{uuid.uuid4().hex[:8]}"

    with db_session() as conn:
        inv = conn.execute("SELECT * FROM inventory WHERE name = ?", (product_name,)).fetchone()
        if not inv or inv["available_kg"] < quantity_kg:
            avail = inv["available_kg"] if inv else 0
            raise ValueError(f"Insufficient available stock for {product_name} (avail: {avail} kg).")

        conn.execute(
            "UPDATE inventory SET total_kg = MAX(0, total_kg - ?), available_kg = MAX(0, available_kg - ?), last_updated = ? WHERE id = ?",
            (quantity_kg, quantity_kg, now_disp, inv["id"]),
        )
        conn.execute(
            "UPDATE listings SET available_kg = MAX(0, available_kg - ?) WHERE product_name = ?",
            (quantity_kg, product_name),
        )
        conn.execute(
            """INSERT INTO stock_history (id, type, product_name, quantity_kg, source_destination, reference, status, timestamp)
               VALUES (?, 'Stock Out', ?, ?, ?, ?, 'Completed', ?)""",
            (hist_id, product_name, quantity_kg, destination, ref, now_disp),
        )
        conn.execute(
            "INSERT INTO ai_activity_logs (agent_name, order_id, message, level, timestamp) VALUES (?, NULL, ?, 'INFO', ?)",
            (
                "Farm Inventory Agent",
                f"Stock Out: -{quantity_kg:,.0f} kg {product_name} to {destination} ({ref}). {notes}".strip(),
                datetime.now().strftime("%b %d, %H:%M:%S"),
            ),
        )

    return {
        "reference": ref,
        "product_name": product_name,
        "quantity_removed": quantity_kg,
        "destination": destination,
        "timestamp": now_disp,
    }


def get_farms() -> Dict[str, Any]:
    with db_session() as conn:
        farms = rows_to_dicts(conn.execute("SELECT * FROM farms").fetchall())
        ponds = rows_to_dicts(conn.execute("SELECT * FROM ponds").fetchall())
        for f in farms:
            f["ponds"] = [p for p in ponds if p["farm_id"] == f["id"]]
        return {"farms": farms, "ponds": ponds}


def get_shipments() -> Dict[str, Any]:
    with db_session() as conn:
        shipments = rows_to_dicts(conn.execute("SELECT * FROM shipments ORDER BY rowid DESC").fetchall())
        for s in shipments:
            s["tracking_points"] = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM tracking_points WHERE shipment_id = ? ORDER BY id DESC LIMIT 10",
                    (s["id"],),
                ).fetchall()
            )
        return {"shipments": shipments}

"""Transactional order placement, inventory reservations, harvest intake and stock dispatch."""
import uuid

from .database import get_db, now_display, now_iso, row, rows


class ServiceError(ValueError):
    """A business-rule violation that should be shown to the user (HTTP 400)."""


# ---------------------------------------------------------------- helpers
def _next_order_number(conn) -> str:
    nums = [r[0] for r in conn.execute("SELECT order_number FROM orders")]
    highest = max((int(n[2:]) for n in nums if n.startswith("AC") and n[2:].isdigit()), default=200)
    return f"AC{highest + 1}"


def _sync_listing(conn, product_name: str) -> None:
    inv = conn.execute("SELECT available_kg FROM inventory WHERE name = ?", (product_name,)).fetchone()
    if inv is not None:
        conn.execute("UPDATE listings SET available_kg = ?, status = CASE WHEN ? > 0 THEN 'Active' ELSE 'Sold Out' END "
                     "WHERE product_name = ?", (inv[0], inv[0], product_name))


def _audit(conn, actor: str, action: str, entity: str, entity_id: str, details: str) -> None:
    conn.execute("INSERT INTO audit_logs (actor, action, entity, entity_id, details, timestamp) VALUES (?,?,?,?,?,?)",
                 (actor, action, entity, entity_id, details, now_display()))


def _stock_history(conn, kind: str, product: str, qty: float, src_dst: str, reference: str) -> dict:
    rec = {"id": f"sh_{uuid.uuid4().hex[:6]}", "type": kind, "product_name": product, "quantity_kg": qty,
           "source_destination": src_dst, "reference": reference, "status": "Completed", "timestamp": now_display()}
    conn.execute("INSERT INTO stock_history (id, type, product_name, quantity_kg, source_destination, reference, "
                 "status, timestamp) VALUES (:id,:type,:product_name,:quantity_kg,:source_destination,:reference,"
                 ":status,:timestamp)", rec)
    return rec


# ---------------------------------------------------------------- orders
def place_order(listing_id: str, quantity_kg: float, buyer_name: str, buyer_id: str) -> dict:
    """Validate live stock, reserve it and create a CONFIRMED order in one transaction."""
    if quantity_kg <= 0:
        raise ServiceError("Quantity must be greater than zero.")
    with get_db(write=True) as conn:
        listing = row(conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)))
        if not listing:
            raise ServiceError(f"Listing {listing_id} not found.")
        if listing["status"] != "Active":
            raise ServiceError(f"{listing['product_name']} is not available right now.")
        if quantity_kg < (listing["min_order_kg"] or 0):
            raise ServiceError(f"Minimum order for {listing['product_name']} is {listing['min_order_kg']:g} kg.")
        inv = row(conn.execute("SELECT * FROM inventory WHERE name = ?", (listing["product_name"],)))
        available = inv["available_kg"] if inv else listing["available_kg"]
        if quantity_kg > available:
            raise ServiceError(f"Only {available:,.0f} kg of {listing['product_name']} is available.")

        if inv:
            conn.execute("UPDATE inventory SET available_kg = available_kg - ?, reserved_kg = reserved_kg + ?, "
                         "last_updated = ? WHERE id = ?", (quantity_kg, quantity_kg, now_display(), inv["id"]))
            _sync_listing(conn, listing["product_name"])
        else:
            conn.execute("UPDATE listings SET available_kg = available_kg - ? WHERE id = ?", (quantity_kg, listing_id))

        total = round(quantity_kg * listing["price_per_kg"], 2)
        order = {
            "id": f"ord_{uuid.uuid4().hex[:8]}", "order_number": _next_order_number(conn), "buyer_id": buyer_id,
            "buyer_name": buyer_name, "product_name": listing["product_name"], "species": listing["species"],
            "quantity_kg": quantity_kg, "price_per_kg": listing["price_per_kg"], "total_amount": total,
            "status": "CONFIRMED", "priority": "High" if quantity_kg >= 200 else "Normal",
            "farm_id": listing["farm_id"], "warehouse_id": inv["location_id"] if inv else None, "truck_id": None,
            "eta": "Pending dispatch", "payment_verified": 0, "quality_passed": 0,
            "created_at": now_display(), "updated_at": now_display(),
        }
        cols = ",".join(order)
        conn.execute(f"INSERT INTO orders ({cols}) VALUES ({','.join(':' + k for k in order)})", order)
        _audit(conn, buyer_name, "PLACE_ORDER", "order", order["id"],
               f"Purchased {quantity_kg}kg of {listing['product_name']} at ₹{listing['price_per_kg']}/kg "
               f"(Total: ₹{total:,.2f})")
    return order


def get_order(order_id: str) -> dict | None:
    with get_db() as conn:
        order = row(conn.execute("SELECT * FROM orders WHERE id = ? OR order_number = ?", (order_id, order_id)))
        if not order:
            return None
        order["logs"] = rows(conn.execute(
            "SELECT * FROM ai_activity_logs WHERE order_id IN (?, ?) ORDER BY id", (order["order_number"], order["id"])))
        order["inspection"] = row(conn.execute("SELECT * FROM quality_inspections WHERE order_id = ?", (order["id"],)))
        order["shipment"] = row(conn.execute("SELECT * FROM shipments WHERE order_id = ?", (order["id"],)))
    return order


def update_order(order_id: str, **fields) -> None:
    fields["updated_at"] = now_display()
    sets = ", ".join(f"{k} = ?" for k in fields)
    with get_db(write=True) as conn:
        conn.execute(f"UPDATE orders SET {sets} WHERE id = ?", (*fields.values(), order_id))


def dispatch_order_stock(conn, order: dict) -> None:
    """Move an order's reserved stock out of the warehouse when it leaves on a truck."""
    inv = row(conn.execute("SELECT * FROM inventory WHERE name = ?", (order["product_name"],)))
    q = order["quantity_kg"]
    if inv:
        conn.execute("UPDATE inventory SET reserved_kg = MAX(reserved_kg - ?, 0), total_kg = MAX(total_kg - ?, 0), "
                     "last_updated = ? WHERE id = ?", (q, q, now_display(), inv["id"]))
        conn.execute("UPDATE storage_locations SET current_stock_kg = MAX(current_stock_kg - ?, 0) WHERE id = ?",
                     (q, inv["location_id"]))
    _stock_history(conn, "Stock Out", order["product_name"], q, f"Order #{order['order_number']}",
                   f"ORD-{order['order_number']}")


# ---------------------------------------------------------------- warehouse
def harvest_intake(product_name: str, quantity_kg: float, farm_source: str, grade_size: str | None,
                   storage_location_id: str, notes: str | None = None) -> dict:
    """Stock In: receive a harvest into a storage location."""
    if quantity_kg <= 0:
        raise ServiceError("Quantity must be greater than zero.")
    with get_db(write=True) as conn:
        loc = row(conn.execute("SELECT * FROM storage_locations WHERE id = ?", (storage_location_id,)))
        if not loc:
            raise ServiceError(f"Storage location {storage_location_id} not found.")
        if loc["current_stock_kg"] + quantity_kg > loc["capacity_kg"] * 1.1:
            raise ServiceError(f"{loc['name']} cannot take {quantity_kg:,.0f} kg "
                               f"({loc['capacity_kg'] - loc['current_stock_kg']:,.0f} kg free).")
        inv = row(conn.execute("SELECT * FROM inventory WHERE name = ?", (product_name,)))
        if inv:
            conn.execute("UPDATE inventory SET total_kg = total_kg + ?, available_kg = available_kg + ?, "
                         "avg_grade_size = COALESCE(?, avg_grade_size), last_updated = ? WHERE id = ?",
                         (quantity_kg, quantity_kg, grade_size, now_display(), inv["id"]))
        else:
            code = f"PRD-{product_name[:2].upper()}-{uuid.uuid4().hex[:3].upper()}"
            conn.execute("INSERT INTO inventory (id, product_code, name, species, total_kg, available_kg, reserved_kg, "
                         "location_id, location_name, avg_grade_size, temp_c, image_url, last_updated) "
                         "VALUES (?,?,?,?,?,?,0,?,?,?,?,?,?)",
                         (f"inv_{uuid.uuid4().hex[:6]}", code, product_name, product_name, quantity_kg, quantity_kg,
                          loc["id"], loc["name"], grade_size, loc["temperature_c"],
                          "/static/assets/" + product_name.lower().replace(" ", "_") + ".jpg", now_display()))
        conn.execute("UPDATE storage_locations SET current_stock_kg = current_stock_kg + ? WHERE id = ?",
                     (quantity_kg, loc["id"]))
        _sync_listing(conn, product_name)
        n = conn.execute("SELECT COUNT(*) FROM stock_history").fetchone()[0] + 1
        from datetime import datetime
        reference = f"HVST-{datetime.now():%Y-%m%d}-{n:02d}"
        rec = _stock_history(conn, "Stock In", product_name, quantity_kg, farm_source, reference)
        _audit(conn, "Warehouse", "STOCK_IN", "inventory", product_name,
               f"Received {quantity_kg:g} kg from {farm_source} into {loc['name']}" + (f" ({notes})" if notes else ""))
    return {"reference": reference, "quantity_added": quantity_kg, "product_name": product_name,
            "storage_location": loc["name"], "history": rec}


def stock_out(product_name: str, quantity_kg: float, destination: str, reason: str | None = None) -> dict:
    """Manual Stock Out (local sale, wastage, transfer) from available stock."""
    if quantity_kg <= 0:
        raise ServiceError("Quantity must be greater than zero.")
    with get_db(write=True) as conn:
        inv = row(conn.execute("SELECT * FROM inventory WHERE name = ?", (product_name,)))
        if not inv:
            raise ServiceError(f"{product_name} is not in inventory.")
        if quantity_kg > inv["available_kg"]:
            raise ServiceError(f"Only {inv['available_kg']:,.0f} kg of {product_name} is available.")
        conn.execute("UPDATE inventory SET total_kg = total_kg - ?, available_kg = available_kg - ?, last_updated = ? "
                     "WHERE id = ?", (quantity_kg, quantity_kg, now_display(), inv["id"]))
        conn.execute("UPDATE storage_locations SET current_stock_kg = MAX(current_stock_kg - ?, 0) WHERE id = ?",
                     (quantity_kg, inv["location_id"]))
        _sync_listing(conn, product_name)
        n = conn.execute("SELECT COUNT(*) FROM stock_history").fetchone()[0] + 1
        from datetime import datetime
        reference = f"OUT-{datetime.now():%Y-%m%d}-{n:02d}"
        rec = _stock_history(conn, "Stock Out", product_name, quantity_kg, destination, reference)
        _audit(conn, "Warehouse", "STOCK_OUT", "inventory", product_name,
               f"Dispatched {quantity_kg:g} kg to {destination}" + (f" ({reason})" if reason else ""))
    return {"reference": reference, "quantity_removed": quantity_kg, "product_name": product_name, "history": rec}


# ---------------------------------------------------------------- dashboards
ACTIVE_STATES = ("CONFIRMED", "PENDING", "PAID", "QUALITY_CHECK", "READY", "PACKED", "IN_TRANSIT")


def overview() -> dict:
    with get_db() as conn:
        q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
        avail = q("SELECT COALESCE(SUM(available_kg),0) FROM inventory")
        total = q("SELECT COALESCE(SUM(total_kg),0) FROM inventory")
        reserved = q("SELECT COALESCE(SUM(reserved_kg),0) FROM inventory")
        marks = ",".join("?" for _ in ACTIVE_STATES)
        active = q(f"SELECT COUNT(*) FROM orders WHERE status IN ({marks})", *ACTIVE_STATES)
        revenue = q("SELECT COALESCE(SUM(total_amount),0) FROM orders")
        in_transit = q("SELECT COUNT(*) FROM shipments WHERE status = 'In Transit'")
        delivered = q("SELECT COUNT(*) FROM orders WHERE status IN ('DELIVERED','COMPLETED')")
        insp = q("SELECT COUNT(*) FROM quality_inspections")
        passed = q("SELECT COUNT(*) FROM quality_inspections WHERE result = 'PASS'")
        cap = q("SELECT COALESCE(SUM(capacity_kg),0) FROM storage_locations")
        stock = q("SELECT COALESCE(SUM(current_stock_kg),0) FROM storage_locations")
        kpis = {
            "available_quantity_kg": avail, "total_stock_kg": total, "reserved_kg": reserved,
            "active_orders": active, "total_revenue": revenue, "in_transit": in_transit, "delivered": delivered,
            "quality_pass_rate": round(100 * passed / insp, 1) if insp else 100.0,
            "storage_utilization_pct": round(100 * stock / cap, 1) if cap else 0,
            "farms": q("SELECT COUNT(*) FROM farms"), "listings": q("SELECT COUNT(*) FROM listings WHERE status='Active'"),
        }
        status_mix = rows(conn.execute("SELECT status, COUNT(*) AS count FROM orders GROUP BY status"))
        stock_by_product = rows(conn.execute(
            "SELECT name, total_kg, available_kg, reserved_kg FROM inventory ORDER BY total_kg DESC"))
        recent = rows(conn.execute("SELECT * FROM orders ORDER BY rowid DESC LIMIT 6"))
        logs = rows(conn.execute("SELECT * FROM ai_activity_logs ORDER BY id DESC LIMIT 10"))
        agents = rows(conn.execute("SELECT * FROM ai_agents"))
    return {"kpis": kpis, "status_mix": status_mix, "stock_by_product": stock_by_product,
            "recent_orders": recent, "recent_logs": logs, "agents": agents}

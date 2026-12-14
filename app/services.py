"""Business logic: orders, stock reservations, harvest intake, stock out, dispatch and delivery.

Rules every write follows:
* Inventory is the single source of truth for stock. A listing's `available_kg` is always
  copied from its inventory row (`_sync_listing`), so the Buyer site and the Ops console can
  never show different numbers.
* Each operation runs in one atomic transaction (see `db_session`), stock is checked and changed
  with a conditional UPDATE, and anything that fails rolls back completely.
* Stock moves through a clear life cycle:
    order placed  -> available  -> reserved           (place_order)
    truck leaves  -> reserved   -> out of warehouse    (dispatch_order_stock)
    manual remove -> available  -> out of warehouse    (record_stock_out)
    harvest       -> new stock  -> available           (record_harvest)
"""
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from app.database import db_session, read_session, rows_to_dicts


class ServiceError(ValueError):
    """A business-rule violation that should be shown to the user (HTTP 400)."""


class NotFoundError(ServiceError):
    """The thing the request refers to does not exist (HTTP 404)."""


KG_EPSILON = 1e-6


def _now_display() -> str:
    return datetime.now().strftime("%b %d, %Y %I:%M %p")


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _log_ts() -> str:
    return datetime.now().strftime("%b %d, %H:%M:%S")


def _kg(value: float) -> float:
    """Store weights with at most 2 decimals so repeated maths never drifts."""
    return round(float(value), 2)


def _generate_order_number(conn) -> str:
    rows = conn.execute("SELECT order_number FROM orders").fetchall()
    max_num = 200
    for r in rows:
        val = str(r["order_number"] or "")
        digits = "".join(ch for ch in val if ch.isdigit())
        if digits:
            max_num = max(max_num, int(digits))
    return f"AC{max_num + 1}"


def _sync_listing(conn, product_name: str) -> None:
    """Copy the live available stock from inventory onto the marketplace listing."""
    inv = conn.execute("SELECT available_kg FROM inventory WHERE name = ?", (product_name,)).fetchone()
    if inv is None:
        return
    conn.execute(
        "UPDATE listings SET available_kg = ?, "
        "status = CASE WHEN ? <= 0 THEN 'Sold Out' WHEN status = 'Sold Out' THEN 'Active' ELSE status END "
        "WHERE product_name = ?",
        (_kg(inv["available_kg"]), inv["available_kg"], product_name),
    )


def _audit(conn, actor: str, action: str, entity: str, entity_id: str, details: str) -> None:
    conn.execute(
        "INSERT INTO audit_logs (actor, action, entity, entity_id, details, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
        (actor, action, entity, entity_id, details, _now_display()),
    )


def _ai_log(conn, agent: str, order_id: Optional[str], message: str, level: str = "INFO") -> None:
    conn.execute(
        "INSERT INTO ai_activity_logs (agent_name, order_id, message, level, timestamp) VALUES (?, ?, ?, ?, ?)",
        (agent, order_id, message, level, _log_ts()),
    )


# ------------------------------------------------------------------ reads
def get_overview() -> Dict[str, Any]:
    with read_session() as conn:
        inv_totals = conn.execute(
            "SELECT COALESCE(SUM(total_kg),0) AS total_kg, COALESCE(SUM(available_kg),0) AS avail_kg, "
            "COALESCE(SUM(reserved_kg),0) AS res_kg FROM inventory"
        ).fetchone()
        active_orders = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE status NOT IN ('DELIVERED', 'COMPLETED', 'CANCELLED')"
        ).fetchone()[0]
        total_orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        revenue = conn.execute(
            "SELECT COALESCE(SUM(total_amount),0) FROM orders WHERE status != 'CANCELLED'"
        ).fetchone()[0]
        active_shipments = conn.execute("SELECT COUNT(*) FROM shipments WHERE status = 'In Transit'").fetchone()[0]
        avg_temp = conn.execute(
            "SELECT AVG(temp_c) FROM shipments WHERE status = 'In Transit' AND temp_c IS NOT NULL"
        ).fetchone()[0]
        agents = rows_to_dicts(conn.execute("SELECT * FROM ai_agents").fetchall())
        recent_logs = rows_to_dicts(conn.execute("SELECT * FROM ai_activity_logs ORDER BY id DESC LIMIT 12").fetchall())
        recent_orders = rows_to_dicts(conn.execute("SELECT * FROM orders ORDER BY rowid DESC LIMIT 8").fetchall())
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
            "cold_chain_temp_c": round(avg_temp, 1) if avg_temp is not None else -2.1,
        },
        "agents": agents,
        "recent_logs": recent_logs,
        "recent_orders": recent_orders,
        "storage_locations": storage,
    }


def get_marketplace() -> Dict[str, Any]:
    with read_session() as conn:
        # Join the live inventory row so the Buyer site shows each lot's real size and storage temperature.
        listings = rows_to_dicts(conn.execute(
            "SELECT l.*, i.total_kg AS lot_total_kg, i.reserved_kg AS lot_reserved_kg, i.temp_c AS storage_temp_c "
            "FROM listings l LEFT JOIN inventory i ON i.name = l.product_name ORDER BY l.id ASC").fetchall())
        prices = rows_to_dicts(conn.execute("SELECT * FROM market_prices").fetchall())
    return {"listings": listings, "market_prices": prices}


def get_inventory() -> Dict[str, Any]:
    with read_session() as conn:
        items = rows_to_dicts(conn.execute("SELECT * FROM inventory ORDER BY name ASC").fetchall())
        storage = rows_to_dicts(conn.execute("SELECT * FROM storage_locations").fetchall())
        history = rows_to_dicts(conn.execute("SELECT * FROM stock_history ORDER BY rowid DESC LIMIT 20").fetchall())
    return {"items": items, "storage_locations": storage, "stock_history": history}


def get_orders(buyer_id: Optional[str] = None, status: Optional[str] = None, limit: int = 200) -> Dict[str, Any]:
    sql, args = "SELECT * FROM orders WHERE 1=1", []
    if buyer_id:
        sql += " AND buyer_id = ?"
        args.append(buyer_id)
    if status:
        sql += " AND status = ?"
        args.append(status.upper())
    sql += " ORDER BY rowid DESC LIMIT ?"
    args.append(limit)
    with read_session() as conn:
        return {"orders": rows_to_dicts(conn.execute(sql, args).fetchall())}


def get_order_detail(order_id: str) -> Optional[Dict[str, Any]]:
    with read_session() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ? OR order_number = ?", (order_id, order_id)).fetchone()
        if not row:
            return None
        order = dict(row)
        order["logs"] = rows_to_dicts(conn.execute(
            "SELECT * FROM ai_activity_logs WHERE order_id = ? OR order_id = ? ORDER BY id DESC",
            (order["id"], order["order_number"]),
        ).fetchall())
        qc = conn.execute("SELECT * FROM quality_inspections WHERE order_id = ? LIMIT 1", (order["id"],)).fetchone()
        shipment = conn.execute("SELECT * FROM shipments WHERE order_id = ? LIMIT 1", (order["id"],)).fetchone()
        tracking = []
        if shipment:
            tracking = rows_to_dicts(conn.execute(
                "SELECT * FROM tracking_points WHERE shipment_id = ? ORDER BY id DESC LIMIT 15", (shipment["id"],)
            ).fetchall())
    order["quality_inspection"] = dict(qc) if qc else None
    order["shipment"] = dict(shipment) if shipment else None
    order["tracking_points"] = tracking
    return order


def get_farms() -> Dict[str, Any]:
    with read_session() as conn:
        farms = rows_to_dicts(conn.execute("SELECT * FROM farms").fetchall())
        ponds = rows_to_dicts(conn.execute("SELECT * FROM ponds").fetchall())
    for f in farms:
        f["ponds"] = [p for p in ponds if p["farm_id"] == f["id"]]
    return {"farms": farms, "ponds": ponds}


def get_shipments() -> Dict[str, Any]:
    with read_session() as conn:
        shipments = rows_to_dicts(conn.execute("SELECT * FROM shipments ORDER BY rowid DESC").fetchall())
        for s in shipments:
            s["tracking_points"] = rows_to_dicts(conn.execute(
                "SELECT * FROM tracking_points WHERE shipment_id = ? ORDER BY id DESC LIMIT 10", (s["id"],)
            ).fetchall())
    return {"shipments": shipments}


# ------------------------------------------------------------------ orders
def place_order(
    listing_id: str,
    quantity_kg: float,
    buyer_name: str = "Dubai Seafood LLC",
    buyer_id: str = "usr_buyer_dubai",
    priority: str = "High",
) -> Dict[str, Any]:
    """Validate the listing, reserve live stock and create a CONFIRMED order in one transaction."""
    quantity_kg = _kg(quantity_kg)
    if quantity_kg <= 0:
        raise ServiceError("Quantity must be greater than zero.")

    with db_session() as conn:
        listing = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
        if not listing:
            raise NotFoundError(f"Listing '{listing_id}' not found.")
        product = listing["product_name"]
        if (listing["status"] or "Active") != "Active":
            raise ServiceError(f"{product} is not available for ordering right now.")
        min_kg = listing["min_order_kg"] or 0
        if quantity_kg < min_kg:
            raise ServiceError(f"Minimum order for {product} is {min_kg:g} kg.")

        inv = conn.execute("SELECT * FROM inventory WHERE name = ?", (product,)).fetchone()
        if inv is None:
            raise ServiceError(f"{product} has no stock record in the warehouse.")
        # Conditional update: only succeeds if the stock is still there at this exact moment.
        cur = conn.execute(
            "UPDATE inventory SET available_kg = ROUND(available_kg - ?, 2), reserved_kg = ROUND(reserved_kg + ?, 2), "
            "last_updated = ? WHERE id = ? AND available_kg >= ? - ?",
            (quantity_kg, quantity_kg, _now_display(), inv["id"], quantity_kg, KG_EPSILON),
        )
        if cur.rowcount != 1:
            raise ServiceError(
                f"Insufficient stock for {product}: requested {quantity_kg:g} kg, available {inv['available_kg']:g} kg."
            )
        _sync_listing(conn, product)

        order_id = f"ord_{uuid.uuid4().hex[:8]}"
        order_number = _generate_order_number(conn)
        price_per_kg = float(listing["price_per_kg"])
        total_amount = round(price_per_kg * quantity_kg, 2)
        now_iso = _now_iso()
        conn.execute(
            """INSERT INTO orders
               (id, order_number, buyer_id, buyer_name, product_name, species, quantity_kg, price_per_kg, total_amount,
                status, priority, farm_id, warehouse_id, truck_id, eta, payment_verified, quality_passed, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONFIRMED', ?, ?, ?, NULL, 'Pending Dispatch', 0, 0, ?, ?)""",
            (order_id, order_number, buyer_id, buyer_name, product, listing["species"], quantity_kg, price_per_kg,
             total_amount, priority, listing["farm_id"], inv["location_id"] or "loc_main_cold", now_iso, now_iso),
        )
        conn.execute(
            """INSERT INTO stock_history (id, type, product_name, quantity_kg, source_destination, reference, status, timestamp)
               VALUES (?, 'Stock Out', ?, ?, ?, ?, 'Reserved', ?)""",
            (f"sh_{uuid.uuid4().hex[:8]}", product, quantity_kg, f"Order #{order_number} ({buyer_name})",
             f"ORD-{order_number}", _now_display()),
        )
        _audit(conn, buyer_name, "PLACE_ORDER", "order", order_id,
               f"Purchased {quantity_kg:g}kg of {product} at ₹{price_per_kg:g}/kg (Total: ₹{total_amount:,.2f})")
        _ai_log(conn, "Order Intake Orchestrator", order_id,
                f"Order #{order_number} created by {buyer_name} ({quantity_kg:,.0f} kg {product}). Triggering 7-agent pipeline.")
        return dict(conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())


def advance_order(order_id: str, from_status: str, to_status: str, **fields) -> bool:
    """Move an order forward only if it is still in the expected state (safe against double processing)."""
    fields["status"] = to_status
    fields["updated_at"] = _now_iso()
    sets = ", ".join(f"{k} = ?" for k in fields)
    with db_session() as conn:
        cur = conn.execute(f"UPDATE orders SET {sets} WHERE id = ? AND status = ?",
                           (*fields.values(), order_id, from_status))
        return cur.rowcount == 1


def dispatch_order_stock(conn, order: Dict[str, Any]) -> None:
    """When the truck leaves, the order's reserved stock physically leaves the warehouse."""
    q = _kg(order["quantity_kg"])
    inv = conn.execute("SELECT * FROM inventory WHERE name = ?", (order["product_name"],)).fetchone()
    if inv:
        conn.execute(
            "UPDATE inventory SET reserved_kg = ROUND(MAX(reserved_kg - ?, 0), 2), "
            "total_kg = ROUND(MAX(total_kg - ?, 0), 2), last_updated = ? WHERE id = ?",
            (q, q, _now_display(), inv["id"]),
        )
        conn.execute(
            "UPDATE storage_locations SET current_stock_kg = ROUND(MAX(current_stock_kg - ?, 0), 2) WHERE id = ?",
            (q, inv["location_id"]),
        )
    conn.execute(
        "UPDATE stock_history SET status = 'Completed', timestamp = ? WHERE reference = ? AND status = 'Reserved'",
        (_now_display(), f"ORD-{order['order_number']}"),
    )


# ------------------------------------------------------------------ warehouse
def record_harvest(
    product_name: str,
    quantity_kg: float,
    farm_source: str = "Farm - Kakinada",
    grade_size: Optional[str] = None,
    storage_location_id: str = "loc_main_cold",
    notes: str = "",
) -> Dict[str, Any]:
    """Stock In: receive a harvest into a storage location."""
    quantity_kg = _kg(quantity_kg)
    if quantity_kg <= 0:
        raise ServiceError("Harvest quantity must be greater than zero.")

    now_disp = _now_display()
    ref = f"HVST-{datetime.now().strftime('%Y-%m%d-%H%M%S')}-{uuid.uuid4().hex[:3].upper()}"

    with db_session() as conn:
        loc = conn.execute("SELECT * FROM storage_locations WHERE id = ?", (storage_location_id,)).fetchone()
        if not loc:
            raise NotFoundError(f"Storage location '{storage_location_id}' not found.")
        free = loc["capacity_kg"] - loc["current_stock_kg"]
        if quantity_kg > free + KG_EPSILON:
            raise ServiceError(
                f"{loc['name']} only has room for {max(free, 0):,.0f} kg more (capacity {loc['capacity_kg']:,.0f} kg)."
            )

        inv = conn.execute("SELECT * FROM inventory WHERE name = ?", (product_name,)).fetchone()
        if inv:
            # Keep the product's recorded grade: the Ops form always sends the same default grade value.
            conn.execute(
                "UPDATE inventory SET total_kg = ROUND(total_kg + ?, 2), available_kg = ROUND(available_kg + ?, 2), "
                "last_updated = ? WHERE id = ?",
                (quantity_kg, quantity_kg, now_disp, inv["id"]),
            )
        else:
            image = "/static/assets/" + product_name.lower().replace(" ", "_") + ".jpg"
            conn.execute(
                """INSERT INTO inventory (id, product_code, name, species, total_kg, available_kg, reserved_kg, location_id,
                   location_name, avg_grade_size, temp_c, image_url, last_updated)
                   VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)""",
                (f"inv_{uuid.uuid4().hex[:6]}", f"PRD-{uuid.uuid4().hex[:4].upper()}", product_name, product_name,
                 quantity_kg, quantity_kg, loc["id"], loc["name"], grade_size or "Ungraded", loc["temperature_c"],
                 image, now_disp),
            )

        conn.execute(
            "UPDATE storage_locations SET current_stock_kg = ROUND(current_stock_kg + ?, 2) WHERE id = ?",
            (quantity_kg, loc["id"]),
        )
        _sync_listing(conn, product_name)
        conn.execute(
            """INSERT INTO stock_history (id, type, product_name, quantity_kg, source_destination, reference, status, timestamp)
               VALUES (?, 'Stock In', ?, ?, ?, ?, 'Completed', ?)""",
            (f"sh_{uuid.uuid4().hex[:8]}", product_name, quantity_kg, farm_source, ref, now_disp),
        )
        _ai_log(conn, "Farm Inventory Agent", None,
                f"Stock In: +{quantity_kg:,.0f} kg {product_name} from {farm_source} ({ref}). {notes or ''}".strip(),
                "SUCCESS")
        _audit(conn, "Warehouse Manager", "STOCK_IN", "inventory", ref,
               f"Added {quantity_kg:g} kg {product_name} from {farm_source} into {loc['name']}")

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
    """Manual Stock Out (local sale, transfer, wastage) from AVAILABLE stock only; reserved stock is protected."""
    quantity_kg = _kg(quantity_kg)
    if quantity_kg <= 0:
        raise ServiceError("Quantity must be greater than zero.")

    now_disp = _now_display()
    ref = f"DISP-{datetime.now().strftime('%Y-%m%d-%H%M%S')}-{uuid.uuid4().hex[:3].upper()}"

    with db_session() as conn:
        inv = conn.execute("SELECT * FROM inventory WHERE name = ?", (product_name,)).fetchone()
        if not inv:
            raise NotFoundError(f"{product_name} is not in inventory.")
        cur = conn.execute(
            "UPDATE inventory SET total_kg = ROUND(total_kg - ?, 2), available_kg = ROUND(available_kg - ?, 2), "
            "last_updated = ? WHERE id = ? AND available_kg >= ? - ?",
            (quantity_kg, quantity_kg, now_disp, inv["id"], quantity_kg, KG_EPSILON),
        )
        if cur.rowcount != 1:
            raise ServiceError(
                f"Insufficient available stock for {product_name} (avail: {inv['available_kg']:g} kg; "
                f"{inv['reserved_kg']:g} kg is reserved for buyer orders)."
            )
        conn.execute(
            "UPDATE storage_locations SET current_stock_kg = ROUND(MAX(current_stock_kg - ?, 0), 2) WHERE id = ?",
            (quantity_kg, inv["location_id"]),
        )
        _sync_listing(conn, product_name)
        conn.execute(
            """INSERT INTO stock_history (id, type, product_name, quantity_kg, source_destination, reference, status, timestamp)
               VALUES (?, 'Stock Out', ?, ?, ?, ?, 'Completed', ?)""",
            (f"sh_{uuid.uuid4().hex[:8]}", product_name, quantity_kg, destination, ref, now_disp),
        )
        _ai_log(conn, "Farm Inventory Agent", None,
                f"Stock Out: -{quantity_kg:,.0f} kg {product_name} to {destination} ({ref}). {notes or ''}".strip())
        _audit(conn, "Warehouse Manager", "STOCK_OUT", "inventory", ref,
               f"Removed {quantity_kg:g} kg {product_name} to {destination}")

    return {
        "reference": ref,
        "product_name": product_name,
        "quantity_removed": quantity_kg,
        "destination": destination,
        "timestamp": now_disp,
    }


# ------------------------------------------------------------------ maintenance
def reconcile_listings() -> None:
    """At startup, make every listing show exactly the stock its inventory row holds."""
    with db_session() as conn:
        for r in conn.execute("SELECT DISTINCT product_name FROM listings").fetchall():
            _sync_listing(conn, r["product_name"])


def prune_tracking_points(keep_per_shipment: int = 300) -> int:
    """GPS history grows every few seconds; keep only the newest points per shipment."""
    with db_session() as conn:
        cur = conn.execute(
            """DELETE FROM tracking_points WHERE id IN (
                   SELECT id FROM (
                       SELECT id, ROW_NUMBER() OVER (PARTITION BY shipment_id ORDER BY id DESC) AS rn
                       FROM tracking_points
                   ) WHERE rn > ?)""",
            (keep_per_shipment,),
        )
        return cur.rowcount

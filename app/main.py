"""Aqua Bandhu AI: FastAPI routes, WebSocket endpoint and GPS telemetry simulator."""
import asyncio
import os
import random
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import ai_engine, services
from .database import BASE_DIR, get_db, init_db, now_display, row, rows
from .event_bus import bus

TELEMETRY_INTERVAL_S = float(os.environ.get("AQUA_TELEMETRY_INTERVAL", "3"))
SIM_KM_PER_TICK = float(os.environ.get("AQUA_SIM_KM_PER_TICK", "6"))

KNOWN_PLACES = {
    "Chennai Cold Terminal": (13.0827, 80.2707),
    "Customer Delivery Hub": ai_engine.DEFAULT_DESTINATION[1:],
    ai_engine.DEFAULT_DESTINATION[0]: ai_engine.DEFAULT_DESTINATION[1:],
    **{name: (lat, lng) for name, lat, lng in ai_engine.DESTINATIONS.values()},
}
TOWNS = [("Visakhapatnam", 17.6868, 83.2185), ("Anakapalli", 17.6913, 83.0039), ("Tuni", 17.3590, 82.5460),
         ("Kakinada Junction", 17.0700, 82.1400), ("Rajahmundry Bypass", 17.0005, 81.8040),
         ("Eluru", 16.7107, 81.0952), ("Vijayawada NH-16", 16.5062, 80.6480), ("Guntur", 16.3067, 80.4365),
         ("Chilakaluripet", 16.0890, 80.1670), ("Ongole Toll Plaza", 15.5057, 80.0499),
         ("Kavali Junction", 14.9130, 79.9930), ("Nellore Ring Road", 14.4426, 79.9865),
         ("Naidupeta", 13.9040, 79.8960), ("Gummidipoondi Checkpost", 13.4070, 80.1100), ("Chennai", 13.0827, 80.2707),
         ("Krishnapatnam Port", 14.2510, 80.1240), ("Kodad", 16.9980, 79.9650), ("Suryapet", 17.1400, 79.6200),
         ("Hyderabad", 17.3850, 78.4867)]


def _place_name(lat: float, lng: float) -> str:
    name, tlat, tlng = min(TOWNS, key=lambda t: ai_engine._haversine_km(lat, lng, t[1], t[2]))
    d = ai_engine._haversine_km(lat, lng, tlat, tlng)
    return name if d < 8 else f"NH-16, {d:.0f} km from {name}"


async def telemetry_simulator() -> None:
    """Moves every in-transit truck toward its destination and streams GPS + reefer temperature."""
    while True:
        await asyncio.sleep(TELEMETRY_INTERVAL_S)
        try:
            await _telemetry_tick()
        except Exception as exc:  # pragma: no cover - keep simulator alive
            print("telemetry error:", exc)


async def _telemetry_tick() -> None:
    with get_db() as conn:
        active = rows(conn.execute("SELECT * FROM shipments WHERE status = 'In Transit'"))
    for s in active:
        dest = KNOWN_PLACES.get(s["destination"])
        if not dest or s["current_lat"] is None:
            continue
        lat, lng, remaining, delivered = ai_engine.advance_along(s["current_lat"], s["current_lng"], dest,
                                                                SIM_KM_PER_TICK)
        temp = round(max(-3.2, min(-1.4, (s["temp_c"] or -2.3) + random.uniform(-0.15, 0.15))), 1)
        speed = round(random.uniform(48, 68), 1)
        stamp = datetime.now().strftime("%b %d %I:%M %p")
        with get_db(write=True) as conn:
            conn.execute("UPDATE shipments SET current_lat = ?, current_lng = ?, temp_c = ? WHERE id = ?",
                         (lat, lng, temp, s["id"]))
            conn.execute("INSERT INTO tracking_points (shipment_id, lat, lng, speed_kmh, temp_c, location_name, "
                         "timestamp) VALUES (?,?,?,?,?,?,?)",
                         (s["id"], lat, lng, 0 if delivered else speed, temp,
                          s["destination"] if delivered else _place_name(lat, lng), stamp))
            if delivered:
                conn.execute("UPDATE shipments SET status = 'Delivered', delivered_at = ? WHERE id = ?",
                             (now_display(), s["id"]))
                conn.execute("UPDATE orders SET status = 'DELIVERED', eta = 'Delivered', updated_at = ? WHERE id = ?",
                             (now_display(), s["order_id"]))
            order = row(conn.execute("SELECT order_number FROM orders WHERE id = ?", (s["order_id"],)))
        payload = {"shipment_id": s["id"], "order_id": s["order_id"], "truck_number": s["truck_number"],
                   "lat": lat, "lng": lng, "temp_c": temp, "speed_kmh": speed,
                   "remaining_km": remaining,
                   "status": "Delivered" if delivered else "In Transit",
                   "route": [] if delivered else ai_engine.route_for(lat, lng, dest)}
        await bus.publish("telemetry", payload)
        if delivered:
            num = order["order_number"] if order else None
            await ai_engine.log("Logistics Agent", num, f"Truck {s['truck_number']} reached {s['destination']}. "
                                                        f"Order #{num} DELIVERED at {temp}°C.", "SUCCESS")
            await bus.publish("order_update", services.get_order(s["order_id"]) or {})


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    task = asyncio.create_task(telemetry_simulator())
    yield
    task.cancel()


app = FastAPI(title="Aqua Bandhu AI", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")


@app.exception_handler(services.ServiceError)
async def service_error_handler(_, exc: services.ServiceError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


# ------------------------------------------------------------------ models
class OrderIn(BaseModel):
    listing_id: str
    quantity_kg: float = Field(gt=0)
    buyer_name: str = Field(min_length=1)
    buyer_id: str = "usr_guest"


class HarvestIn(BaseModel):
    product_name: str = Field(min_length=1)
    quantity_kg: float = Field(gt=0)
    farm_source: str = Field(min_length=1)
    grade_size: str | None = None
    storage_location_id: str
    notes: str | None = None


class StockOutIn(BaseModel):
    product_name: str
    quantity_kg: float = Field(gt=0)
    destination: str = Field(min_length=1)
    reason: str | None = None


# ------------------------------------------------------------------ pages
@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(os.path.join(BASE_DIR, "templates", "index.html"))


@app.get("/api/v1/health")
async def health():
    return {"status": "ok", "ws_clients": bus.client_count, "time": now_display()}


# ------------------------------------------------------------------ dashboards
@app.get("/api/v1/overview")
async def overview():
    return services.overview()


@app.get("/api/v1/marketplace")
async def marketplace():
    with get_db() as conn:
        listings = rows(conn.execute(
            "SELECT l.*, i.temp_c, i.reserved_kg, i.location_name AS storage_name, m.change_7d, m.trend "
            "FROM listings l LEFT JOIN inventory i ON i.name = l.product_name "
            "LEFT JOIN market_prices m ON m.species = l.product_name ORDER BY l.id"))
    return {"listings": listings}


# ------------------------------------------------------------------ orders
@app.post("/api/v1/orders", status_code=201)
async def create_order(body: OrderIn):
    order = services.place_order(body.listing_id, body.quantity_kg, body.buyer_name, body.buyer_id)
    await bus.publish("order_created", order)
    await bus.publish("inventory_update", {})
    asyncio.create_task(ai_engine.run_pipeline(order["id"]))
    return {"order": order, "message": f"Order #{order['order_number']} placed. AI agents are processing it."}


@app.get("/api/v1/orders")
async def list_orders(buyer_id: str | None = None, status: str | None = None):
    sql, args = "SELECT * FROM orders WHERE 1=1", []
    if buyer_id:
        sql += " AND buyer_id = ?"
        args.append(buyer_id)
    if status:
        sql += " AND status = ?"
        args.append(status)
    with get_db() as conn:
        orders = rows(conn.execute(sql + " ORDER BY rowid DESC", args))
    pending = set(ai_engine.pending_approvals())
    for o in orders:
        o["needs_approval"] = o["id"] in pending
    return {"orders": orders}


@app.get("/api/v1/orders/{order_id}")
async def get_order(order_id: str):
    order = services.get_order(order_id)
    if not order:
        raise HTTPException(404, "Order not found")
    order["needs_approval"] = order["id"] in ai_engine.pending_approvals()
    return {"order": order}


@app.post("/api/v1/orders/{order_id}/approve")
async def approve_order(order_id: str):
    if not ai_engine.approve(order_id):
        raise HTTPException(409, "This order is not waiting for approval.")
    return {"approved": True}


@app.post("/api/v1/orders/{order_id}/process")
async def process_order(order_id: str):
    """Run the AI pipeline on an order that has not been dispatched yet (e.g. seeded orders)."""
    order = services.get_order(order_id)
    if not order:
        raise HTTPException(404, "Order not found")
    if order["status"] in ("IN_TRANSIT", "DELIVERED", "COMPLETED") or order["shipment"]:
        raise HTTPException(409, f"Order #{order['order_number']} is already {order['status']}.")
    asyncio.create_task(ai_engine.run_pipeline(order["id"]))
    return {"started": True}


# ------------------------------------------------------------------ warehouse
@app.get("/api/v1/inventory")
async def inventory():
    with get_db() as conn:
        items = rows(conn.execute("SELECT * FROM inventory ORDER BY total_kg DESC"))
        locations = rows(conn.execute("SELECT * FROM storage_locations"))
        history = rows(conn.execute("SELECT * FROM stock_history ORDER BY rowid DESC LIMIT 40"))
    return {"items": items, "locations": locations, "history": history}


@app.post("/api/v1/inventory/harvest", status_code=201)
async def harvest(body: HarvestIn):
    result = services.harvest_intake(body.product_name, body.quantity_kg, body.farm_source, body.grade_size,
                                     body.storage_location_id, body.notes)
    await ai_engine.log("Farm Inventory Agent", None, f"Stock In {result['reference']}: +{body.quantity_kg:g} kg "
                                                      f"{body.product_name} from {body.farm_source}.", "SUCCESS")
    await bus.publish("inventory_update", result)
    return {"result": result}


@app.post("/api/v1/inventory/stock-out", status_code=201)
async def manual_stock_out(body: StockOutIn):
    result = services.stock_out(body.product_name, body.quantity_kg, body.destination, body.reason)
    await ai_engine.log("Farm Inventory Agent", None, f"Stock Out {result['reference']}: -{body.quantity_kg:g} kg "
                                                      f"{body.product_name} to {body.destination}.")
    await bus.publish("inventory_update", result)
    return {"result": result}


# ------------------------------------------------------------------ farms / quality / logistics
@app.get("/api/v1/farms")
async def farms():
    with get_db() as conn:
        farm_list = rows(conn.execute("SELECT * FROM farms"))
        ponds = rows(conn.execute("SELECT * FROM ponds"))
    for f in farm_list:
        f["ponds"] = [p for p in ponds if p["farm_id"] == f["id"]]
    return {"farms": farm_list}


@app.get("/api/v1/quality")
async def quality():
    with get_db() as conn:
        items = rows(conn.execute("SELECT q.*, o.order_number, o.product_name, o.quantity_kg FROM quality_inspections q "
                                  "LEFT JOIN orders o ON o.id = q.order_id ORDER BY q.inspected_at DESC"))
    return {"inspections": items}


def _decorate(s: dict) -> None:
    d = KNOWN_PLACES.get(s["destination"])
    s["dest_lat"], s["dest_lng"] = d if d else (None, None)
    s["route"] = (ai_engine.route_for(s["current_lat"], s["current_lng"], d)
                  if d and s["status"] == "In Transit" and s["current_lat"] is not None else [])


@app.get("/api/v1/shipments")
async def shipments():
    with get_db() as conn:
        items = rows(conn.execute("SELECT s.*, o.order_number, o.buyer_name, o.product_name, o.quantity_kg "
                                  "FROM shipments s LEFT JOIN orders o ON o.id = s.order_id ORDER BY s.rowid DESC"))
    for s in items:
        _decorate(s)
    return {"shipments": items}


@app.get("/api/v1/shipments/{shipment_id}/track")
async def track(shipment_id: str):
    with get_db() as conn:
        s = row(conn.execute("SELECT * FROM shipments WHERE id = ? OR order_id = ?", (shipment_id, shipment_id)))
        if not s:
            raise HTTPException(404, "Shipment not found")
        points = rows(conn.execute("SELECT * FROM tracking_points WHERE shipment_id = ? ORDER BY id", (s["id"],)))
    _decorate(s)
    return {"shipment": s, "points": points}


# ------------------------------------------------------------------ market / AI / audit
@app.get("/api/v1/market-prices")
async def market_prices():
    with get_db() as conn:
        return {"prices": rows(conn.execute("SELECT * FROM market_prices"))}


@app.get("/api/v1/procurement")
async def procurement():
    with get_db() as conn:
        return {"requests": rows(conn.execute("SELECT * FROM procurement_requests ORDER BY created_at DESC"))}


@app.get("/api/v1/agents")
async def agents():
    with get_db() as conn:
        return {"agents": rows(conn.execute("SELECT * FROM ai_agents")), "pending_approvals": ai_engine.pending_approvals()}


@app.get("/api/v1/ai/logs")
async def ai_logs(limit: int = 60):
    with get_db() as conn:
        return {"logs": rows(conn.execute("SELECT * FROM ai_activity_logs ORDER BY id DESC LIMIT ?", (limit,)))}


@app.get("/api/v1/audit")
async def audit():
    with get_db() as conn:
        return {"logs": rows(conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 100"))}


@app.get("/api/v1/users")
async def users():
    with get_db() as conn:
        return {"users": rows(conn.execute("SELECT id, name, role, organization FROM users"))}


# ------------------------------------------------------------------ websocket
@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await bus.connect(ws)
    try:
        await ws.send_json({"event": "hello", "data": {"clients": bus.client_count}})
        while True:
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_json({"event": "pong", "data": {}})
    except WebSocketDisconnect:
        pass
    finally:
        await bus.disconnect(ws)

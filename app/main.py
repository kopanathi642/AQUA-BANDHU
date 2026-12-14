import asyncio
import logging
import os
import random
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Deque, Dict, Literal, Optional, Tuple

from fastapi import FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from app import ai_engine, negotiation, optimizer, orchestrator, services, twin
from app.database import check_db, db_session, init_db, read_session, rows_to_dicts
from app.event_bus import event_bus
from app.seed_data import ensure_agents, seed_if_empty

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(BASE_DIR, "static")
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")

# ---------- Configuration (environment variables) ----------
LOG_LEVEL = os.environ.get("AQUA_LOG_LEVEL", "INFO").upper()
CORS_ORIGINS = [o.strip() for o in os.environ.get("AQUA_CORS_ORIGINS", "").split(",") if o.strip()]
GPS_INTERVAL_S = float(os.environ.get("AQUA_GPS_INTERVAL", "6"))
# Simulated minutes of driving per real second (60 = a 380 km trip takes about 7 minutes).
SIM_TIME_SCALE = float(os.environ.get("AQUA_SIM_TIME_SCALE", "60"))
WRITE_RATE_LIMIT = int(os.environ.get("AQUA_WRITE_RATE_LIMIT", "60"))  # POSTs per minute per client IP
MAX_ORDER_KG = float(os.environ.get("AQUA_MAX_ORDER_KG", "100000"))

logging.basicConfig(level=LOG_LEVEL, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("aquabandhu")

os.makedirs(os.path.join(STATIC_DIR, "assets"), exist_ok=True)


# ---------- GPS / cold-chain telemetry ----------
TOWNS = [("Visakhapatnam", 17.6868, 83.2185), ("Tuni", 17.3590, 82.5460), ("Rajahmundry", 17.0005, 81.8040),
         ("Eluru", 16.7107, 81.0952), ("Vijayawada", 16.5062, 80.6480), ("Guntur", 16.3067, 80.4365),
         ("Ongole", 15.5057, 80.0499), ("Kavali", 14.9130, 79.9930), ("Nellore", 14.4426, 79.9865),
         ("Naidupeta", 13.9040, 79.8960), ("Gummidipoondi", 13.4070, 80.1100), ("Chennai", 13.0827, 80.2707)]


def _place_name(lat: float, lng: float) -> str:
    name, tlat, tlng = min(TOWNS, key=lambda t: ai_engine.haversine_km(lat, lng, t[1], t[2]))
    d = ai_engine.haversine_km(lat, lng, tlat, tlng)
    return f"NH-16 · {name}" if d < 8 else f"NH-16 Cold Corridor · {d:.0f} km from {name}"


def _telemetry_tick() -> Tuple[list, list]:
    """Move every in-transit truck along NH-16 toward its destination; deliver it on arrival."""
    updates, delivered = [], []
    now_str = datetime.now().strftime("%b %d %H:%M:%S")
    with db_session() as conn:
        active = conn.execute(
            "SELECT s.*, o.order_number FROM shipments s LEFT JOIN orders o ON o.id = s.order_id "
            "WHERE s.status = 'In Transit'"
        ).fetchall()
        for row in active:
            speed = round(random.uniform(48.0, 68.0), 1)
            temp = round(max(-3.0, min(-1.5, (row["temp_c"] or -2.2) + random.uniform(-0.1, 0.1))), 1)
            lat, lng = row["current_lat"], row["current_lng"]
            dest = ai_engine.PLACES.get(row["destination"])
            arrived = False
            if dest and lat is not None and lng is not None:
                km = speed * GPS_INTERVAL_S * SIM_TIME_SCALE / 3600.0
                lat, lng, _remaining, arrived = ai_engine.advance_along(lat, lng, dest, km)
            location = row["destination"] if arrived else (_place_name(lat, lng) if lat is not None else "In transit")
            conn.execute("UPDATE shipments SET current_lat = ?, current_lng = ?, temp_c = ? WHERE id = ?",
                         (lat, lng, temp, row["id"]))
            conn.execute(
                "INSERT INTO tracking_points (shipment_id, lat, lng, speed_kmh, temp_c, location_name, timestamp) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (row["id"], lat, lng, 0 if arrived else speed, temp, location, now_str),
            )
            if arrived:
                stamp = datetime.now().strftime("%b %d, %Y %I:%M %p")
                conn.execute("UPDATE shipments SET status = 'Delivered', delivered_at = ? WHERE id = ?",
                             (stamp, row["id"]))
                conn.execute("UPDATE orders SET status = 'DELIVERED', eta = 'Delivered', updated_at = ? "
                             "WHERE id = ? AND status = 'IN_TRANSIT'",
                             (datetime.now().strftime("%Y-%m-%d %H:%M"), row["order_id"]))
                conn.execute(
                    "INSERT INTO ai_activity_logs (agent_name, order_id, message, level, timestamp) VALUES (?, ?, ?, 'SUCCESS', ?)",
                    ("Logistics Dispatch Agent", row["order_id"],
                     f"{row['truck_number']} reached {row['destination']}. Order #{row['order_number']} delivered at {temp}°C.",
                     datetime.now().strftime("%b %d, %H:%M:%S")),
                )
                delivered.append({"order_id": row["order_id"], "order_number": row["order_number"],
                                  "status": "DELIVERED", "truck_id": row["truck_number"]})
            updates.append({"shipment_id": row["id"], "truck_number": row["truck_number"], "lat": lat, "lng": lng,
                            "temp_c": temp, "speed_kmh": 0 if arrived else speed, "timestamp": now_str})
    return updates, delivered


async def gps_telemetry_simulator() -> None:
    ticks = 0
    while True:
        await asyncio.sleep(GPS_INTERVAL_S)
        try:
            updates, delivered = await run_in_threadpool(_telemetry_tick)
            if updates:
                await event_bus.broadcast("gps_update", {"shipments": updates})
            for d in delivered:
                await event_bus.broadcast("order_updated", d)
            if delivered:
                await event_bus.broadcast("refresh_all", {"reason": "delivered"})
            ticks += 1
            if ticks % 50 == 0:
                removed = await run_in_threadpool(services.prune_tracking_points)
                if removed:
                    log.info("Pruned %d old GPS points", removed)
        except asyncio.CancelledError:
            break
        except Exception:
            log.exception("GPS telemetry tick failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed_if_empty()
    ensure_agents()
    services.reconcile_listings()
    removed = services.prune_tracking_points()
    resumed = ai_engine.resume_pending_pipelines()
    supplies = orchestrator.resume_deliveries()
    log.info("Aqua Bandhu started (pruned %d GPS points, resumed %d order pipelines, %d supply deliveries)",
             removed, resumed, supplies)
    background = [asyncio.create_task(gps_telemetry_simulator()), asyncio.create_task(orchestrator.planner_loop())]
    try:
        yield
    finally:
        for task in background:
            task.cancel()
        for task in background:
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Aqua Bandhu AI — Seafood Supply Chain Platform", version="1.1.0", lifespan=lifespan)

# Same-origin by default (both websites are served by this app). Allow other front-ends explicitly
# with AQUA_CORS_ORIGINS="https://a.example,https://b.example".
if CORS_ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_credentials=False,
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type", "Idempotency-Key"])

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ---------- Middleware: security headers, rate limiting, request log ----------
_hits: Dict[str, Deque[float]] = defaultdict(deque)


@app.middleware("http")
async def harden(request: Request, call_next):
    if request.method == "POST" and WRITE_RATE_LIMIT > 0:
        ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        q = _hits[ip]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= WRITE_RATE_LIMIT:
            return JSONResponse(status_code=429, content={"detail": "Too many requests. Please wait a minute and try again."},
                                headers={"Retry-After": "60"})
        q.append(now)
    started = time.perf_counter()
    response: Response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
        log.debug("%s %s -> %s (%.0f ms)", request.method, request.url.path, response.status_code,
                  (time.perf_counter() - started) * 1000)
    return response


# ---------- Errors: always JSON with a readable "detail" string (the UI shows it in toasts) ----------
@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    labels = {"quantity_kg": "Quantity (kg)", "buyer_name": "Buyer name", "listing_id": "Product",
              "product_name": "Seafood item", "farm_source": "Farm", "destination": "Destination",
              "storage_location_id": "Storage location", "priority": "Priority", "days": "Days",
              "demand_multiplier": "Demand", "lead_time_days": "Supply time (days)",
              "supplier_price_change_pct": "Supplier price change (%)", "trucks": "Trucks"}
    parts = []
    for e in exc.errors():
        field = ".".join(str(x) for x in e.get("loc", []) if x not in ("body", "query", "path", "header"))
        field = labels.get(field, field)
        parts.append(f"{field}: {e.get('msg')}" if field else e.get("msg", "Invalid value"))
    return JSONResponse(status_code=422, content={"detail": "; ".join(parts) or "Invalid request."})


@app.exception_handler(services.NotFoundError)
async def not_found_error(_: Request, exc: services.NotFoundError):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(services.ServiceError)
async def service_error(_: Request, exc: services.ServiceError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Something went wrong on our side. Please try again."})


# ---------- Request schemas ----------
def _clean(v: Optional[str]) -> Optional[str]:
    return " ".join(v.split()) if isinstance(v, str) else v


class OrderCreateRequest(BaseModel):
    listing_id: str = Field(..., min_length=1, max_length=64)
    quantity_kg: float = Field(..., gt=0, le=MAX_ORDER_KG)
    buyer_name: str = Field("Dubai Seafood LLC", min_length=2, max_length=120)
    buyer_id: str = Field("usr_buyer_dubai", min_length=1, max_length=64)
    priority: Literal["Low", "Normal", "High", "Urgent"] = "High"

    _strip = field_validator("listing_id", "buyer_name", "buyer_id", mode="before")(_clean)


class HarvestRequest(BaseModel):
    product_name: str = Field(..., min_length=2, max_length=80)
    quantity_kg: float = Field(..., gt=0, le=MAX_ORDER_KG)
    farm_source: str = Field("Farm - Kakinada", min_length=2, max_length=120)
    grade_size: Optional[str] = Field(None, max_length=60)
    storage_location_id: str = Field("loc_main_cold", min_length=1, max_length=64)
    notes: Optional[str] = Field("", max_length=500)

    _strip = field_validator("product_name", "farm_source", "grade_size", "storage_location_id", "notes",
                             mode="before")(_clean)


class StockOutRequest(BaseModel):
    product_name: str = Field(..., min_length=2, max_length=80)
    quantity_kg: float = Field(..., gt=0, le=MAX_ORDER_KG)
    destination: str = Field("Direct Dispatch", min_length=2, max_length=120)
    notes: Optional[str] = Field("", max_length=500)

    _strip = field_validator("product_name", "destination", "notes", mode="before")(_clean)


class NegotiationRequest(BaseModel):
    product_name: str = Field(..., min_length=2, max_length=80)
    quantity_kg: float = Field(..., gt=0, le=MAX_ORDER_KG)

    _strip = field_validator("product_name", mode="before")(_clean)


class TwinScenario(BaseModel):
    days: int = Field(30, ge=7, le=90)
    demand_multiplier: float = Field(1.0, ge=0.1, le=5)
    lead_time_days: int = Field(3, ge=1, le=14)
    supplier_price_change_pct: float = Field(0, ge=-50, le=100)
    trucks: int = Field(3, ge=1, le=20)
    auto_restock: bool = True


# ---------- HTML & WebSocket ----------
@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(os.path.join(TEMPLATES_DIR, "index.html"))


@app.get("/buyer", include_in_schema=False)
async def buyer_site():
    return FileResponse(os.path.join(TEMPLATES_DIR, "buyer.html"))


@app.get("/ops", include_in_schema=False)
async def ops_site():
    return FileResponse(os.path.join(TEMPLATES_DIR, "ops.html"))


@app.get("/split", include_in_schema=False)
async def split_site():
    return FileResponse(os.path.join(TEMPLATES_DIR, "split.html"))


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await event_bus.connect(websocket)
    try:
        await websocket.send_json({"type": "connected", "data": {"status": "live"}})
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"type": "pong", "data": {}})
    except WebSocketDisconnect:
        pass
    except Exception:
        log.debug("WebSocket closed with error", exc_info=True)
    finally:
        await event_bus.disconnect(websocket)


# ---------- REST API ----------
@app.get("/api/v1/health")
async def health():
    db_ok = await run_in_threadpool(check_db)
    body = {"status": "ok" if db_ok else "degraded", "database": "ok" if db_ok else "unavailable",
            "ws_clients": event_bus.client_count}
    return JSONResponse(status_code=200 if db_ok else 503, content=body)


@app.get("/api/v1/overview")
async def api_overview():
    return await run_in_threadpool(services.get_overview)


@app.get("/api/v1/marketplace")
async def api_marketplace():
    return await run_in_threadpool(services.get_marketplace)


@app.get("/api/v1/inventory")
async def api_inventory():
    return await run_in_threadpool(services.get_inventory)


@app.post("/api/v1/inventory/harvest")
async def api_harvest(payload: HarvestRequest):
    result = await run_in_threadpool(
        services.record_harvest, payload.product_name, payload.quantity_kg, payload.farm_source,
        payload.grade_size, payload.storage_location_id, payload.notes or "",
    )
    await event_bus.broadcast("inventory_updated", result)
    return {"result": result}


@app.post("/api/v1/inventory/stock-out")
async def api_stock_out(payload: StockOutRequest):
    result = await run_in_threadpool(
        services.record_stock_out, payload.product_name, payload.quantity_kg, payload.destination, payload.notes or "",
    )
    # refresh_all (not inventory_updated): the Buyer site's inventory_updated toast announces stock ADDED.
    await event_bus.broadcast("refresh_all", {"reason": "stock_out", **result})
    orchestrator.after_stock_change(result["product_name"], "stock out")
    return {"result": result}


@app.get("/api/v1/orders")
async def api_orders(buyer_id: Optional[str] = Query(None, max_length=64),
                     status: Optional[str] = Query(None, max_length=32),
                     limit: int = Query(200, ge=1, le=1000)):
    return await run_in_threadpool(services.get_orders, buyer_id, status, limit)


# Idempotency: a retried or double-clicked POST with the same Idempotency-Key gets the first answer back.
_idem: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_IDEM_TTL_S = 600


@app.post("/api/v1/orders")
async def api_create_order(payload: OrderCreateRequest,
                           idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key", max_length=128)):
    now = time.monotonic()
    for k in [k for k, (t, _) in _idem.items() if now - t > _IDEM_TTL_S]:
        _idem.pop(k, None)
    if idempotency_key and idempotency_key in _idem:
        return _idem[idempotency_key][1]

    order = await run_in_threadpool(
        services.place_order, payload.listing_id, payload.quantity_kg, payload.buyer_name, payload.buyer_id,
        payload.priority,
    )
    await event_bus.broadcast("order_created", order)   # both sites reload stock on this event
    ai_engine.start_pipeline(order)
    body = {"order": order}
    if idempotency_key:
        _idem[idempotency_key] = (now, body)
    return body


@app.get("/api/v1/orders/{order_id}")
async def api_order_detail(order_id: str):
    order = await run_in_threadpool(services.get_order_detail, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return {"order": order}


@app.get("/api/v1/farms")
async def api_farms():
    return await run_in_threadpool(services.get_farms)


@app.get("/api/v1/shipments")
async def api_shipments():
    return await run_in_threadpool(services.get_shipments)


def _query(sql: str):
    with read_session() as conn:
        return rows_to_dicts(conn.execute(sql).fetchall())


@app.get("/api/v1/market-prices")
async def api_market_prices():
    return {"prices": await run_in_threadpool(_query, "SELECT * FROM market_prices")}


@app.get("/api/v1/ai/agents")
async def api_ai_agents():
    agents = await run_in_threadpool(_query, "SELECT * FROM ai_agents")
    logs = await run_in_threadpool(_query, "SELECT * FROM ai_activity_logs ORDER BY id DESC LIMIT 40")
    return {"agents": agents, "logs": logs}


@app.get("/api/v1/ai/orchestrator")
async def api_orchestrator():
    """How the agents hand work to each other (the multi-agent framework)."""
    agents = await run_in_threadpool(_query, "SELECT id, name, status, current_task, last_metric FROM ai_agents")
    return {"auto_procurement": orchestrator.AUTO_PROCUREMENT, "planner_interval_s": orchestrator.PLANNER_INTERVAL_S,
            "graph": orchestrator.AGENT_GRAPH, "agents": agents}


# ---------- Inventory optimization engine ----------
@app.get("/api/v1/optimizer/plan")
async def api_optimizer_plan(product: Optional[str] = Query(None, max_length=80)):
    return await run_in_threadpool(optimizer.run_plan, product)


@app.post("/api/v1/optimizer/run")
async def api_optimizer_run():
    """Plan now and let the agents act: every product below its reorder point is restocked."""
    plan = await run_in_threadpool(optimizer.run_plan)
    await run_in_threadpool(orchestrator.update_agent_cards, plan)
    started = []
    for p in plan["products"]:
        if p["status"] == "Restock now":
            req = await orchestrator.check_product(p["product_name"], "manual planner run")
            if req:
                started.append({"id": req["id"], "request_code": req["request_code"], "product": p["product_name"],
                                "status": req["status"]})
    await event_bus.broadcast("refresh_all", {"reason": "planner_run"})
    return {"plan": plan, "procurement_started": started, "auto_procurement": orchestrator.AUTO_PROCUREMENT}


# ---------- Supplier negotiation ----------
@app.get("/api/v1/procurement")
async def api_procurement(limit: int = Query(30, ge=1, le=200)):
    return {"requests": await run_in_threadpool(negotiation.list_requests, limit)}


@app.get("/api/v1/procurement/{request_id}")
async def api_procurement_detail(request_id: str):
    return {"request": await run_in_threadpool(negotiation.get_request, request_id)}


@app.post("/api/v1/procurement/negotiate")
async def api_negotiate(payload: NegotiationRequest):
    req = await orchestrator.start_negotiation(payload.product_name, payload.quantity_kg, trigger="manual",
                                               reason="requested from Ops")
    return {"request": req, "arrives_in_s": orchestrator.SUPPLY_ARRIVAL_S}


# ---------- Digital twin ----------
@app.get("/api/v1/twin/state")
async def api_twin_state():
    return await run_in_threadpool(twin.live_state)


@app.post("/api/v1/twin/simulate")
async def api_twin_simulate(payload: TwinScenario):
    return await run_in_threadpool(twin.simulate, payload.days, payload.demand_multiplier, payload.lead_time_days,
                                   payload.supplier_price_change_pct, payload.trucks, payload.auto_restock)


@app.get("/api/v1/audit-logs")
async def api_audit_logs():
    return {"logs": await run_in_threadpool(_query, "SELECT * FROM audit_logs ORDER BY id DESC LIMIT 50")}


@app.get("/api/v1/users")
async def api_users():
    # Never expose contact details (email/phone) through a public endpoint.
    return {"users": await run_in_threadpool(_query, "SELECT id, name, role, organization FROM users")}

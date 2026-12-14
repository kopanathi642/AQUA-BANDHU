import asyncio
import os
import random
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.ai_engine import run_order_pipeline
from app.database import db_session, init_db, rows_to_dicts
from app.event_bus import event_bus
from app.seed_data import seed_if_empty
from app import services

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(BASE_DIR, "static")
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")

os.makedirs(os.path.join(STATIC_DIR, "assets"), exist_ok=True)
os.makedirs(os.path.join(STATIC_DIR, "css"), exist_ok=True)
os.makedirs(os.path.join(STATIC_DIR, "js"), exist_ok=True)
os.makedirs(TEMPLATES_DIR, exist_ok=True)


async def gps_telemetry_simulator() -> None:
    """Periodically nudge active shipment coordinates & reefer temperature and broadcast via WebSocket."""
    while True:
        await asyncio.sleep(6.0)
        try:
            with db_session() as conn:
                active = conn.execute(
                    "SELECT id, current_lat, current_lng, temp_c, truck_number FROM shipments WHERE status = 'In Transit' LIMIT 5"
                ).fetchall()
                updates = []
                now_str = datetime.now().strftime("%b %d %H:%M:%S")
                for row in active:
                    new_lat = round((row["current_lat"] or 16.5) + random.uniform(-0.015, 0.015), 4)
                    new_lng = round((row["current_lng"] or 80.6) + random.uniform(-0.015, 0.015), 4)
                    new_temp = round(max(-3.0, min(-1.5, (row["temp_c"] or -2.2) + random.uniform(-0.1, 0.1))), 1)
                    speed = round(random.uniform(48.0, 68.0), 1)
                    conn.execute(
                        "UPDATE shipments SET current_lat = ?, current_lng = ?, temp_c = ? WHERE id = ?",
                        (new_lat, new_lng, new_temp, row["id"]),
                    )
                    conn.execute(
                        "INSERT INTO tracking_points (shipment_id, lat, lng, speed_kmh, temp_c, location_name, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (row["id"], new_lat, new_lng, speed, new_temp, "NH-16 Cold Corridor", now_str),
                    )
                    updates.append(
                        {
                            "shipment_id": row["id"],
                            "truck_number": row["truck_number"],
                            "lat": new_lat,
                            "lng": new_lng,
                            "temp_c": new_temp,
                            "speed_kmh": speed,
                            "timestamp": now_str,
                        }
                    )
            if updates and event_bus.client_count > 0:
                await event_bus.broadcast("gps_update", {"shipments": updates})
        except asyncio.CancelledError:
            break
        except Exception:
            continue


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed_if_empty()
    sim_task = asyncio.create_task(gps_telemetry_simulator())
    try:
        yield
    finally:
        sim_task.cancel()
        try:
            await sim_task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Aqua Bandhu AI — Seafood Supply Chain Platform", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ---------- Pydantic Schemas ----------

class OrderCreateRequest(BaseModel):
    listing_id: str
    quantity_kg: float = Field(..., gt=0)
    buyer_name: str = "Dubai Seafood LLC"
    buyer_id: str = "usr_buyer_dubai"
    priority: str = "High"


class HarvestRequest(BaseModel):
    product_name: str
    quantity_kg: float = Field(..., gt=0)
    farm_source: str = "Farm - Kakinada"
    grade_size: str = "30-40 pcs/kg"
    storage_location_id: str = "loc_main_cold"
    notes: Optional[str] = ""


class StockOutRequest(BaseModel):
    product_name: str
    quantity_kg: float = Field(..., gt=0)
    destination: str = "Direct Dispatch"
    notes: Optional[str] = ""


# ---------- HTML & WebSocket ----------

@app.get("/")
async def index():
    index_path = os.path.join(TEMPLATES_DIR, "index.html")
    return FileResponse(index_path)


@app.get("/buyer")
async def buyer_site():
    return FileResponse(os.path.join(TEMPLATES_DIR, "buyer.html"))


@app.get("/ops")
async def ops_site():
    return FileResponse(os.path.join(TEMPLATES_DIR, "ops.html"))


@app.get("/split")
async def split_site():
    return FileResponse(os.path.join(TEMPLATES_DIR, "split.html"))


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await event_bus.connect(websocket)
    try:
        await websocket.send_json({"type": "connected", "data": {"status": "live"}})
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        await event_bus.disconnect(websocket)
    except Exception:
        await event_bus.disconnect(websocket)


# ---------- REST API ----------

@app.get("/api/v1/health")
async def health():
    return {"status": "ok", "ws_clients": event_bus.client_count}


@app.get("/api/v1/overview")
async def api_overview():
    return services.get_overview()


@app.get("/api/v1/marketplace")
async def api_marketplace():
    return services.get_marketplace()


@app.get("/api/v1/inventory")
async def api_inventory():
    return services.get_inventory()


@app.post("/api/v1/inventory/harvest")
async def api_harvest(payload: HarvestRequest):
    try:
        result = services.record_harvest(
            product_name=payload.product_name,
            quantity_kg=payload.quantity_kg,
            farm_source=payload.farm_source,
            grade_size=payload.grade_size,
            storage_location_id=payload.storage_location_id,
            notes=payload.notes or "",
        )
        await event_bus.broadcast("inventory_updated", result)
        return {"result": result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/v1/inventory/stock-out")
async def api_stock_out(payload: StockOutRequest):
    try:
        result = services.record_stock_out(
            product_name=payload.product_name,
            quantity_kg=payload.quantity_kg,
            destination=payload.destination,
            notes=payload.notes or "",
        )
        await event_bus.broadcast("inventory_updated", result)
        return {"result": result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/v1/orders")
async def api_orders():
    return services.get_orders()


@app.post("/api/v1/orders")
async def api_create_order(payload: OrderCreateRequest):
    try:
        order = services.place_order(
            listing_id=payload.listing_id,
            quantity_kg=payload.quantity_kg,
            buyer_name=payload.buyer_name,
            buyer_id=payload.buyer_id,
            priority=payload.priority,
        )
        await event_bus.broadcast("order_created", order)
        asyncio.create_task(run_order_pipeline(order))
        return {"order": order}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/v1/orders/{order_id}")
async def api_order_detail(order_id: str):
    order = services.get_order_detail(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return {"order": order}


@app.get("/api/v1/farms")
async def api_farms():
    return services.get_farms()


@app.get("/api/v1/shipments")
async def api_shipments():
    return services.get_shipments()


@app.get("/api/v1/market-prices")
async def api_market_prices():
    with db_session() as conn:
        return {"prices": rows_to_dicts(conn.execute("SELECT * FROM market_prices").fetchall())}


@app.get("/api/v1/ai/agents")
async def api_ai_agents():
    with db_session() as conn:
        return {
            "agents": rows_to_dicts(conn.execute("SELECT * FROM ai_agents").fetchall()),
            "logs": rows_to_dicts(conn.execute("SELECT * FROM ai_activity_logs ORDER BY id DESC LIMIT 40").fetchall()),
        }


@app.get("/api/v1/procurement")
async def api_procurement():
    with db_session() as conn:
        return {"requests": rows_to_dicts(conn.execute("SELECT * FROM procurement_requests").fetchall())}


@app.get("/api/v1/audit-logs")
async def api_audit_logs():
    with db_session() as conn:
        return {"logs": rows_to_dicts(conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 50").fetchall())}


@app.get("/api/v1/users")
async def api_users():
    with db_session() as conn:
        return {"users": rows_to_dicts(conn.execute("SELECT * FROM users").fetchall())}

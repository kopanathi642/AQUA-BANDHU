"""Multi-agent orchestrator: decides which agent works next and hands work between them.

Two chains of agents run on their own:

  Order chain (ai_engine.py), started by every buyer order:
    Order Intake Orchestrator -> Farm Inventory -> Demand Forecast -> Payment Verification
      -> Quality Inspector -> Logistics Dispatch -> Compliance & Audit

  Supply chain (this file), started by the order chain, a stock-out, or the planner timer:
    Demand Forecast -> Inventory Optimizer -> Procurement Agent <-> Supplier Agents (one per farm)
      -> Farm Inventory (receives the stock) -> both websites update live

The planner timer re-checks every product every AQUA_PLANNER_INTERVAL seconds, so restocking
happens even when nobody is watching. Set AQUA_AUTO_PROCUREMENT=0 to only advise, never buy.
"""
import asyncio
import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Set

from fastapi.concurrency import run_in_threadpool

from app import negotiation, optimizer, services
from app.database import db_session, read_session
from app.event_bus import event_bus

log = logging.getLogger("aquabandhu.orchestrator")

AUTO_PROCUREMENT = os.environ.get("AQUA_AUTO_PROCUREMENT", "1") != "0"
PLANNER_INTERVAL_S = float(os.environ.get("AQUA_PLANNER_INTERVAL", "60"))
# Real seconds a won supply takes to arrive (stands for the planner's lead time in days).
SUPPLY_ARRIVAL_S = float(os.environ.get("AQUA_SUPPLY_ARRIVAL_S", "20"))

AGENT_GRAPH = [
    {"agent": "Order Intake Orchestrator", "starts_when": "A buyer confirms an order",
     "hands_to": "Farm Inventory Agent"},
    {"agent": "Farm Inventory Agent", "starts_when": "An order is accepted, or a supply arrives",
     "hands_to": "Demand Forecast Agent"},
    {"agent": "Demand Forecast Agent", "starts_when": "Stock changes", "hands_to": "Payment Verification Agent, Inventory Optimizer"},
    {"agent": "Payment Verification Agent", "starts_when": "Forecast updated", "hands_to": "Quality Inspector Agent"},
    {"agent": "Quality Inspector Agent", "starts_when": "Payment cleared", "hands_to": "Logistics Dispatch Agent"},
    {"agent": "Logistics Dispatch Agent", "starts_when": "Quality passed", "hands_to": "Compliance & Audit Agent"},
    {"agent": "Compliance & Audit Agent", "starts_when": "Truck dispatched", "hands_to": "Inventory Optimizer"},
    {"agent": "Inventory Optimizer", "starts_when": "An order finishes, stock is removed, or every planner cycle",
     "hands_to": "Procurement Agent (when stock falls below the reorder point)"},
    {"agent": "Procurement Agent", "starts_when": "The optimizer asks to restock",
     "hands_to": "Supplier Agents, then Farm Inventory Agent"},
    {"agent": "Supplier Agents", "starts_when": "The Procurement Agent asks for prices",
     "hands_to": "Procurement Agent (deal or walk away)"},
]

_tasks: Set[asyncio.Task] = set()
_busy: Set[str] = set()


def _spawn(coro, name: str) -> asyncio.Task:
    task = asyncio.create_task(coro, name=name)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def _log(agent: str, message: str, level: str = "INFO") -> Dict[str, Any]:
    ts = datetime.now().strftime("%b %d, %H:%M:%S")
    with db_session() as conn:
        conn.execute("INSERT INTO ai_activity_logs (agent_name, order_id, message, level, timestamp) "
                     "VALUES (?, NULL, ?, ?, ?)", (agent, message, level, ts))
    return {"agent_name": agent, "order_id": None, "message": message, "level": level, "timestamp": ts}


def update_agent_cards(plan: Dict[str, Any]) -> None:
    """Show the planner's real numbers on the AI Helpers cards."""
    s = plan["summary"]
    total_avail = sum(p["available_kg"] for p in plan["products"])
    with db_session() as conn:
        conn.execute(
            "UPDATE ai_agents SET status = 'Running', current_task = ?, last_metric = ?, last_active = 'Just now' "
            "WHERE id = 'agt_demand'",
            ("Forecasting the next 7 days from real orders", f"Next 7 days: {s['forecast_7d_kg']:,.0f} kg"))
        conn.execute(
            "UPDATE ai_agents SET status = 'Running', current_task = ?, last_metric = ?, last_active = 'Just now' "
            "WHERE id = 'agt_inventory'",
            (f"{s['restock_now']} to restock, {s['watch']} to watch, {s['overstock']} overstocked",
             f"Avail: {total_avail:,.0f} kg"))
        conn.execute(
            "UPDATE ai_agents SET status = 'Running', current_task = ?, last_metric = ?, last_active = 'Just now' "
            "WHERE id = 'agt_optimizer'",
            (plan["actions"][0] if plan["actions"] else "All products above their reorder points",
             f"{s['restock_now']} restock · {s['overstock']} overstock"))


async def check_product(product: str, trigger: str) -> Optional[Dict[str, Any]]:
    """Inventory Optimizer -> Procurement hand-off for one product. Returns the request if one started."""
    if not AUTO_PROCUREMENT or product in _busy:
        return None
    _busy.add(product)
    try:
        plan = await run_in_threadpool(optimizer.run_plan, product)
        if not plan["products"]:
            return None
        p = plan["products"][0]
        if p["status"] != "Restock now":
            return None
        if await run_in_threadpool(negotiation.open_request_for, product):
            return None
        entry = await run_in_threadpool(
            _log, "Inventory Optimizer",
            f"{product}: {p['available_kg']:,.0f} kg left, reorder point {p['reorder_point_kg']:,.0f} kg. "
            f"Asking Procurement for {p['suggested_order_kg']:,.0f} kg (EOQ {p['eoq_kg']:,.0f} kg).", "WARNING")
        await event_bus.broadcast("ai_log", entry)
        return await start_negotiation(product, p["suggested_order_kg"], trigger=f"auto: {trigger}",
                                       reason=f"{p['days_of_cover'] or 0:.1f} days of stock left")
    except services.ServiceError as exc:
        log.info("Auto procurement skipped for %s: %s", product, exc)
        return None
    finally:
        _busy.discard(product)


async def start_negotiation(product: str, quantity_kg: float, trigger: str = "manual",
                            reason: str = "") -> Dict[str, Any]:
    result = await run_in_threadpool(negotiation.negotiate, product, quantity_kg, trigger, reason)
    for entry in result.pop("log_entries", []):
        await event_bus.broadcast("ai_log", entry)
    await event_bus.broadcast("refresh_all", {"reason": "procurement", "request_id": result["id"]})
    if result["status"] in ("Awarded", "Partially awarded"):
        _spawn(receive_later(result["id"], SUPPLY_ARRIVAL_S), f"receive-{result['id']}")
    return result


def _receive(req_id: str) -> List[Dict[str, Any]]:
    req = negotiation.mark_receiving(req_id)
    if not req:
        return []
    product = req["species"]
    results, notes = [], []
    for a in req["awarded"]:
        with read_session() as conn:
            locs = [dict(r) for r in conn.execute("SELECT * FROM storage_locations").fetchall()]
            inv = conn.execute("SELECT location_id FROM inventory WHERE name = ?", (product,)).fetchone()
        loc_id, fits = optimizer.best_location(locs, inv["location_id"] if inv else None, a["kg"])
        if not loc_id or fits <= 0:
            notes.append(f"No cold-room space for {a['kg']:,.0f} kg from {a['supplier_name']}.")
            continue
        if fits < a["kg"]:
            notes.append(f"Only {fits:,.0f} of {a['kg']:,.0f} kg from {a['supplier_name']} fitted.")
        results.append(services.record_harvest(
            product, fits, farm_source=f"{a['supplier_name']} ({req['request_code']})",
            storage_location_id=loc_id, notes=f"Supply contract {req['request_code']} at ₹{a['price']:,.2f}/kg."))
    negotiation.mark_received(req_id, sum(r["quantity_added"] for r in results), " ".join(notes))
    return results


async def receive_later(req_id: str, delay_s: float) -> None:
    try:
        await asyncio.sleep(delay_s)
        results = await run_in_threadpool(_receive, req_id)
        for r in results:
            await event_bus.broadcast("inventory_updated", r)
        if results:
            await event_bus.broadcast("refresh_all", {"reason": "supply_received", "request_id": req_id})
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("Receiving supply %s failed", req_id)


def after_stock_change(product: str, trigger: str) -> None:
    """Called after an order or a stock-out: let the optimizer decide whether to restock."""
    try:
        _spawn(check_product(product, trigger), f"check-{product}")
    except RuntimeError:          # no running event loop (e.g. called from a plain script)
        pass


async def planner_loop() -> None:
    while True:
        try:
            plan = await run_in_threadpool(optimizer.run_plan)
            await run_in_threadpool(update_agent_cards, plan)
            for p in plan["products"]:
                if p["status"] == "Restock now":
                    await check_product(p["product_name"], "planner cycle")
        except asyncio.CancelledError:
            break
        except Exception:
            log.exception("Planner cycle failed")
        await asyncio.sleep(PLANNER_INTERVAL_S)


def resume_deliveries() -> int:
    """After a restart, deliver supplies that were won but not yet received."""
    with read_session() as conn:
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM procurement_requests WHERE status IN ('Awarded', 'Partially awarded') "
            "AND awarded_json IS NOT NULL").fetchall()]
    for i in ids:
        _spawn(receive_later(i, 2.0), f"receive-{i}")
    return len(ids)

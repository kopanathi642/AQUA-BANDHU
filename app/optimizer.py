"""Autonomous inventory optimization engine.

For every product it answers three questions a stock planner asks each morning:

1. How much will buyers want?   -> demand forecast from the last 30 days of real orders
                                   (exponential smoothing, so recent days count more).
2. When must we buy more?       -> reorder point = demand during the supply lead time + safety stock
                                   (safety stock covers 95% of demand swings).
3. How much should we buy?      -> economic order quantity (EOQ): the batch size that balances
                                   ordering cost against cold-storage holding cost.

It also checks every cold room's fill level and chooses where new stock should go. The engine only
reads the database; the orchestrator acts on its plan (starts supplier negotiations, receives stock).
All formulas are deterministic: the same data always gives the same plan.
"""
import math
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from app.database import read_session, rows_to_dicts

WINDOW_DAYS = 30
SMOOTHING_ALPHA = 0.3                       # weight of the most recent day in the forecast
LEAD_TIME_DAYS = float(os.environ.get("AQUA_SUPPLY_LEAD_DAYS", "3"))   # farm harvest -> our cold room
SERVICE_Z = 1.65                            # 95% service level
ORDER_COST_INR = 2000.0                     # paperwork + transport booking per purchase order
HOLDING_RATE = 0.20                         # yearly cold-storage cost as a share of the stock's value
OVERSTOCK_DAYS = 60                         # more than 60 days of stock = money tied up
NEAR_FULL_PCT = 90.0
ROUND_KG = 50

_DATE_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%b %d, %Y %I:%M %p", "%Y-%m-%d")


def parse_dt(value: Optional[str]) -> Optional[datetime]:
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(str(value or "").strip(), fmt)
        except ValueError:
            continue
    return None


def _round_up(kg: float, step: int = ROUND_KG) -> float:
    return float(math.ceil(max(kg, 0) / step) * step)


def _match_price(prices: List[Dict[str, Any]], product: str) -> Optional[Dict[str, Any]]:
    """market_prices names products in long form ('Black Tiger Prawns (20-30 count)')."""
    key = product.split()[0].lower()
    for p in prices:
        if key in p["product_name"].lower():
            return p
    return None


def unit_cost(prices: List[Dict[str, Any]], product: str, sell_price: float) -> float:
    """What a kilo costs us at the farm gate (falls back to 93% of our selling price)."""
    p = _match_price(prices, product)
    return float(p["farm_gate_price"]) if p else round(sell_price * 0.93, 2)


def daily_series(orders: List[Dict[str, Any]], product: str, today: datetime) -> List[float]:
    """Kilos ordered per day for the last WINDOW_DAYS days, oldest first."""
    start = (today - timedelta(days=WINDOW_DAYS - 1)).date()
    days = [0.0] * WINDOW_DAYS
    for o in orders:
        if o["product_name"] != product or o["status"] == "CANCELLED":
            continue
        dt = parse_dt(o["created_at"])
        if dt is None:
            continue
        idx = (dt.date() - start).days
        if 0 <= idx < WINDOW_DAYS:
            days[idx] += float(o["quantity_kg"])
    return days


def forecast(series: List[float], floor: float) -> Tuple[float, float]:
    """(daily demand forecast, daily standard deviation)."""
    level = series[0]
    for x in series[1:]:
        level = SMOOTHING_ALPHA * x + (1 - SMOOTHING_ALPHA) * level
    mean = sum(series) / len(series)
    std = math.sqrt(sum((x - mean) ** 2 for x in series) / len(series))
    # Never plan for less than one minimum order a week: a listed product is expected to sell.
    return max(level, mean, floor), std


def plan_product(inv: Dict[str, Any], listing: Optional[Dict[str, Any]], series: List[float],
                 cost: float, lead_days: float = LEAD_TIME_DAYS, demand_multiplier: float = 1.0) -> Dict[str, Any]:
    min_order = float((listing or {}).get("min_order_kg") or 50)
    sell = float((listing or {}).get("price_per_kg") or cost / 0.93)
    daily, std = forecast(series, floor=min_order / 7.0)
    daily *= demand_multiplier
    std *= demand_multiplier
    available = float(inv["available_kg"])

    safety = SERVICE_Z * std * math.sqrt(lead_days)
    reorder_point = daily * lead_days + safety
    annual = daily * 365
    holding = max(cost * HOLDING_RATE, 0.01)
    eoq = math.sqrt(2 * annual * ORDER_COST_INR / holding)
    # Buy at least enough to climb back above the reorder point and cover the lead time.
    suggested = _round_up(max(eoq, reorder_point + daily * lead_days - available, min_order))
    cover = available / daily if daily > 0 else float("inf")

    if available <= reorder_point:
        status, reason = "Restock now", (
            f"Only {cover:.1f} days of stock left; a new supply takes {lead_days:g} days.")
    elif available <= reorder_point * 1.5:
        status, reason = "Watch", f"{cover:.1f} days of stock left; close to the reorder point."
    elif cover > OVERSTOCK_DAYS:
        status, reason = "Overstock", (
            f"{cover:.0f} days of stock: pause buying and promote it to free cold-room space.")
    else:
        status, reason = "Healthy", f"{cover:.0f} days of stock, above the reorder point."

    return {
        "product_name": inv["name"],
        "location_id": inv["location_id"],
        "location_name": inv["location_name"],
        "available_kg": round(available, 1),
        "reserved_kg": round(float(inv["reserved_kg"]), 1),
        "sold_last_30d_kg": round(sum(series), 1),
        "forecast_daily_kg": round(daily, 1),
        "forecast_7d_kg": round(daily * 7, 1),
        "demand_std_kg": round(std, 1),
        "days_of_cover": round(cover, 1) if cover != float("inf") else None,
        "safety_stock_kg": round(safety, 1),
        "reorder_point_kg": round(reorder_point, 1),
        "eoq_kg": round(eoq, 1),
        "suggested_order_kg": suggested if status == "Restock now" else 0.0,
        "unit_cost": round(cost, 2),
        "sell_price": round(sell, 2),
        "min_order_kg": min_order,
        "status": status,
        "reason": reason,
    }


def _load(conn) -> Dict[str, Any]:
    return {
        "inventory": rows_to_dicts(conn.execute("SELECT * FROM inventory ORDER BY name").fetchall()),
        "listings": {r["product_name"]: dict(r) for r in conn.execute("SELECT * FROM listings").fetchall()},
        "prices": rows_to_dicts(conn.execute("SELECT * FROM market_prices").fetchall()),
        "orders": rows_to_dicts(conn.execute(
            "SELECT product_name, quantity_kg, status, created_at FROM orders").fetchall()),
        "locations": rows_to_dicts(conn.execute("SELECT * FROM storage_locations ORDER BY name").fetchall()),
    }


def location_report(locations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for loc in locations:
        cap = float(loc["capacity_kg"]) or 1.0
        used = float(loc["current_stock_kg"])
        pct = round(used / cap * 100, 1)
        out.append({
            "id": loc["id"], "name": loc["name"], "capacity_kg": cap, "used_kg": round(used, 1),
            "free_kg": round(max(cap - used, 0), 1), "utilization_pct": pct,
            "temperature_c": loc["temperature_c"],
            "status": "Near full" if pct >= NEAR_FULL_PCT else ("Busy" if pct >= 70 else "Room available"),
        })
    return out


def best_location(locations: List[Dict[str, Any]], preferred_id: Optional[str], qty: float) -> Tuple[Optional[str], float]:
    """Where incoming stock should go: its usual cold room if it fits, else the room with most space.

    Returns (location id, kilos that fit there).
    """
    rooms = location_report(locations)
    pref = next((r for r in rooms if r["id"] == preferred_id), None)
    if pref and pref["free_kg"] >= qty:
        return pref["id"], qty
    roomiest = max(rooms, key=lambda r: r["free_kg"], default=None)
    if not roomiest or roomiest["free_kg"] <= 0:
        return None, 0.0
    return roomiest["id"], min(qty, roomiest["free_kg"])


def run_plan(product: Optional[str] = None, today: Optional[datetime] = None) -> Dict[str, Any]:
    today = today or datetime.now()
    with read_session() as conn:
        data = _load(conn)
    products = []
    for inv in data["inventory"]:
        if product and inv["name"] != product:
            continue
        listing = data["listings"].get(inv["name"])
        cost = unit_cost(data["prices"], inv["name"], float((listing or {}).get("price_per_kg") or 0) or 1.0)
        products.append(plan_product(inv, listing, daily_series(data["orders"], inv["name"], today), cost))

    rooms = location_report(data["locations"])
    actions = []
    for p in products:
        if p["status"] == "Restock now":
            actions.append(f"Buy {p['suggested_order_kg']:,.0f} kg of {p['product_name']}: {p['reason']}")
        elif p["status"] == "Overstock":
            actions.append(f"Hold purchases of {p['product_name']}: {p['reason']}")
    for r in rooms:
        if r["status"] == "Near full":
            spare = max(rooms, key=lambda x: x["free_kg"])
            if spare["id"] != r["id"]:
                actions.append(f"{r['name']} is {r['utilization_pct']:.0f}% full: send new harvests to "
                               f"{spare['name']} ({spare['free_kg']:,.0f} kg free).")
    return {
        "generated_at": today.strftime("%b %d, %Y %I:%M %p"),
        "settings": {"lead_time_days": LEAD_TIME_DAYS, "service_level": "95%", "order_cost_inr": ORDER_COST_INR,
                     "holding_rate_per_year": HOLDING_RATE, "window_days": WINDOW_DAYS},
        "summary": {
            "restock_now": sum(1 for p in products if p["status"] == "Restock now"),
            "watch": sum(1 for p in products if p["status"] == "Watch"),
            "overstock": sum(1 for p in products if p["status"] == "Overstock"),
            "healthy": sum(1 for p in products if p["status"] == "Healthy"),
            "forecast_7d_kg": round(sum(p["forecast_7d_kg"] for p in products), 1),
        },
        "products": products,
        "locations": rooms,
        "actions": actions,
    }

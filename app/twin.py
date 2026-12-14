"""Retail operations digital twin.

A digital twin is a live copy of the business that you can safely experiment on.

* `live_state()`  mirrors the real operation right now: stock per product, cold-room fill levels,
  orders at each stage, trucks on the road and what each AI agent is doing.
* `simulate()`    copies that state and plays the next N days forward day by day under a "what if"
  (demand doubles, suppliers raise prices, a truck breaks down, supply takes longer...). It uses the
  same forecast, reorder point and order quantity as the real optimizer, compares the scenario with
  a normal baseline and never writes to the database.
"""
import math
from typing import Any, Dict, List

from app import ai_engine, optimizer
from app.database import read_session, rows_to_dicts

TRUCK_CAPACITY_KG = round(sum(float(t[3].split()[-1].rstrip("T")) for t in ai_engine.TRUCK_POOL)
                          / len(ai_engine.TRUCK_POOL) * 1000)
# Visakhapatnam -> Vijayawada is about 350 km each way at 55 km/h, so one round trip a day per truck.
TRIPS_PER_TRUCK_PER_DAY = 1


def live_state() -> Dict[str, Any]:
    with read_session() as conn:
        stages = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM orders GROUP BY status")}
        trucks = rows_to_dicts(conn.execute(
            "SELECT s.truck_number, s.driver_name, s.destination, s.current_lat, s.current_lng, s.temp_c, s.eta, "
            "o.order_number FROM shipments s LEFT JOIN orders o ON o.id = s.order_id "
            "WHERE s.status = 'In Transit'").fetchall())
        agents = rows_to_dicts(conn.execute(
            "SELECT id, name, status, current_task, last_metric FROM ai_agents ORDER BY id").fetchall())
    plan = optimizer.run_plan()
    return {
        "order_stages": {k: stages.get(k, 0) for k in ("CONFIRMED", "PAID", "QUALITY_CHECK", "IN_TRANSIT", "DELIVERED")},
        "trucks_on_road": trucks,
        "fleet_size": len(ai_engine.TRUCK_POOL),
        "products": plan["products"],
        "locations": plan["locations"],
        "agents": agents,
        "actions": plan["actions"],
        "generated_at": plan["generated_at"],
    }


def _run(plan_products: List[Dict[str, Any]], total_capacity: float, days: int, demand_multiplier: float,
         lead_days: int, price_change_pct: float, trucks: int, auto_restock: bool) -> Dict[str, Any]:
    fleet_cap = trucks * TRUCK_CAPACITY_KG * TRIPS_PER_TRUCK_PER_DAY
    stock = {p["product_name"]: p["available_kg"] for p in plan_products}
    pipeline: Dict[str, List[List[float]]] = {p["product_name"]: [] for p in plan_products}   # [arrival_day, kg]
    tot = {"revenue": 0.0, "purchase_cost": 0.0, "sold_kg": 0.0, "lost_kg": 0.0, "lost_revenue": 0.0,
           "restock_orders": 0, "delayed_kg": 0.0}
    per = {p["product_name"]: {"sold_kg": 0.0, "lost_kg": 0.0, "stockout_days": 0, "restocks": 0}
           for p in plan_products}
    daily, peak_storage, fleet_used, backlog = [], 0.0, 0.0, 0.0

    for day in range(1, days + 1):
        day_sold = day_lost = 0.0
        for p in plan_products:
            name = p["product_name"]
            demand = p["forecast_daily_kg"] * demand_multiplier
            sd = p["demand_std_kg"] * demand_multiplier
            arrived = sum(kg for d, kg in pipeline[name] if d == day)
            pipeline[name] = [x for x in pipeline[name] if x[0] != day]
            stock[name] += arrived
            sold = min(stock[name], demand)
            lost = demand - sold
            stock[name] -= sold
            if lost > 1e-6:
                per[name]["stockout_days"] += 1
            per[name]["sold_kg"] += sold
            per[name]["lost_kg"] += lost
            tot["revenue"] += sold * p["sell_price"]
            tot["lost_revenue"] += lost * p["sell_price"]
            day_sold += sold
            day_lost += lost
            if auto_restock:
                rop = demand * lead_days + optimizer.SERVICE_Z * sd * math.sqrt(lead_days)
                on_order = sum(kg for _, kg in pipeline[name])
                if stock[name] + on_order <= rop:
                    eoq = math.sqrt(2 * demand * 365 * optimizer.ORDER_COST_INR
                                    / max(p["unit_cost"] * optimizer.HOLDING_RATE, 0.01))
                    qty = optimizer._round_up(max(eoq, rop + demand * lead_days - stock[name] - on_order,
                                                  p["min_order_kg"]))
                    pipeline[name].append([day + lead_days, qty])
                    tot["purchase_cost"] += qty * p["unit_cost"] * (1 + price_change_pct / 100)
                    tot["restock_orders"] += 1
                    per[name]["restocks"] += 1
        # Trucks: what was sold today must be driven out; anything over the fleet's capacity waits.
        to_ship = day_sold + backlog
        shipped = min(to_ship, fleet_cap)
        backlog = to_ship - shipped
        tot["delayed_kg"] = max(tot["delayed_kg"], backlog)
        fleet_used += shipped / fleet_cap if fleet_cap else 0
        held = sum(stock.values())
        peak_storage = max(peak_storage, held / total_capacity * 100 if total_capacity else 0)
        tot["sold_kg"] += day_sold
        tot["lost_kg"] += day_lost
        daily.append({"day": day, "stock_kg": round(held, 1), "sold_kg": round(day_sold, 1),
                      "lost_kg": round(day_lost, 1), "waiting_for_truck_kg": round(backlog, 1)})

    demand_total = tot["sold_kg"] + tot["lost_kg"]
    products = []
    for p in plan_products:
        name = p["product_name"]
        products.append({"product_name": name, "start_kg": p["available_kg"], "end_kg": round(stock[name], 1),
                         "sold_kg": round(per[name]["sold_kg"], 1), "lost_kg": round(per[name]["lost_kg"], 1),
                         "stockout_days": per[name]["stockout_days"], "restock_orders": per[name]["restocks"]})
    return {
        "summary": {
            "revenue_inr": round(tot["revenue"]),
            "purchase_cost_inr": round(tot["purchase_cost"]),
            "lost_sales_kg": round(tot["lost_kg"], 1),
            "lost_revenue_inr": round(tot["lost_revenue"]),
            "fill_rate_pct": round(tot["sold_kg"] / demand_total * 100, 1) if demand_total else 100.0,
            "stockout_product_days": sum(v["stockout_days"] for v in per.values()),
            "restock_orders": tot["restock_orders"],
            "peak_storage_pct": round(peak_storage, 1),
            "avg_fleet_utilization_pct": round(fleet_used / days * 100, 1),
            "max_waiting_for_truck_kg": round(tot["delayed_kg"], 1),
        },
        "products": products,
        "daily": daily,
    }


def simulate(days: int = 30, demand_multiplier: float = 1.0, lead_time_days: int = 3,
             supplier_price_change_pct: float = 0.0, trucks: int = 3, auto_restock: bool = True) -> Dict[str, Any]:
    plan = optimizer.run_plan()
    capacity = sum(loc["capacity_kg"] for loc in plan["locations"])
    lead = int(optimizer.LEAD_TIME_DAYS)
    baseline = _run(plan["products"], capacity, days, 1.0, lead, 0.0, len(ai_engine.TRUCK_POOL), True)
    scenario = _run(plan["products"], capacity, days, demand_multiplier, lead_time_days,
                    supplier_price_change_pct, trucks, auto_restock)

    b, s = baseline["summary"], scenario["summary"]
    insights = []
    if s["fill_rate_pct"] < 99:
        worst = max(scenario["products"], key=lambda p: p["lost_kg"])
        insights.append(f"Buyers would miss {s['lost_sales_kg']:,.0f} kg (₹{s['lost_revenue_inr']:,.0f}); "
                        f"{worst['product_name']} runs out most often ({worst['stockout_days']} days).")
    else:
        insights.append("Every buyer order can be filled: stock and restocking keep up with demand.")
    if s["max_waiting_for_truck_kg"] > 0:
        insights.append(f"The fleet is too small: up to {s['max_waiting_for_truck_kg']:,.0f} kg waits for a truck. "
                        f"Add trucks.")
    elif s["avg_fleet_utilization_pct"] < 20:
        insights.append(f"Trucks are only {s['avg_fleet_utilization_pct']:.0f}% used on average: "
                        f"fewer trucks would do.")
    if s["peak_storage_pct"] > 100:
        insights.append(f"Cold storage would overflow ({s['peak_storage_pct']:.0f}% at peak): rent space or buy smaller batches.")
    if s["purchase_cost_inr"] > b["purchase_cost_inr"] * 1.05:
        insights.append(f"Buying costs rise by ₹{s['purchase_cost_inr'] - b['purchase_cost_inr']:,.0f} "
                        f"compared with normal conditions.")
    if not auto_restock and s["restock_orders"] == 0:
        insights.append("Automatic restocking is off: no new stock arrives during the simulation.")

    return {
        "inputs": {"days": days, "demand_multiplier": demand_multiplier, "lead_time_days": lead_time_days,
                   "supplier_price_change_pct": supplier_price_change_pct, "trucks": trucks,
                   "auto_restock": auto_restock, "truck_capacity_kg": TRUCK_CAPACITY_KG},
        "baseline": baseline["summary"],
        "scenario": s,
        "products": scenario["products"],
        "daily": scenario["daily"],
        "insights": insights,
    }

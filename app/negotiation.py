"""Supplier-demand negotiation simulation.

When stock must be bought, our Procurement Agent (the buyer) haggles with one Supplier Agent per
partner farm, round by round, like bargaining at a fish market:

* The buyer opens low (target = 90% of the farm-gate price) and will never pay more than its
  ceiling (104% of farm-gate, and always at least 5% below our own selling price, to keep a margin).
  It concedes slowly at first and faster near the end ("Boulware" strategy).
* Each supplier has a secret floor price it will not go below, an opening ask above that floor,
  a style (firm, balanced or flexible: how fast it gives ground) and a capacity (how many kilos it can
  supply). These come from a random generator seeded with the request code, so a negotiation can be
  replayed and always gives the same result.
* Every round the buyer raises its offer and the supplier lowers its ask. When offer >= ask they meet
  in the middle. If the last ask is still above the ceiling, the buyer walks away.
* Afterwards the buyer awards the quantity to the cheapest deals first, until the need is covered.

Every round is stored in `negotiation_rounds`, and the result in `procurement_requests`.
"""
import json
import random
from datetime import datetime
from typing import Any, Dict, List, Optional

from app import optimizer
from app.database import db_session, read_session, rows_to_dicts
from app.services import NotFoundError, ServiceError, _audit, _kg

ROUNDS = 6
BUYER_TARGET = 0.90
BUYER_CEILING = 1.04
MARGIN_GUARD = 0.95
BUYER_CONCESSION_EXP = 2.5            # >1 = concede slowly first, faster at the end
STYLES = {"firm": 2.0, "balanced": 1.0, "flexible": 0.5}
OPEN_STATUSES = ("Negotiating", "Awarded", "Partially awarded", "Receiving")


def _ts() -> str:
    return datetime.now().strftime("%b %d, %H:%M:%S")


def _next_code(conn) -> str:
    best = 0
    for r in conn.execute("SELECT request_code FROM procurement_requests").fetchall():
        digits = "".join(ch for ch in str(r[0] or "") if ch.isdigit())
        if digits:
            best = max(best, int(digits))
    return f"PR{best + 1:03d}"


def open_request_for(product: str) -> Optional[Dict[str, Any]]:
    with read_session() as conn:
        r = conn.execute(
            f"SELECT * FROM procurement_requests WHERE species = ? AND status IN ({','.join('?' * len(OPEN_STATUSES))}) "
            "ORDER BY rowid DESC LIMIT 1", (product, *OPEN_STATUSES)).fetchone()
    return dict(r) if r else None


def simulate_supplier(rng: random.Random, farm: Dict[str, Any], ref: float, target: float, ceiling: float,
                      qty: float) -> Dict[str, Any]:
    """Run the rounds between our buyer and one supplier. Pure maths, no database."""
    floor = round(ref * rng.uniform(0.93, 1.05), 2)
    ask0 = round(floor * rng.uniform(1.12, 1.22), 2)
    style = rng.choice(list(STYLES))
    capacity = float(max(10, round(qty * rng.uniform(0.35, 1.0) / 10) * 10))
    rounds, deal = [], None
    for t in range(ROUNDS):
        f = t / (ROUNDS - 1)
        offer = round(target + (ceiling - target) * f ** BUYER_CONCESSION_EXP, 2)
        ask = round(ask0 - (ask0 - floor) * f ** STYLES[style], 2)
        if offer >= ask:
            deal = round((offer + ask) / 2, 2)
            rounds.append({"round": t + 1, "ask": ask, "offer": offer, "outcome": f"Deal at ₹{deal:,.2f}/kg"})
            break
        last = t == ROUNDS - 1
        rounds.append({"round": t + 1, "ask": ask, "offer": offer,
                       "outcome": "Buyer walked away" if last else "Counter-offer"})
    return {"supplier_id": farm["id"], "supplier_name": farm["name"], "style": style, "capacity_kg": capacity,
            "opening_ask": ask0, "deal_price": deal, "rounds": rounds}


def negotiate(product: str, quantity_kg: float, trigger: str = "manual", reason: str = "") -> Dict[str, Any]:
    quantity_kg = _kg(quantity_kg)
    if quantity_kg <= 0:
        raise ServiceError("Quantity must be greater than zero.")
    if open_request_for(product):
        raise ServiceError(f"A purchase of {product} is already being negotiated or delivered.")

    with read_session() as conn:
        inv = conn.execute("SELECT * FROM inventory WHERE name = ?", (product,)).fetchone()
        if not inv:
            raise NotFoundError(f"{product} is not in inventory.")
        listing = conn.execute("SELECT * FROM listings WHERE product_name = ?", (product,)).fetchone()
        prices = rows_to_dicts(conn.execute("SELECT * FROM market_prices").fetchall())
        farms = rows_to_dicts(conn.execute("SELECT id, name, location FROM farms ORDER BY id").fetchall())
    if not farms:
        raise ServiceError("No partner farms are registered to buy from.")

    sell = float(listing["price_per_kg"]) if listing else 0.0
    ref = optimizer.unit_cost(prices, product, sell or 1.0)
    target = round(ref * BUYER_TARGET, 2)
    ceiling = round(min(ref * BUYER_CEILING, sell * MARGIN_GUARD) if sell else ref * BUYER_CEILING, 2)
    ceiling = max(ceiling, target)

    with db_session() as conn:
        code = _next_code(conn)
        req_id = f"prq_{code.lower()}"
        sessions = [simulate_supplier(random.Random(f"{code}:{f['id']}:{product}"), f, ref, target, ceiling,
                                      quantity_kg) for f in farms]

        # Award: cheapest deals first until the need is covered.
        need, awarded, cost = quantity_kg, [], 0.0
        for s in sorted((s for s in sessions if s["deal_price"] is not None), key=lambda s: s["deal_price"]):
            if need <= 0:
                break
            take = min(need, s["capacity_kg"])
            awarded.append({"supplier_id": s["supplier_id"], "supplier_name": s["supplier_name"],
                            "kg": take, "price": s["deal_price"]})
            need -= take
            cost += take * s["deal_price"]
        got = _kg(sum(a["kg"] for a in awarded))
        avg_price = round(cost / got, 2) if got else None
        first_ask_avg = round(sum(s["opening_ask"] for s in sessions) / len(sessions), 2)
        savings = round(sum(a["kg"] * (next(s["opening_ask"] for s in sessions
                                            if s["supplier_id"] == a["supplier_id"]) - a["price"])
                            for a in awarded), 2)
        if got >= quantity_kg - 1e-6:
            status = "Awarded"
        elif got > 0:
            status = "Partially awarded"
        else:
            status = "No deal"

        deals = sum(1 for s in sessions if s["deal_price"] is not None)
        if awarded:
            parts = ", ".join(f"{a['supplier_name']} {a['kg']:,.0f} kg at ₹{a['price']:,.2f}" for a in awarded)
            recommendation = (f"{status}: {parts}. Average ₹{avg_price:,.2f}/kg, saved ₹{savings:,.0f} "
                              f"against the opening asks.")
        else:
            recommendation = f"No deal: every supplier stayed above our ceiling of ₹{ceiling:,.2f}/kg."

        conn.execute(
            """INSERT INTO procurement_requests (id, request_code, species, quantity_kg, best_offer_price, offers_count,
                   status, recommendation, created_at, trigger_source, target_price, ceiling_price, first_ask_avg,
                   awarded_kg, awarded_json, savings_inr)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (req_id, code, product, quantity_kg, avg_price, deals, status, recommendation,
             datetime.now().strftime("%Y-%m-%d %H:%M"), trigger, target, ceiling, first_ask_avg, got,
             json.dumps(awarded), savings),
        )
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for s in sessions:
            for r in s["rounds"]:
                conn.execute(
                    "INSERT INTO negotiation_rounds (request_id, supplier_id, supplier_name, round_no, supplier_ask, "
                    "buyer_offer, outcome, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (req_id, s["supplier_id"], s["supplier_name"], r["round"], r["ask"], r["offer"], r["outcome"], now),
                )

        logs = [(
            "Procurement Agent",
            f"{code}: need {quantity_kg:,.0f} kg {product}{' (' + reason + ')' if reason else ''}. "
            f"Opening at ₹{target:,.2f}/kg with {len(sessions)} supplier agents, ceiling ₹{ceiling:,.2f}/kg.",
            "INFO")]
        for s in sessions:
            last = s["rounds"][-1]
            logs.append((f"Supplier Agent · {s['supplier_name']}",
                         f"{code}: asked ₹{s['opening_ask']:,.2f}, {s['style']} style, "
                         f"{len(s['rounds'])} rounds. {last['outcome']}.",
                         "SUCCESS" if s["deal_price"] is not None else "WARNING"))
        logs.append(("Procurement Agent", f"{code}: {recommendation}",
                     "SUCCESS" if awarded else "WARNING"))
        entries = []
        for agent, msg, level in logs:
            ts = _ts()
            conn.execute("INSERT INTO ai_activity_logs (agent_name, order_id, message, level, timestamp) "
                         "VALUES (?, NULL, ?, ?, ?)", (agent, msg, level, ts))
            entries.append({"agent_name": agent, "order_id": None, "message": msg, "level": level, "timestamp": ts})
        conn.execute(
            "UPDATE ai_agents SET status = 'Completed', progress_pct = 100, current_task = ?, last_metric = ?, "
            "last_active = 'Just now' WHERE id = 'agt_procurement'",
            (f"{code}: {status} for {product}",
             f"Saved ₹{savings:,.0f}" if awarded else "No deal"),
        )
        conn.execute(
            "UPDATE ai_agents SET status = 'Completed', progress_pct = 100, current_task = ?, last_metric = ?, "
            "last_active = 'Just now' WHERE id = 'agt_suppliers'",
            (f"{code}: bargained over {product}", f"{deals} of {len(sessions)} farms agreed"),
        )
        _audit(conn, "Procurement Agent", "NEGOTIATION", "procurement_requests", req_id, recommendation)

    result = get_request(req_id)
    result["log_entries"] = entries
    return result


def get_request(req_id: str) -> Dict[str, Any]:
    with read_session() as conn:
        r = conn.execute("SELECT * FROM procurement_requests WHERE id = ?", (req_id,)).fetchone()
        if not r:
            raise NotFoundError("Procurement request not found.")
        rounds = rows_to_dicts(conn.execute(
            "SELECT supplier_id, supplier_name, round_no, supplier_ask, buyer_offer, outcome FROM negotiation_rounds "
            "WHERE request_id = ? ORDER BY supplier_id, round_no", (req_id,)).fetchall())
    out = dict(r)
    out["awarded"] = json.loads(out.get("awarded_json") or "[]")
    out["rounds"] = rounds
    return out


def list_requests(limit: int = 30) -> List[Dict[str, Any]]:
    with read_session() as conn:
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM procurement_requests ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()]
    return [get_request(i) for i in ids]


def mark_receiving(req_id: str) -> Optional[Dict[str, Any]]:
    """Claim an awarded request for delivery (only once, even if two workers try)."""
    with db_session() as conn:
        cur = conn.execute("UPDATE procurement_requests SET status = 'Receiving' "
                           "WHERE id = ? AND status IN ('Awarded', 'Partially awarded')", (req_id,))
        if cur.rowcount != 1:
            return None
    return get_request(req_id)


def mark_received(req_id: str, received_kg: float, note: str) -> None:
    with db_session() as conn:
        conn.execute(
            "UPDATE procurement_requests SET status = 'Received', received_at = ?, recommendation = recommendation || ? "
            "WHERE id = ?", (datetime.now().strftime("%Y-%m-%d %H:%M"), f" Received {received_kg:,.0f} kg. {note}".rstrip(),
                             req_id))

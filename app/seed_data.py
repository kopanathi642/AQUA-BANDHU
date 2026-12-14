from datetime import datetime
from app.database import db_session


EXTRA_AGENTS = [
    ("agt_optimizer", "Inventory Optimizer", "Forecast, reorder point & order size per product", "Running", 100,
     "Checking every product's reorder point", "Plans every 60 s", "Just now"),
    ("agt_suppliers", "Supplier Agents", "One bargaining agent per partner farm", "Idle", 100,
     "Waiting for a purchase request", "4 farms", "Just now"),
]


def ensure_agents() -> None:
    """Add agents introduced after the first release to an existing database."""
    with db_session() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO ai_agents (id, name, role, status, progress_pct, current_task, last_metric, last_active) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", EXTRA_AGENTS)


def seed_if_empty() -> None:
    """Seed minimal defaults only if aquabandhu.db is empty."""
    with db_session() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM ai_agents").fetchone()[0]
        if cnt > 0:
            return

        now = datetime.now().strftime("%b %d, %Y %I:%M %p")
        agents = [
            ("agt_demand", "Demand Forecast Agent", "Analyzing buyer orders & market trends", "Running", 76, "Forecasting export demand", "Demand: 18,500 kg", "Just now"),
            ("agt_inventory", "Farm Inventory Agent", "Monitoring harvest & live stock inventory", "Running", 50, "Validating batch stock", "Avail: 12,450 kg", "Just now"),
            ("agt_procurement", "Procurement Agent", "Comparing offers & planning supply", "Running", 82, "Optimizing farm gate pricing", "Shortage: 2,000 kg", "3 mins ago"),
            ("agt_payment", "Payment Verification Agent", "Verifying escrow & settlements", "Idle", 100, "Awaiting next payment", "Verified: 99.2%", "1 min ago"),
            ("agt_quality", "Quality Inspector Agent", "AI vision & freshness scoring", "Monitoring", 94, "Cold chain temp audit", "Score: 98.6/100", "Just now"),
            ("agt_logistics", "Logistics Dispatch Agent", "Assigning reefer trucks & routes", "Running", 68, "Monitoring active NH-16 fleet", "Fleet Active: 3", "Just now"),
            ("agt_compliance", "Compliance & Audit Agent", "Export certs & HACCP logging", "Monitoring", 100, "Tracking APEDA documentation", "Compliant: 100%", "Just now"),
        ]
        conn.executemany(
            "INSERT OR IGNORE INTO ai_agents (id, name, role, status, progress_pct, current_task, last_metric, last_active) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            agents,
        )

        inv_cnt = conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0]
        if inv_cnt == 0:
            conn.execute(
                """INSERT INTO inventory (id, product_code, name, species, total_kg, available_kg, reserved_kg, location_id, location_name, avg_grade_size, temp_c, image_url, last_updated)
                   VALUES ('inv_vannamei', 'PRD-VN-01', 'Vannamei Prawns', 'Litopenaeus vannamei', 9200, 6550, 2650, 'loc_main_cold', 'Main Cold Storage', '30-40 pcs/kg', -2.1, '/static/assets/vannamei_prawns.jpg', ?)""",
                (now,),
            )
            conn.execute(
                """INSERT INTO listings (id, farm_id, farm_name, product_name, species, price_per_kg, available_kg, grade_size, location, min_order_kg, image_url, status, created_at)
                   VALUES ('lst_01', 'farm_01', 'Raju Aquafarms', 'Vannamei Prawns', 'Litopenaeus vannamei', 420.0, 6550.0, 'Grade: A | Size: 30-40 pcs/kg', 'Kakinada, AP', 100.0, '/static/assets/vannamei_prawns.jpg', 'Active', ?)""",
                (now,),
            )

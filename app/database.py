import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Dict, List

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Override with AQUA_DB_PATH to run against a different database file (tests, staging, production).
DB_PATH = os.environ.get("AQUA_DB_PATH", os.path.join(BASE_DIR, "aquabandhu.db"))

# One writer at a time inside this process; SQLite's own lock covers other processes.
_write_lock = threading.RLock()


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA foreign_keys=OFF;")
    return conn


@contextmanager
def db_session():
    """Open a connection and run everything inside it as ONE atomic write transaction.

    BEGIN IMMEDIATE takes the write lock up front, so a stock check and the stock update that
    follows it can never interleave with another request (no overselling, no lost updates).
    Any exception rolls the whole unit of work back.
    """
    conn = get_connection()
    with _write_lock:
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


@contextmanager
def read_session():
    """Read-only connection (no write lock); WAL lets reads run alongside a writer."""
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def check_db() -> bool:
    try:
        with read_session() as conn:
            conn.execute("SELECT 1").fetchone()
        return True
    except sqlite3.Error:
        return False


def rows_to_dicts(rows: List[sqlite3.Row]) -> List[Dict[str, Any]]:
    return [dict(r) for r in rows]


INDEXES = """
CREATE INDEX IF NOT EXISTS idx_orders_buyer ON orders(buyer_id);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_ai_logs_order ON ai_activity_logs(order_id);
CREATE INDEX IF NOT EXISTS idx_tracking_shipment ON tracking_points(shipment_id, id);
CREATE INDEX IF NOT EXISTS idx_shipments_order ON shipments(order_id);
CREATE INDEX IF NOT EXISTS idx_shipments_status ON shipments(status);
CREATE INDEX IF NOT EXISTS idx_inventory_name ON inventory(name);
CREATE INDEX IF NOT EXISTS idx_listings_product ON listings(product_name);
CREATE INDEX IF NOT EXISTS idx_quality_order ON quality_inspections(order_id);
CREATE INDEX IF NOT EXISTS idx_negotiation_request ON negotiation_rounds(request_id, round_no);
"""

# Columns added after the first release; init_db adds any that an older aquabandhu.db is missing.
MIGRATIONS = {
    "procurement_requests": [
        ("trigger_source", "TEXT DEFAULT 'manual'"),
        ("target_price", "REAL"),
        ("ceiling_price", "REAL"),
        ("first_ask_avg", "REAL"),
        ("awarded_kg", "REAL DEFAULT 0"),
        ("awarded_json", "TEXT"),
        ("savings_inr", "REAL DEFAULT 0"),
        ("received_at", "TEXT"),
    ],
}


def _migrate(conn: sqlite3.Connection) -> None:
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, ddl in cols:
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def init_db() -> None:
    """Create tables and indexes if they do not already exist (non-destructive for existing aquabandhu.db)."""
    conn = get_connection()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                role TEXT NOT NULL,
                email TEXT UNIQUE,
                phone TEXT,
                organization TEXT,
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS farms (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                name TEXT NOT NULL,
                location TEXT NOT NULL,
                state TEXT DEFAULT 'Andhra Pradesh',
                size_acres REAL,
                status TEXT DEFAULT 'Active',
                coords_lat REAL,
                coords_lng REAL,
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS ponds (
                id TEXT PRIMARY KEY,
                farm_id TEXT,
                pond_number TEXT NOT NULL,
                size_sqm REAL,
                species TEXT,
                status TEXT DEFAULT 'Growing',
                water_ph REAL,
                water_salinity_ppt REAL,
                water_o2_ppm REAL,
                water_temp_c REAL,
                stocking_date TEXT,
                expected_harvest_date TEXT
            );

            CREATE TABLE IF NOT EXISTS inventory (
                id TEXT PRIMARY KEY,
                product_code TEXT UNIQUE,
                name TEXT NOT NULL,
                species TEXT NOT NULL,
                total_kg REAL NOT NULL,
                available_kg REAL NOT NULL,
                reserved_kg REAL NOT NULL,
                location_id TEXT,
                location_name TEXT,
                avg_grade_size TEXT,
                temp_c REAL,
                image_url TEXT,
                last_updated TEXT
            );

            CREATE TABLE IF NOT EXISTS storage_locations (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                type TEXT NOT NULL,
                capacity_kg REAL NOT NULL,
                current_stock_kg REAL NOT NULL,
                temperature_c REAL NOT NULL,
                status TEXT DEFAULT 'Optimal',
                location TEXT
            );

            CREATE TABLE IF NOT EXISTS stock_history (
                id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                product_name TEXT NOT NULL,
                quantity_kg REAL NOT NULL,
                source_destination TEXT NOT NULL,
                reference TEXT NOT NULL,
                status TEXT DEFAULT 'Completed',
                timestamp TEXT
            );

            CREATE TABLE IF NOT EXISTS listings (
                id TEXT PRIMARY KEY,
                farm_id TEXT,
                farm_name TEXT,
                product_name TEXT NOT NULL,
                species TEXT NOT NULL,
                price_per_kg REAL NOT NULL,
                available_kg REAL NOT NULL,
                grade_size TEXT NOT NULL,
                location TEXT NOT NULL,
                min_order_kg REAL DEFAULT 50,
                image_url TEXT,
                status TEXT DEFAULT 'Active',
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                order_number TEXT UNIQUE NOT NULL,
                buyer_id TEXT NOT NULL,
                buyer_name TEXT NOT NULL,
                product_name TEXT NOT NULL,
                species TEXT NOT NULL,
                quantity_kg REAL NOT NULL,
                price_per_kg REAL NOT NULL,
                total_amount REAL NOT NULL,
                status TEXT NOT NULL,
                priority TEXT DEFAULT 'Normal',
                farm_id TEXT,
                warehouse_id TEXT,
                truck_id TEXT,
                eta TEXT,
                payment_verified INTEGER DEFAULT 0,
                quality_passed INTEGER DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS quality_inspections (
                id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL,
                inspector_name TEXT,
                sample_count_per_kg INTEGER,
                grade TEXT,
                freshness_score REAL,
                temperature_c REAL,
                result TEXT NOT NULL,
                notes TEXT,
                inspected_at TEXT
            );

            CREATE TABLE IF NOT EXISTS shipments (
                id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL,
                truck_number TEXT NOT NULL,
                truck_type TEXT DEFAULT 'Refrigerated 10T',
                driver_name TEXT,
                driver_phone TEXT,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                distance_km REAL,
                current_lat REAL,
                current_lng REAL,
                temp_c REAL,
                status TEXT DEFAULT 'In Transit',
                eta TEXT,
                started_at TEXT,
                delivered_at TEXT
            );

            CREATE TABLE IF NOT EXISTS tracking_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shipment_id TEXT NOT NULL,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                speed_kmh REAL,
                temp_c REAL,
                location_name TEXT,
                timestamp TEXT
            );

            CREATE TABLE IF NOT EXISTS market_prices (
                id TEXT PRIMARY KEY,
                species TEXT NOT NULL,
                product_name TEXT NOT NULL,
                market_price REAL NOT NULL,
                farm_gate_price REAL NOT NULL,
                global_price REAL NOT NULL,
                change_7d TEXT NOT NULL,
                trend TEXT NOT NULL,
                source TEXT DEFAULT 'APEDA & NFDB Live Exchange',
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS ai_agents (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                role TEXT NOT NULL,
                status TEXT NOT NULL,
                progress_pct INTEGER DEFAULT 0,
                current_task TEXT,
                last_metric TEXT,
                last_active TEXT
            );

            CREATE TABLE IF NOT EXISTS ai_activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_name TEXT NOT NULL,
                order_id TEXT,
                message TEXT NOT NULL,
                level TEXT DEFAULT 'INFO',
                timestamp TEXT
            );

            CREATE TABLE IF NOT EXISTS procurement_requests (
                id TEXT PRIMARY KEY,
                request_code TEXT UNIQUE,
                species TEXT NOT NULL,
                quantity_kg REAL NOT NULL,
                best_offer_price REAL,
                offers_count INTEGER,
                status TEXT DEFAULT 'Active',
                recommendation TEXT,
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS negotiation_rounds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id TEXT NOT NULL,
                supplier_id TEXT NOT NULL,
                supplier_name TEXT NOT NULL,
                round_no INTEGER NOT NULL,
                supplier_ask REAL NOT NULL,
                buyer_offer REAL NOT NULL,
                outcome TEXT NOT NULL,
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                entity TEXT NOT NULL,
                entity_id TEXT,
                details TEXT,
                timestamp TEXT
            );
            """
        )
        _migrate(conn)
        conn.executescript(INDEXES)
    finally:
        conn.close()

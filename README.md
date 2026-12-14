# Aqua Bandhu AI — Seafood Supply Chain Platform

Aqua Bandhu is an end-to-end seafood supply chain platform featuring two connected windows:
1. **Buyer Dashboard**: Marketplace, live stock verification, Buy Now orders, real-time tracking.
2. **Automation / AI Operations Dashboard**: 11 command center pages, 7-agent AI orchestration, warehouse management (Stock In / Stock Out).
3. **Split-Screen Sync**: Side-by-side live synchronized view.

## Quick Start

### Option 1: Double Click
Double click `start_app.bat` to launch the server.

### Option 2: Command Line
```powershell
cd C:\Users\kopan\Desktop\aqua-bandhu
.venv\Scripts\python.exe run.py
```

Then open your browser at:
**http://127.0.0.1:8000**

## Project Structure
- `app/`
  - `main.py`: FastAPI routes, WebSocket endpoint, GPS telemetry simulator
  - `services.py`: Transactional order placement, inventory reservations, harvest intake
  - `ai_engine.py`: Multi-agent orchestration engine
  - `event_bus.py`: Real-time WebSocket event broadcaster
  - `database.py`: SQLite schema and connection manager
  - `seed_data.py`: Initial datasets from references
- `static/`
  - `css/style.css`: Glassmorphic dark marine design system
  - `js/app.js`: Interactive frontend logic and modal controllers
  - `js/websocket.js`: Live WebSocket synchronization client
  - `assets/`: Approved seafood, truck, farmer, warehouse imagery
- `templates/`
  - `index.html`: Complete HTML application template
- `aquabandhu.db`: Persistent SQLite database
- `test_flow.py`: End-to-end verification script
- `run.py`: Application launcher

## Production notes

### Configuration (environment variables)
| Variable | Default | What it does |
|---|---|---|
| `AQUA_DB_PATH` | `aquabandhu.db` in the project folder | Database file to use |
| `AQUA_CORS_ORIGINS` | empty (same-origin only) | Comma-separated list of other websites allowed to call the API |
| `AQUA_WRITE_RATE_LIMIT` | `60` | Max POST requests per minute per client IP (`0` turns it off) |
| `AQUA_MAX_ORDER_KG` | `100000` | Largest quantity accepted in one order or stock movement |
| `AQUA_GPS_INTERVAL` | `6` | Seconds between GPS/temperature updates |
| `AQUA_SIM_TIME_SCALE` | `60` | Simulated minutes of driving per real second (60 means a 380 km trip takes about 7 minutes) |
| `AQUA_LOG_LEVEL` | `INFO` | Logging level |

### How stock moves
- **Order placed:** available stock moves to reserved, in the same transaction that creates the order, so two buyers can never buy the same kilos.
- **Truck dispatched:** reserved stock leaves the warehouse (total and storage stock go down).
- **Stock Out:** only available stock can be removed. Stock reserved for buyers is protected.
- **Stock In:** the storage location must exist and have room.
- The marketplace always shows exactly the inventory's available stock.

### Order life cycle
`CONFIRMED → PAID → QUALITY_CHECK → IN_TRANSIT → DELIVERED`. Each step only runs if the order is still in the state it expects. If the server restarts mid-way, unfinished orders are picked up again at startup. Trucks follow NH-16 and orders are marked delivered when the truck arrives.

### Tests
```bash
pip install -r requirements-dev.txt
pytest -q          # 20 API tests on a throwaway copy of the database
python test_flow.py  # with the server running
```

## Intelligence layer (expected outputs)

| Expected output | Where it lives | Where to see it |
| --- | --- | --- |
| Multi-agent orchestration framework | `app/ai_engine.py` (order chain), `app/orchestrator.py` (supply chain, planner timer, hand-offs) | Ops → More → AI Helpers, Home → Recent AI Updates, `GET /api/v1/ai/orchestrator` |
| Autonomous inventory optimization engine | `app/optimizer.py`: 30-day exponential-smoothing forecast, reorder point with 95% safety stock, EOQ order size, cold-room placement | Ops → More → Stock Planner, `GET /api/v1/optimizer/plan`, `POST /api/v1/optimizer/run` |
| Supplier-demand negotiation simulation | `app/negotiation.py`: Procurement Agent vs one Supplier Agent per farm, up to 6 rounds, cheapest deals win; won stock is received automatically | Ops → More → Supplier Deals, `POST /api/v1/procurement/negotiate`, `GET /api/v1/procurement` |
| Retail operations digital twin dashboard | `app/twin.py`: live mirror plus a day-by-day what-if simulation compared with normal conditions (never writes to the database) | Ops → More → What-If Twin, `GET /api/v1/twin/state`, `POST /api/v1/twin/simulate` |

Settings: `AQUA_AUTO_PROCUREMENT` (1 = buy automatically, 0 = advise only), `AQUA_PLANNER_INTERVAL` (seconds, default 60),
`AQUA_SUPPLY_LEAD_DAYS` (default 3), `AQUA_SUPPLY_ARRIVAL_S` (real seconds until won stock arrives, default 20).

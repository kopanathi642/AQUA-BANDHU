const ops = {
  tab: "overview",
  overview: null,
  inventory: null,
  orders: [],
  shipments: [],
  farms: [],
  agents: [],
  logs: [],
  procurement: [],
  prices: [],
  audit: [],
};

const fmtNum = (n) => Number(n || 0).toLocaleString("en-IN");
const fmtINR = (n) => `₹${Number(n || 0).toLocaleString("en-IN")}`;

function badgeCls(status = "") {
  const s = status.toUpperCase();
  if (["DELIVERED", "COMPLETED", "PASS", "ACTIVE", "OPTIMAL", "RUNNING"].includes(s)) return "b-ok";
  if (["IN_TRANSIT", "IN TRANSIT", "PAID", "MONITORING", "CONFIRMED"].includes(s)) return "b-info";
  if (["QUALITY_CHECK", "PACKED", "PENDING", "GROWING"].includes(s)) return "b-warn";
  return "b-err";
}

function sparkSVG(color = "#38bdf8", points = "0,22 25,18 50,20 75,11 100,14 125,6 150,9 180,3") {
  return `<svg class="spark" viewBox="0 0 180 28" preserveAspectRatio="none">
    <defs><linearGradient id="g-${color.replace('#','')}" x1="0" x2="0" y1="0" y2="1">
      <stop offset="0%" stop-color="${color}" stop-opacity="0.35"/><stop offset="100%" stop-color="${color}" stop-opacity="0"/>
    </linearGradient></defs>
    <polygon points="0,28 ${points} 180,28" fill="url(#g-${color.replace('#','')})"/>
    <polyline points="${points}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
}

function renderRouteMapSVG() {
  const nodes = [
    { name: "Visakhapatnam", x: 390, y: 48 },
    { name: "Kakinada", x: 315, y: 88 },
    { name: "Vijayawada", x: 225, y: 125 },
    { name: "Nellore", x: 165, y: 168 },
    { name: "Chennai Port", x: 125, y: 205 },
  ];
  const liveCount = ops.shipments.filter((s) => s.status === "In Transit").length;
  return `
  <div class="route-map-wrap">
    <svg class="route-svg" viewBox="0 0 500 235">
      <path d="M 390 48 Q 355 68 315 88 T 225 125 T 165 168 T 125 205" fill="none" stroke="rgba(56,189,248,0.22)" stroke-width="4"/>
      <path class="route-dash" d="M 390 48 Q 355 68 315 88 T 225 125 T 165 168 T 125 205" fill="none" stroke="#2dd4bf" stroke-width="2.2"/>
      ${nodes.map((n, i) => `
        <circle cx="${n.x}" cy="${n.y}" r="5" fill="${i === 0 || i === 4 ? '#38bdf8' : '#2dd4bf'}"/>
        <text x="${n.x + 12}" y="${n.y + 4}" fill="#d8edff" font-family="JetBrains Mono, monospace" font-size="10.5">${n.name}</text>
      `).join("")}
      <circle cx="270" cy="108" r="10" fill="rgba(45,212,191,0.28)" class="beacon-pulse"/>
      <circle cx="270" cy="108" r="5" fill="#fff"/>
      <text x="282" y="102" fill="#5eead4" font-family="JetBrains Mono, monospace" font-size="9.5" font-weight="700">AP-31-TC-4021 · -2.2°C</text>
      <circle cx="195" cy="146" r="10" fill="rgba(56,189,248,0.28)" class="beacon-pulse"/>
      <circle cx="195" cy="146" r="5" fill="#38bdf8"/>
      <text x="15" y="28" fill="#7ea3c4" font-family="JetBrains Mono, monospace" font-size="10">NH-16 COLD CORRIDOR · ${liveCount} TRUCKS ACTIVE</text>
    </svg>
  </div>`;
}

function toast(msg) {
  const wrap = document.getElementById("toast-container");
  if (!wrap) return;
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 4600);
}

async function apiJSON(url, opts) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try { detail = (await res.json()).detail || detail; } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

async function loadOpsData() {
  const [overview, inv, ord, ship, farms, ai, proc, prices, audit] = await Promise.all([
    apiJSON("/api/v1/overview"),
    apiJSON("/api/v1/inventory"),
    apiJSON("/api/v1/orders"),
    apiJSON("/api/v1/shipments"),
    apiJSON("/api/v1/farms"),
    apiJSON("/api/v1/ai/agents"),
    apiJSON("/api/v1/procurement"),
    apiJSON("/api/v1/market-prices"),
    apiJSON("/api/v1/audit-logs"),
  ]);
  ops.overview = overview;
  ops.inventory = inv;
  ops.orders = ord.orders || [];
  ops.shipments = ship.shipments || [];
  ops.farms = farms.farms || [];
  ops.agents = ai.agents || [];
  ops.logs = ai.logs || [];
  ops.procurement = proc.requests || [];
  ops.prices = prices.prices || [];
  ops.audit = audit.logs || [];

  document.getElementById("nav-orders-count").textContent = overview.kpis?.active_orders ?? 0;
  document.getElementById("nav-ship-count").textContent = overview.kpis?.active_shipments ?? 0;
  renderOps();
}

const TITLES = {
  overview: ["Command Overview", "Real-time supply chain telemetry & 7-agent AI stream"],
  orders: ["Orders Pipeline", "Synced live with the Buyer Seafood Market"],
  agents: ["7-Agent AI Mesh", "Autonomous orchestration across inventory, payment, QC & fleet"],
  inventory: ["Cold Storage & Harvest", "Stock In / Stock Out pushes live to Buyer storefront"],
  shipments: ["Cold-Chain Fleet & GPS", "Live reefer coordinates & temperature monitoring"],
  farms: ["Partner Farms & Ponds", "Coastal aquaculture zones feeding the platform"],
  procurement: ["Procurement Advisor", "AI-ranked farm offers & shortage planning"],
  prices: ["Market Exchange", "Regional, farm-gate & global seafood benchmarks"],
  audit: ["Audit & HACCP Ledger", "Compliance record of orders & warehouse movements"],
};

function renderOps() {
  const [title, sub] = TITLES[ops.tab] || TITLES.overview;
  document.getElementById("page-h2").textContent = title;
  document.getElementById("page-sub").textContent = sub;

  const el = document.getElementById("ops-content");
  const k = ops.overview?.kpis || {};

  if (ops.tab === "overview") {
    el.innerHTML = `
      <div class="ops-banner glow-card reveal">
        <img class="ken-burns" src="/static/assets/hero_ops.png" alt="Cold chain ocean logistics" />
        <div class="ops-banner-left">
          <div class="ops-banner-eyebrow">● AUTONOMOUS SUPPLY CHAIN ONLINE</div>
          <h3>7-Agent Cold-Chain Command Center</h3>
          <p>Connected live over WebSocket to the Buyer Seafood Market. Incoming orders trigger automated reservation, escrow checks, QC vision grading, and reefer dispatch.</p>
        </div>
        <div class="ops-banner-right">
          <div class="ops-status-box">
            <div class="big">${k.cold_chain_temp_c ?? -2.1}°C</div>
            <div class="sm">Fleet Avg Reefer Temp</div>
          </div>
        </div>
      </div>

      <div class="kpi-grid">
        <div class="kpi-card tilt-card reveal"><div class="kpi-lbl">Available Stock</div><div class="kpi-val" data-count-to="${k.available_quantity_kg || 0}" data-suffix=" kg">0</div><div class="kpi-sub">Total: ${fmtNum(k.total_stock_kg)} kg</div>${sparkSVG("#2dd4bf", "0,24 30,19 60,21 90,12 120,14 150,7 180,4")}</div>
        <div class="kpi-card tilt-card reveal"><div class="kpi-lbl">Active Orders</div><div class="kpi-val" data-count-to="${k.active_orders ?? 0}">0</div><div class="kpi-sub">${k.total_orders ?? 0} lifetime orders</div>${sparkSVG("#38bdf8", "0,20 30,16 60,18 90,10 120,13 150,5 180,6")}</div>
        <div class="kpi-card tilt-card reveal"><div class="kpi-lbl">Order Value</div><div class="kpi-val" data-count-to="${k.total_revenue || 0}" data-prefix="₹">₹0</div><div class="kpi-sub">Escrow verified</div>${sparkSVG("#34d399", "0,25 30,22 60,15 90,14 120,9 150,6 180,2")}</div>
        <div class="kpi-card tilt-card reveal"><div class="kpi-lbl">Storage Util</div><div class="kpi-val" data-count-to="${k.warehouse_utilization_pct ?? 0}" data-decimals="1" data-suffix="%">0%</div><div class="kpi-sub">4 coastal hubs</div>${sparkSVG("#fbbf24", "0,14 30,12 60,15 90,11 120,10 150,12 180,9")}</div>
      </div>

      <div class="two-col">
        <div class="panel">
          <div class="panel-head"><h3>Live Cold-Chain Route Corridor</h3><span class="badge b-ok">GPS LIVE</span></div>
          ${renderRouteMapSVG()}
          <div class="table-wrap">
            <table>
              <thead><tr><th>Order</th><th>Product</th><th>Qty</th><th>Status</th></tr></thead>
              <tbody>
                ${ops.orders.slice(0, 5).map((o) => `
                  <tr>
                    <td class="mono"><strong>#${o.order_number}</strong></td>
                    <td>${o.product_name}</td>
                    <td class="mono">${fmtNum(o.quantity_kg)} kg</td>
                    <td><span class="badge ${badgeCls(o.status)}">${o.status}</span></td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>
        </div>
        <div class="panel">
          <div class="panel-head"><h3>AI Orchestration Terminal</h3><span class="badge b-info">${k.active_agents ?? 7}/7 AGENTS</span></div>
          <div class="log-list">
            ${ops.logs.slice(0, 14).map((l) => `
              <div class="log-item ${l.level}">
                <div class="log-top"><strong>${l.agent_name}</strong><span>${l.timestamp || ""}</span></div>
                <div>${l.message}</div>
              </div>`).join("")}
          </div>
        </div>
      </div>`;
  } else if (ops.tab === "orders") {
    el.innerHTML = `
      <div class="panel">
        <h3>All Orders (Synced Live with Buyer Market)</h3>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Order</th><th>Buyer</th><th>Product</th><th>Qty</th><th>Total</th><th>Status</th><th>QC</th><th>Carrier</th></tr></thead>
            <tbody>
              ${ops.orders.map((o) => `
                <tr>
                  <td class="mono"><strong>#${o.order_number}</strong></td>
                  <td>${o.buyer_name}</td>
                  <td>${o.product_name}</td>
                  <td class="mono">${fmtNum(o.quantity_kg)} kg</td>
                  <td class="mono">${fmtINR(o.total_amount)}</td>
                  <td><span class="badge ${badgeCls(o.status)}">${o.status}</span></td>
                  <td>${o.quality_passed ? "PASS" : "Pending"}</td>
                  <td class="mono">${o.truck_id || "—"}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>`;
  } else if (ops.tab === "agents") {
    el.innerHTML = `
      <div class="grid-cards">
        ${ops.agents.map((a) => `
          <div class="sub-card tilt-card reveal">
            <div class="sub-head"><span class="sub-title">${a.name}</span><span class="badge ${badgeCls(a.status)}">${a.status}</span></div>
            <div class="sub-meta">${a.role}</div>
            <div style="font-size:12px;color:#dceeff">${a.current_task || ""}</div>
            <div class="progress"><div style="width:${a.progress_pct || 0}%"></div></div>
            <div class="log-top mono"><span>${a.last_metric || ""}</span><span>${a.progress_pct || 0}%</span></div>
          </div>`).join("")}
      </div>
      <div class="panel">
        <h3>Full Agent Terminal Stream</h3>
        <div class="log-list">
          ${ops.logs.slice(0, 30).map((l) => `
            <div class="log-item ${l.level}">
              <div class="log-top"><strong>${l.agent_name}</strong><span>${l.timestamp || ""}</span></div>
              <div>${l.message}</div>
            </div>`).join("")}
        </div>
      </div>`;
  } else if (ops.tab === "inventory") {
    const items = ops.inventory?.items || [];
    const locs = ops.inventory?.storage_locations || [];
    el.innerHTML = `
      <div class="two-col">
        <div class="panel">
          <h3>+ Harvest Intake (Stock In → Buyer Market)</h3>
          <form class="form-grid" onsubmit="submitStockIn(event)">
            <div class="field"><label>Product</label><select name="product_name">${items.map((i) => `<option value="${i.name}">${i.name}</option>`).join("")}</select></div>
            <div class="field"><label>Quantity (kg)</label><input type="number" name="quantity_kg" min="1" value="500" required /></div>
            <div class="field"><label>Farm Source</label><input type="text" name="farm_source" value="Farm - Kakinada" required /></div>
            <div class="field"><label>Storage</label><select name="storage_location_id">${locs.map((l) => `<option value="${l.id}">${l.name}</option>`).join("")}</select></div>
            <div class="field" style="justify-content:flex-end"><button class="btn-primary" type="submit">Record Stock In</button></div>
          </form>
        </div>
        <div class="panel">
          <h3>− Direct Dispatch (Stock Out)</h3>
          <form class="form-grid" onsubmit="submitStockOut(event)">
            <div class="field"><label>Product</label><select name="product_name">${items.map((i) => `<option value="${i.name}">${i.name}</option>`).join("")}</select></div>
            <div class="field"><label>Quantity (kg)</label><input type="number" name="quantity_kg" min="1" value="100" required /></div>
            <div class="field"><label>Destination</label><input type="text" name="destination" value="Export Cold Hub" required /></div>
            <div class="field" style="justify-content:flex-end"><button class="btn-danger" type="submit">Record Stock Out</button></div>
          </form>
        </div>
      </div>
      <div class="panel">
        <h3>Cold Storage Inventory</h3>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Product</th><th>Total</th><th>Available</th><th>Reserved</th><th>Temp</th><th>Location</th></tr></thead>
            <tbody>
              ${items.map((i) => `
                <tr>
                  <td><strong>${i.name}</strong></td>
                  <td class="mono">${fmtNum(i.total_kg)} kg</td>
                  <td class="mono" style="color:var(--green)">${fmtNum(i.available_kg)} kg</td>
                  <td class="mono" style="color:var(--amber)">${fmtNum(i.reserved_kg)} kg</td>
                  <td class="mono">${i.temp_c}°C</td>
                  <td>${i.location_name || ""}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>`;
  } else if (ops.tab === "shipments") {
    el.innerHTML = `
      <div class="panel">
        <div class="panel-head"><h3>Live NH-16 Coastal Corridor Telemetry</h3><span class="badge b-ok">ACTIVE</span></div>
        ${renderRouteMapSVG()}
      </div>
      <div class="grid-cards">
        ${ops.shipments.map((s) => `
          <div class="sub-card tilt-card reveal">
            <div class="sub-head"><span class="sub-title mono">${s.truck_number}</span><span class="badge ${badgeCls(s.status)}">${s.status}</span></div>
            <div class="sub-meta">${s.driver_name || ""} · ${s.truck_type || "Refrigerated"}</div>
            <div style="font-size:12px">${s.origin} → <strong>${s.destination}</strong></div>
            <div class="log-top mono" style="margin-top:4px">
              <span>${Number(s.current_lat || 0).toFixed(4)}, ${Number(s.current_lng || 0).toFixed(4)}</span>
              <span style="color:var(--cyan);font-weight:700">${s.temp_c}°C</span>
            </div>
            <div class="sub-meta">ETA: ${s.eta || ""}</div>
          </div>`).join("")}
      </div>`;
  } else if (ops.tab === "farms") {
    el.innerHTML = `
      <div class="grid-cards">
        ${ops.farms.map((f) => `
          <div class="sub-card tilt-card reveal">
            <div class="sub-head"><span class="sub-title">${f.name}</span><span class="badge b-ok">${f.status}</span></div>
            <div class="sub-meta">${f.location}</div>
            <div style="font-size:12px">Area: <strong>${f.size_acres} acres</strong> · Ponds: <strong>${(f.ponds || []).length}</strong></div>
          </div>`).join("")}
      </div>`;
  } else if (ops.tab === "procurement") {
    el.innerHTML = `
      <div class="panel">
        <h3>AI Procurement Recommendations</h3>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Code</th><th>Species</th><th>Qty</th><th>Best Offer</th><th>Status</th><th>Recommendation</th></tr></thead>
            <tbody>
              ${ops.procurement.map((p) => `
                <tr>
                  <td class="mono"><strong>${p.request_code}</strong></td>
                  <td>${p.species}</td>
                  <td class="mono">${fmtNum(p.quantity_kg)} kg</td>
                  <td class="mono">${fmtINR(p.best_offer_price)}/kg</td>
                  <td><span class="badge ${badgeCls(p.status)}">${p.status}</span></td>
                  <td>${p.recommendation || ""}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>`;
  } else if (ops.tab === "prices") {
    el.innerHTML = `
      <div class="panel">
        <h3>Seafood Market Exchange Rates</h3>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Product</th><th>Market</th><th>Farm Gate</th><th>Global</th><th>7d Change</th><th>Source</th></tr></thead>
            <tbody>
              ${ops.prices.map((m) => `
                <tr>
                  <td><strong>${m.product_name}</strong></td>
                  <td class="mono">${fmtINR(m.market_price)}/kg</td>
                  <td class="mono">${fmtINR(m.farm_gate_price)}/kg</td>
                  <td class="mono">${fmtINR(m.global_price)}/kg</td>
                  <td class="mono" style="color:${m.trend === "up" ? "var(--green)" : "var(--rose)"}">${m.change_7d}</td>
                  <td>${m.source}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>`;
  } else if (ops.tab === "audit") {
    el.innerHTML = `
      <div class="panel">
        <h3>Compliance & Audit Ledger</h3>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Actor</th><th>Action</th><th>Entity</th><th>Details</th><th>Time</th></tr></thead>
            <tbody>
              ${ops.audit.map((a) => `
                <tr>
                  <td><strong>${a.actor}</strong></td>
                  <td><span class="badge b-info">${a.action}</span></td>
                  <td>${a.entity}</td>
                  <td>${a.details}</td>
                  <td class="mono">${a.timestamp}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>`;
  }

  if (window.AquaFX) {
    window.AquaFX.attachTilt(".tilt-card");
    window.AquaFX.animateCounters(el);
    window.AquaFX.staggerReveal("#ops-content .reveal");
  }
}

window.submitStockIn = async function (e) {
  e.preventDefault();
  const fd = new FormData(e.target);
  try {
    const res = await apiJSON("/api/v1/inventory/harvest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        product_name: fd.get("product_name"),
        quantity_kg: Number(fd.get("quantity_kg")),
        farm_source: fd.get("farm_source"),
        storage_location_id: fd.get("storage_location_id"),
        grade_size: "30-40 pcs/kg",
      }),
    });
    toast(`Stock In ${res.result.reference} (+${fmtNum(res.result.quantity_added)} kg) pushed live to Buyer Market`);
    await loadOpsData();
  } catch (err) {
    toast(`Stock In error: ${err.message}`);
  }
};

window.submitStockOut = async function (e) {
  e.preventDefault();
  const fd = new FormData(e.target);
  try {
    const res = await apiJSON("/api/v1/inventory/stock-out", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        product_name: fd.get("product_name"),
        quantity_kg: Number(fd.get("quantity_kg")),
        destination: fd.get("destination"),
      }),
    });
    toast(`Stock Out ${res.result.reference} (-${fmtNum(res.result.quantity_removed)} kg) synced`);
    await loadOpsData();
  } catch (err) {
    toast(`Stock Out error: ${err.message}`);
  }
};

function connectWS() {
  const pill = document.getElementById("sync-pill");
  const txt = document.getElementById("sync-text");
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${window.location.host}/ws`);

  ws.onopen = () => { pill.classList.remove("offline"); txt.textContent = "SYNCED · BUYER WS"; };
  ws.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.type === "order_created") {
        toast(`New Buyer Order #${msg.data.order_number}: ${fmtNum(msg.data.quantity_kg)} kg ${msg.data.product_name}`);
        loadOpsData().catch(() => {});
      } else if (["order_updated", "inventory_updated", "refresh_all"].includes(msg.type)) {
        loadOpsData().catch(() => {});
      } else if (msg.type === "ai_log") {
        ops.logs.unshift(msg.data);
        if (ops.tab === "overview" || ops.tab === "agents") renderOps();
      } else if (msg.type === "gps_update" && ops.tab === "shipments") {
        (msg.data?.shipments || []).forEach((u) => {
          const s = ops.shipments.find((x) => x.id === u.shipment_id);
          if (s) { s.current_lat = u.lat; s.current_lng = u.lng; s.temp_c = u.temp_c; }
        });
        renderOps();
      }
    } catch (_) {}
  };
  ws.onclose = () => { pill.classList.add("offline"); txt.textContent = "RECONNECTING..."; setTimeout(connectWS, 2500); };
}

document.addEventListener("DOMContentLoaded", () => {
  if (window.AquaFX) window.AquaFX.initOceanCanvas("ocean-canvas");
  document.querySelectorAll(".side-btn").forEach((b) =>
    b.addEventListener("click", () => {
      document.querySelectorAll(".side-btn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      ops.tab = b.dataset.tab;
      renderOps();
    })
  );
  loadOpsData().catch((e) => toast(`Load error: ${e.message}`));
  connectWS();
});

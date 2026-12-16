const ops = {
  tab: "home",
  moreTab: "trucks",
  overview: null,
  inventory: null,
  orders: [],
  shipments: [],
  farms: [],
  agents: [],
  logs: [],
  prices: [],
  plan: null,
  deals: [],
  twinState: null,
  twinResult: null,
  twinInputs: { days: 30, demand_multiplier: 2, lead_time_days: 3, supplier_price_change_pct: 0, trucks: 3, auto_restock: true },
};

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const fmtNum = (n) => Number(n || 0).toLocaleString("en-IN");
const fmtINR = (n) => `₹${Number(n || 0).toLocaleString("en-IN")}`;

function friendlyStatus(status = "") {
  const s = status.toUpperCase();
  if (s === "DELIVERED" || s === "COMPLETED") return { label: "Delivered", cls: "b-ok", step: 4 };
  if (s === "IN_TRANSIT" || s === "IN TRANSIT") return { label: "On the Way", cls: "b-info", step: 3 };
  if (s === "QUALITY_CHECK" || s === "PACKED") return { label: "Quality Passed", cls: "b-info", step: 2 };
  if (s === "PAID") return { label: "Paid", cls: "b-warn", step: 1 };
  return { label: "Order Placed", cls: "b-warn", step: 0 };
}

function toast(msg) {
  const wrap = document.getElementById("toast-container");
  if (!wrap) return;
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 4500);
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
  const [overview, inv, ord, ship, farms, ai, prices] = await Promise.all([
    apiJSON("/api/v1/overview"),
    apiJSON("/api/v1/inventory"),
    apiJSON("/api/v1/orders"),
    apiJSON("/api/v1/shipments"),
    apiJSON("/api/v1/farms"),
    apiJSON("/api/v1/ai/agents"),
    apiJSON("/api/v1/market-prices"),
  ]);
  ops.overview = overview;
  ops.inventory = inv;
  ops.orders = ord.orders || [];
  ops.shipments = ship.shipments || [];
  ops.farms = farms.farms || [];
  ops.agents = ai.agents || [];
  ops.logs = ai.logs || [];
  ops.prices = prices.prices || [];

  document.getElementById("nav-orders-count").textContent = overview.kpis?.active_orders ?? 0;
  populateStockSelects();
  if (ops.tab === "more") await loadMoreData();
  renderPage();
}

async function loadMoreData() {
  if (ops.moreTab === "planner") ops.plan = await apiJSON("/api/v1/optimizer/plan");
  else if (ops.moreTab === "deals") ops.deals = (await apiJSON("/api/v1/procurement")).requests || [];
  else if (ops.moreTab === "twin") ops.twinState = await apiJSON("/api/v1/twin/state");
}

function populateStockSelects() {
  const items = ops.inventory?.items || [];
  const locs = ops.inventory?.storage_locations || [];
  const pOpts = items.map((i) => `<option value="${i.name}">${i.name}</option>`).join("");
  const lOpts = locs.map((l) => `<option value="${l.id}">${l.name}</option>`).join("");

  const mProd = document.getElementById("modal-product");
  const mLoc = document.getElementById("modal-location");
  if (mProd && !mProd.innerHTML) mProd.innerHTML = pOpts;
  if (mLoc && !mLoc.innerHTML) mLoc.innerHTML = lOpts;
}

window.switchTab = function (tab) {
  ops.tab = tab;
  document.querySelectorAll(".nav-pill").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  renderPage();
};

window.switchMoreTab = async function (sub) {
  ops.moreTab = sub;
  renderPage();
  try { await loadMoreData(); renderPage(); } catch (err) { toast(`Could not load: ${err.message}`); }
};

window.runPlanner = async function () {
  try {
    const res = await apiJSON("/api/v1/optimizer/run", { method: "POST" });
    const n = res.procurement_started.length;
    toast(n ? `Planner started ${n} supplier negotiation${n > 1 ? "s" : ""}` : "Planner run: no product needs restocking right now");
    ops.plan = res.plan;
    renderPage();
  } catch (err) { toast(`Planner failed: ${err.message}`); }
};

window.startDeal = async function (e) {
  e.preventDefault();
  const fd = new FormData(e.target);
  try {
    const res = await apiJSON("/api/v1/procurement/negotiate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ product_name: fd.get("product_name"), quantity_kg: Number(fd.get("quantity_kg")) }),
    });
    const r = res.request;
    toast(`${r.request_code}: ${r.status}${r.status.includes("warded") ? ` — stock arrives in about ${Math.round(res.arrives_in_s)} s` : ""}`);
    ops.deals = (await apiJSON("/api/v1/procurement")).requests || [];
    renderPage();
  } catch (err) { toast(`Could not start negotiation: ${err.message}`); }
};

window.captureTwin = function (form) {
  const fd = new FormData(form);
  ["days", "demand_multiplier", "lead_time_days", "supplier_price_change_pct", "trucks"].forEach((k) => { ops.twinInputs[k] = fd.get(k); });
  ops.twinInputs.auto_restock = fd.get("auto_restock") === "yes";
};

window.runTwin = async function (e) {
  e.preventDefault();
  const fd = new FormData(e.target);
  const body = {
    days: Number(fd.get("days")),
    demand_multiplier: Number(fd.get("demand_multiplier")),
    lead_time_days: Number(fd.get("lead_time_days")),
    supplier_price_change_pct: Number(fd.get("supplier_price_change_pct")),
    trucks: Number(fd.get("trucks")),
    auto_restock: fd.get("auto_restock") === "yes",
  };
  ops.twinInputs = body;
  try {
    ops.twinResult = await apiJSON("/api/v1/twin/simulate", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    renderPage();
  } catch (err) { toast(`Simulation failed: ${err.message}`); }
};

function statusBadge(status) {
  const cls = { "Restock now": "b-err", Watch: "b-warn", Overstock: "b-info", Healthy: "b-ok", "Near full": "b-err",
    Busy: "b-warn", "Room available": "b-ok", Awarded: "b-ok", Received: "b-ok", "Partially awarded": "b-warn",
    Receiving: "b-info", Negotiating: "b-info", "No deal": "b-err" }[status] || "b-info";
  return `<span class="badge ${cls}">${esc(status)}</span>`;
}

function renderPlanner() {
  const p = ops.plan;
  if (!p) return `<p class="card-desc">Loading the stock plan…</p>`;
  const s = p.summary;
  return `
    ${window.Aqua3D ? window.Aqua3D.renderMiniBot("command", "3D Inventory Optimizer Bot", "Automatically checks reorder points, safety stock, and EOQ to prevent stockouts.") : ""}
    <div class="simple-grid">
      <div class="simple-card"><div class="simple-card-top"><h4>Restock now</h4>${statusBadge("Restock now")}</div><p><strong>${s.restock_now}</strong> product(s) below their reorder point</p></div>
      <div class="simple-card"><div class="simple-card-top"><h4>Watch</h4>${statusBadge("Watch")}</div><p><strong>${s.watch}</strong> product(s) getting close</p></div>
      <div class="simple-card"><div class="simple-card-top"><h4>Overstock</h4>${statusBadge("Overstock")}</div><p><strong>${s.overstock}</strong> product(s) with more than 60 days of stock</p></div>
      <div class="simple-card"><div class="simple-card-top"><h4>Next 7 days</h4><span class="badge b-info">Forecast</span></div><p><strong>${fmtNum(s.forecast_7d_kg)} kg</strong> expected buyer demand</p></div>
    </div>
    <div class="card-head" style="margin-top:16px">
      <div class="card-desc">Forecast from the last ${p.settings.window_days} days of real orders · supply takes ${p.settings.lead_time_days} days · 95% safety stock · planned ${esc(p.generated_at)}</div>
      <button class="btn-primary btn-shimmer" onclick="runPlanner()">Run planner now</button>
    </div>
    <div class="table-wrap">
      <table>
        <thead><tr><th>Seafood</th><th>Available</th><th>Forecast / day</th><th>Days left</th><th>Reorder point</th><th>Best order size</th><th>Status</th><th>Advice</th></tr></thead>
        <tbody>
          ${p.products.map((x) => `
            <tr>
              <td><strong>${esc(x.product_name)}</strong></td>
              <td>${fmtNum(x.available_kg)} kg</td>
              <td>${fmtNum(x.forecast_daily_kg)} kg</td>
              <td>${x.days_of_cover ?? "—"}</td>
              <td>${fmtNum(x.reorder_point_kg)} kg</td>
              <td>${fmtNum(x.eoq_kg)} kg</td>
              <td>${statusBadge(x.status)}</td>
              <td style="color:var(--ink-2)">${esc(x.reason)}</td>
            </tr>`).join("")}
        </tbody>
      </table>
    </div>
    <h3 style="margin:18px 0 10px">Cold rooms</h3>
    <div class="table-wrap">
      <table>
        <thead><tr><th>Room</th><th>Used</th><th>Free</th><th>Level</th><th>Status</th></tr></thead>
        <tbody>
          ${p.locations.map((l) => `
            <tr>
              <td><strong>${esc(l.name)}</strong></td>
              <td>${fmtNum(l.used_kg)} kg</td>
              <td>${fmtNum(l.free_kg)} kg</td>
              <td><div class="bar"><div style="width:${Math.min(100, l.utilization_pct)}%"></div></div></td>
              <td>${statusBadge(l.status)}</td>
            </tr>`).join("")}
        </tbody>
      </table>
    </div>
    <h3 style="margin:18px 0 10px">What the optimizer recommends</h3>
    <div class="feed-list">
      ${(p.actions.length ? p.actions : ["Every product is above its reorder point. Nothing to buy right now."]).map((a) => `
        <div class="feed-item"><div class="feed-dot INFO"></div><div><div class="feed-msg">${esc(a)}</div></div></div>`).join("")}
    </div>`;
}

function renderDeals() {
  const items = ops.inventory?.items || [];
  const rows = (r) => {
    if (!r.rounds || !r.rounds.length) return "";
    return `
      <div class="table-wrap" style="margin-top:10px">
        <table>
          <thead><tr><th>Supplier</th><th>Round</th><th>Farm asks</th><th>We offer</th><th>Result</th></tr></thead>
          <tbody>
            ${r.rounds.map((x) => `
              <tr>
                <td>${esc(x.supplier_name)}</td>
                <td>${x.round_no}</td>
                <td>${fmtINR(x.supplier_ask)}/kg</td>
                <td>${fmtINR(x.buyer_offer)}/kg</td>
                <td>${esc(x.outcome)}</td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>`;
  };
  return `
    ${window.Aqua3D ? window.Aqua3D.renderMiniBot("negotiator", "3D Supplier Negotiation Bot", "Bargains live with every partner farm over up to 6 rounds to win the lowest price.") : ""}
    <form class="form-stack" onsubmit="startDeal(event)" style="display:grid;grid-template-columns:2fr 1fr auto;gap:12px;align-items:end">
      <div class="field"><label>Buy which seafood?</label><select name="product_name">${items.map((i) => `<option value="${esc(i.name)}">${esc(i.name)}</option>`).join("")}</select></div>
      <div class="field"><label>How many kg?</label><input type="number" name="quantity_kg" min="1" value="500" required /></div>
      <button class="btn-primary btn-shimmer" type="submit">Start negotiation</button>
    </form>
    <p class="card-desc" style="margin:10px 0 16px">Our Procurement Agent bargains with one Supplier Agent per partner farm over up to 6 rounds, then buys from the cheapest deals. Won stock arrives in cold storage by itself.</p>
    <div class="order-list">
      ${ops.deals.map((r, i) => `
        <div class="order-card">
          <div class="order-top">
            <div>
              <div class="order-title">${esc(r.request_code)} · ${esc(r.species)} (${fmtNum(r.quantity_kg)} kg)</div>
              <div class="order-sub">${esc(r.recommendation || "")}</div>
              <div class="order-sub">${r.target_price ? `Opened at ${fmtINR(r.target_price)}/kg · limit ${fmtINR(r.ceiling_price)}/kg · ` : ""}Started by: ${esc(r.trigger_source || "earlier record")} · ${esc(r.created_at || "")}</div>
            </div>
            ${statusBadge(r.status)}
          </div>
          ${r.rounds && r.rounds.length ? `<details ${i === 0 ? "open" : ""}><summary class="link-btn" style="cursor:pointer;margin-top:8px">Show every round (${r.rounds.length})</summary>${rows(r)}</details>` : ""}
        </div>`).join("") || `<p class="card-desc">No purchases yet.</p>`}
    </div>`;
}

function renderTwin() {
  const st = ops.twinState;
  const t = ops.twinInputs;
  const r = ops.twinResult;
  const live = st ? `
    <div class="simple-grid">
      <div class="simple-card"><div class="simple-card-top"><h4>Orders right now</h4><span class="badge b-info">Live</span></div>
        <p>Placed ${st.order_stages.CONFIRMED} · Paid ${st.order_stages.PAID} · Quality ${st.order_stages.QUALITY_CHECK}</p>
        <p>On the way ${st.order_stages.IN_TRANSIT} · Delivered ${st.order_stages.DELIVERED}</p></div>
      <div class="simple-card"><div class="simple-card-top"><h4>Trucks</h4><span class="badge b-info">Live</span></div>
        <p><strong>${st.trucks_on_road.length}</strong> deliveries on the road · ${st.fleet_size} trucks in the fleet</p>
        <p>${st.trucks_on_road.slice(0, 3).map((x) => `${esc(x.truck_number)} → #${esc(x.order_number)}`).join("<br>") || "All trucks at the depot"}</p></div>
      <div class="simple-card"><div class="simple-card-top"><h4>Cold rooms</h4><span class="badge b-info">Live</span></div>
        ${st.locations.map((l) => `<p>${esc(l.name)}: <strong>${l.utilization_pct}%</strong></p>`).join("")}</div>
      <div class="simple-card"><div class="simple-card-top"><h4>AI agents</h4><span class="badge b-info">Live</span></div>
        <p><strong>${st.agents.length}</strong> agents</p>
        <p>${st.products.filter((p) => p.status === "Restock now").length} product(s) waiting to restock</p></div>
    </div>` : `<p class="card-desc">Loading the live copy…</p>`;

  const field = (name, label, value, attrs) => `<div class="field"><label>${label}</label><input type="number" name="${name}" value="${value}" ${attrs} required /></div>`;
  const form = `
    <form class="form-stack" onsubmit="runTwin(event)" oninput="captureTwin(this)" style="display:grid;grid-template-columns:repeat(3,1fr);gap:12px;align-items:end;margin-top:18px">
      ${field("days", "Days to simulate", t.days, 'min="7" max="90" step="1"')}
      ${field("demand_multiplier", "Demand (× normal)", t.demand_multiplier, 'min="0.1" max="5" step="0.1"')}
      ${field("lead_time_days", "Supply time (days)", t.lead_time_days, 'min="1" max="14" step="1"')}
      ${field("supplier_price_change_pct", "Supplier price change (%)", t.supplier_price_change_pct, 'min="-50" max="100" step="1"')}
      ${field("trucks", "Trucks available", t.trucks, 'min="1" max="20" step="1"')}
      <div class="field"><label>Automatic restocking</label><select name="auto_restock"><option value="yes" ${t.auto_restock ? "selected" : ""}>On</option><option value="no" ${t.auto_restock ? "" : "selected"}>Off</option></select></div>
      <button class="btn-primary btn-shimmer" type="submit" style="grid-column:1/-1">Run what-if simulation</button>
    </form>`;

  let result = "";
  if (r) {
    const b = r.baseline, s = r.scenario;
    const line = (label, key, fmt) => `<tr><td>${label}</td><td>${fmt(b[key])}</td><td><strong>${fmt(s[key])}</strong></td></tr>`;
    const kg = (v) => `${fmtNum(v)} kg`, pct = (v) => `${v}%`, n = (v) => fmtNum(v);
    const maxStock = Math.max(1, ...r.daily.map((d) => d.stock_kg));
    const pts = r.daily.map((d, i) => `${(i / Math.max(1, r.daily.length - 1)) * 600},${110 - (d.stock_kg / maxStock) * 100}`).join(" ");
    result = `
      <h3 style="margin:20px 0 10px">Result: normal conditions vs your scenario</h3>
      <div class="feed-list">
        ${r.insights.map((x) => `<div class="feed-item"><div class="feed-dot WARNING"></div><div><div class="feed-msg">${esc(x)}</div></div></div>`).join("")}
      </div>
      <div class="table-wrap" style="margin-top:12px">
        <table>
          <thead><tr><th>Measure</th><th>Normal</th><th>Your scenario</th></tr></thead>
          <tbody>
            ${line("Sales", "revenue_inr", fmtINR)}
            ${line("Buying cost", "purchase_cost_inr", fmtINR)}
            ${line("Orders filled", "fill_rate_pct", pct)}
            ${line("Missed sales", "lost_sales_kg", kg)}
            ${line("Missed sales value", "lost_revenue_inr", fmtINR)}
            ${line("Restock orders", "restock_orders", n)}
            ${line("Peak cold-room use", "peak_storage_pct", pct)}
            ${line("Average truck use", "avg_fleet_utilization_pct", pct)}
            ${line("Most stock waiting for a truck", "max_waiting_for_truck_kg", kg)}
          </tbody>
        </table>
      </div>
      <h3 style="margin:18px 0 10px">Stock in the warehouse, day by day</h3>
      <svg viewBox="0 0 600 120" preserveAspectRatio="none" style="width:100%;height:120px" role="img" aria-label="Total stock over the simulated days">
        <polyline points="${pts}" fill="none" stroke="var(--navy)" stroke-width="2" vector-effect="non-scaling-stroke" />
      </svg>
      <div class="table-wrap" style="margin-top:12px">
        <table>
          <thead><tr><th>Seafood</th><th>Start</th><th>End</th><th>Sold</th><th>Missed</th><th>Days sold out</th><th>Restocks</th></tr></thead>
          <tbody>
            ${r.products.map((x) => `<tr><td><strong>${esc(x.product_name)}</strong></td><td>${fmtNum(x.start_kg)} kg</td><td>${fmtNum(x.end_kg)} kg</td><td>${fmtNum(x.sold_kg)} kg</td><td>${fmtNum(x.lost_kg)} kg</td><td>${x.stockout_days}</td><td>${x.restock_orders}</td></tr>`).join("")}
          </tbody>
        </table>
      </div>`;
  }
  return `${window.Aqua3D ? window.Aqua3D.renderMiniBot("command", "3D Digital Twin Simulator", "Test demand surges, price shifts, or fewer trucks without touching live stock.") : ""}${live}${form}${result}`;
}

function renderOrderCard(o) {
  const st = friendlyStatus(o.status);
  const steps = ["Placed", "Paid", "Quality OK", "On the Way", "Delivered"];
  return `
    <div class="order-card reveal">
      <div class="order-top">
        <div>
          <div class="order-title">Order #${o.order_number} · ${o.product_name} (${fmtNum(o.quantity_kg)} kg)</div>
          <div class="order-sub">${o.buyer_name} · Total: <strong>${fmtINR(o.total_amount)}</strong> · Truck: ${o.truck_id || "Assigning soon"}</div>
        </div>
        <span class="badge ${st.cls}">${st.label}</span>
      </div>
      <div class="stepper">
        ${steps.map((label, i) => `
          <div class="step ${i < st.step ? 'done' : i === st.step ? 'active' : ''}">
            <div class="step-dot">${i < st.step ? '✓' : i + 1}</div>
            <div class="step-lbl">${label}</div>
          </div>`).join("")}
      </div>
    </div>`;
}

function renderPage() {
  const root = document.getElementById("ops-root");
  const k = ops.overview?.kpis || {};

  if (ops.tab === "home") {
    root.innerHTML = `
      <section class="hero-3d-wrap reveal">
        <div style="position:relative;z-index:2">
          <div style="font-size:11px;font-weight:700;letter-spacing:0.8px;text-transform:uppercase;color:#5eead4;margin-bottom:8px">● 7 AI BOTS &amp; DUAL 3D FLEET LIVE</div>
          <h2 style="font-family:'Plus Jakarta Sans',sans-serif;font-size:28px;font-weight:800;letter-spacing:-0.6px;margin-bottom:8px">Welcome back to Operations</h2>
          <p style="font-size:13.8px;color:rgba(232,244,255,0.86);max-width:520px;margin-bottom:18px">Your autonomous 3D bots monitor stock, bargain with farms, verify quality, and guide refrigerated trucks &amp; cargo vessels live with the Buyer site.</p>
          <div class="welcome-actions">
            <button class="btn-primary btn-shimmer" style="background:#ffffff;color:#0b2545" onclick="openStockModal()">+ Add New Stock</button>
            <button class="btn-outline" style="background:rgba(255,255,255,0.12);color:#fff;border-color:rgba(255,255,255,0.28)" onclick="switchTab('orders')">View All Orders</button>
          </div>
        </div>
        <div class="hero-3d-mascot">
          <div class="hero-3d-mascot-frame">
            <img src="/static/assets/bot_command.jpg" alt="3D AI Command Bot" />
          </div>
          <span class="mascot-chip">AI Ops Bot · Online</span>
        </div>
      </section>

      ${window.Aqua3D ? window.Aqua3D.renderTransportStage(ops.shipments) : ""}

      <section class="kpi-grid">
        <div class="kpi-card reveal">
          <div class="kpi-icon ic-teal"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/></svg></div>
          <div class="kpi-lbl">Stock Ready to Sell</div>
          <div class="kpi-val" data-count-to="${k.available_quantity_kg || 0}" data-suffix=" kg">0</div>
          <div class="kpi-sub">Live on the Buyer website</div>
        </div>
        <div class="kpi-card reveal">
          <div class="kpi-icon ic-blue"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><rect x="8" y="2" width="8" height="4" rx="1"/></svg></div>
          <div class="kpi-lbl">Open Orders</div>
          <div class="kpi-val" data-count-to="${k.active_orders ?? 0}">0</div>
          <div class="kpi-sub">${k.total_orders ?? 0} total orders so far</div>
        </div>
        <div class="kpi-card reveal">
          <div class="kpi-icon ic-green"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="1" y="3" width="15" height="13"/><polygon points="16 8 20 8 23 11 23 16 16 16 16 8"/><circle cx="5.5" cy="18.5" r="2.5"/><circle cx="18.5" cy="18.5" r="2.5"/></svg></div>
          <div class="kpi-lbl">Trucks on the Road</div>
          <div class="kpi-val" data-count-to="${k.active_shipments ?? 0}">0</div>
          <div class="kpi-sub">Chilled at ${k.cold_chain_temp_c ?? -2.1}°C</div>
        </div>
        <div class="kpi-card reveal">
          <div class="kpi-icon ic-amber"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg></div>
          <div class="kpi-lbl">Total Sales</div>
          <div class="kpi-val" data-count-to="${k.total_revenue || 0}" data-prefix="₹">₹0</div>
          <div class="kpi-sub">All verified orders</div>
        </div>
      </section>

      <section class="two-col">
        <div class="card reveal">
          <div class="card-head">
            <div><h3>Latest Buyer Orders</h3><div class="card-desc">Orders placed on the Buyer website appear here automatically.</div></div>
            <button class="link-btn" onclick="switchTab('orders')">See all →</button>
          </div>
          <div class="order-list">
            ${ops.orders.slice(0, 4).map(renderOrderCard).join("")}
          </div>
        </div>

        <div class="card reveal">
          <div class="card-head">
            <div><h3>Recent AI Updates</h3><div class="card-desc">Our automated helpers handle checks &amp; dispatch for you.</div></div>
          </div>
          <div class="feed-list">
            ${ops.logs.slice(0, 7).map((l) => `
              <div class="feed-item">
                <div class="feed-dot ${l.level}"></div>
                <div>
                  <div class="feed-msg">${l.message}</div>
                  <div class="feed-meta">${l.agent_name} · ${l.timestamp || "Just now"}</div>
                </div>
              </div>`).join("")}
          </div>
        </div>
      </section>`;
  } else if (ops.tab === "orders") {
    root.innerHTML = `
      <div class="card reveal">
        <div class="card-head">
          <div><h3>All Orders</h3><div class="card-desc">Easy step-by-step progress for every buyer order.</div></div>
        </div>
        <div class="order-list">
          ${ops.orders.map(renderOrderCard).join("")}
        </div>
      </div>`;
  } else if (ops.tab === "stock") {
    const items = ops.inventory?.items || [];
    const locs = ops.inventory?.storage_locations || [];
    root.innerHTML = `
      <div class="two-col">
        <div class="card reveal">
          <div><h3>Add Stock (New Harvest)</h3><div class="card-desc">New stock shows up on the Buyer website right away.</div></div>
          <form class="form-stack" onsubmit="submitStockIn(event)">
            <div class="field"><label>Seafood Item</label><select name="product_name">${items.map((i) => `<option value="${i.name}">${i.name}</option>`).join("")}</select></div>
            <div class="field"><label>How many kg?</label><input type="number" name="quantity_kg" min="1" value="500" required /></div>
            <div class="field"><label>From which farm?</label><input type="text" name="farm_source" value="Farm - Kakinada" required /></div>
            <div class="field"><label>Where to store?</label><select name="storage_location_id">${locs.map((l) => `<option value="${l.id}">${l.name}</option>`).join("")}</select></div>
            <button class="btn-primary btn-shimmer" type="submit">+ Add to Storage</button>
          </form>
        </div>

        <div class="card reveal">
          <div><h3>Remove Stock (Send Out)</h3><div class="card-desc">Log a manual dispatch outside regular buyer orders.</div></div>
          <form class="form-stack" onsubmit="submitStockOut(event)">
            <div class="field"><label>Seafood Item</label><select name="product_name">${items.map((i) => `<option value="${i.name}">${i.name}</option>`).join("")}</select></div>
            <div class="field"><label>How many kg?</label><input type="number" name="quantity_kg" min="1" value="100" required /></div>
            <div class="field"><label>Where is it going?</label><input type="text" name="destination" value="Export Hub" required /></div>
            <button class="btn-danger" type="submit">− Remove from Storage</button>
          </form>
        </div>
      </div>

      <div class="card reveal">
        <div><h3>What's in Cold Storage Right Now</h3><div class="card-desc">Available quantities update automatically whenever buyers order.</div></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Seafood</th><th>Available</th><th>Reserved</th><th>Level</th><th>Temp</th><th>Location</th></tr></thead>
            <tbody>
              ${items.map((i) => {
                const pct = i.total_kg ? Math.min(100, Math.round((i.available_kg / i.total_kg) * 100)) : 0;
                return `
                <tr>
                  <td><strong>${i.name}</strong></td>
                  <td style="color:var(--green);font-weight:700">${fmtNum(i.available_kg)} kg</td>
                  <td>${fmtNum(i.reserved_kg)} kg</td>
                  <td><div class="bar"><div style="width:${pct}%"></div></div></td>
                  <td>${i.temp_c}°C</td>
                  <td>${i.location_name || ""}</td>
                </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
      </div>`;
  } else if (ops.tab === "more") {
    let body = "";
    if (ops.moreTab === "trucks") {
      body = `
        ${window.Aqua3D ? `<div style="margin-bottom:16px">${window.Aqua3D.renderTransportStage(ops.shipments)}</div>` : ""}
        <div class="simple-grid">
          ${ops.shipments.map((s) => `
            <div class="simple-card">
              <div class="simple-card-top"><h4>${s.truck_number}</h4><span class="badge b-info">${s.status}</span></div>
              <p><strong>Driver:</strong> ${s.driver_name || "Assigned"}</p>
              <p><strong>Route:</strong> ${s.origin} → ${s.destination}</p>
              <p><strong>Temp:</strong> ${s.temp_c}°C · <strong>ETA:</strong> ${s.eta || "Soon"}</p>
            </div>`).join("")}
        </div>`;
    } else if (ops.moreTab === "farms") {
      body = `
        <div class="simple-grid">
          ${ops.farms.map((f) => `
            <div class="simple-card">
              <div class="simple-card-top"><h4>${f.name}</h4><span class="badge b-ok">${f.status}</span></div>
              <p>${f.location}</p>
              <p><strong>${f.size_acres} acres</strong> · ${(f.ponds || []).length} active ponds</p>
            </div>`).join("")}
        </div>`;
    } else if (ops.moreTab === "prices") {
      body = `
        <div class="table-wrap">
          <table>
            <thead><tr><th>Product</th><th>Market</th><th>Farm Gate</th><th>Global</th><th>7d Change</th></tr></thead>
            <tbody>
              ${ops.prices.map((p) => `
                <tr>
                  <td><strong>${p.product_name}</strong></td>
                  <td>${fmtINR(p.market_price)}/kg</td>
                  <td>${fmtINR(p.farm_gate_price)}/kg</td>
                  <td>${fmtINR(p.global_price)}/kg</td>
                  <td style="font-weight:700;color:${p.trend === 'up' ? 'var(--green)' : 'var(--rose)'}">${p.change_7d}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>`;
    } else if (ops.moreTab === "helpers") {
      body = window.Aqua3D ? window.Aqua3D.renderBotSquad(ops.agents) : `
        <div class="simple-grid">
          ${ops.agents.map((a) => `
            <div class="simple-card">
              <div class="simple-card-top"><h4>${a.name}</h4><span class="badge b-ok">${a.status}</span></div>
              <p>${a.role}</p>
              <p style="color:var(--ink-2)"><strong>Now:</strong> ${a.current_task || "Monitoring"}</p>
              ${a.last_metric ? `<p style="color:var(--ink-2)">${esc(a.last_metric)}</p>` : ""}
            </div>`).join("")}
        </div>`;
    } else if (ops.moreTab === "planner") {
      body = renderPlanner();
    } else if (ops.moreTab === "deals") {
      body = renderDeals();
    } else if (ops.moreTab === "twin") {
      body = renderTwin();
    }

    root.innerHTML = `
      <div class="card reveal">
        <div class="card-head">
          <div><h3>More Details</h3><div class="card-desc">Trucks, farms, prices, AI helpers, stock planning, supplier deals and the what-if twin.</div></div>
          <div class="sub-tabs">
            <button class="sub-tab ${ops.moreTab === 'trucks' ? 'active' : ''}" onclick="switchMoreTab('trucks')">Delivery Trucks</button>
            <button class="sub-tab ${ops.moreTab === 'farms' ? 'active' : ''}" onclick="switchMoreTab('farms')">Farms</button>
            <button class="sub-tab ${ops.moreTab === 'prices' ? 'active' : ''}" onclick="switchMoreTab('prices')">Prices</button>
            <button class="sub-tab ${ops.moreTab === 'helpers' ? 'active' : ''}" onclick="switchMoreTab('helpers')">AI Helpers</button>
            <button class="sub-tab ${ops.moreTab === 'planner' ? 'active' : ''}" onclick="switchMoreTab('planner')">Stock Planner</button>
            <button class="sub-tab ${ops.moreTab === 'deals' ? 'active' : ''}" onclick="switchMoreTab('deals')">Supplier Deals</button>
            <button class="sub-tab ${ops.moreTab === 'twin' ? 'active' : ''}" onclick="switchMoreTab('twin')">What-If Twin</button>
          </div>
        </div>
        ${body}
      </div>`;
  }

  if (window.AquaFX) {
    window.AquaFX.animateCounters(root);
    window.AquaFX.staggerReveal("#ops-root .reveal");
  }
}

window.openStockModal = function () {
  document.getElementById("stock-modal").classList.add("open");
};

window.closeStockModal = function () {
  document.getElementById("stock-modal").classList.remove("open");
};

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
    window.closeStockModal();
    toast(`Added +${fmtNum(res.result.quantity_added)} kg of ${res.result.product_name} — now live on Buyer site!`);
    await loadOpsData();
  } catch (err) {
    toast(`Could not add stock: ${err.message}`);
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
    toast(`Removed ${fmtNum(res.result.quantity_removed)} kg of ${res.result.product_name}`);
    await loadOpsData();
  } catch (err) {
    toast(`Could not remove stock: ${err.message}`);
  }
};

function connectWS() {
  const chip = document.getElementById("sync-chip");
  const txt = document.getElementById("sync-text");
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${window.location.host}/ws`);

  ws.onopen = () => { chip.classList.remove("offline"); txt.textContent = "Live Sync Connected"; };
  ws.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.type === "order_created") {
        toast(`New Buyer Order #${msg.data.order_number} (${fmtNum(msg.data.quantity_kg)} kg ${msg.data.product_name})`);
        loadOpsData().catch(() => {});
      } else if (["order_updated", "inventory_updated", "refresh_all"].includes(msg.type)) {
        loadOpsData().catch(() => {});
      } else if (msg.type === "ai_log") {
        ops.logs.unshift(msg.data);
        if (ops.tab === "home") renderPage();
      }
    } catch (_) {}
  };
  ws.onclose = () => { chip.classList.add("offline"); txt.textContent = "Reconnecting..."; setTimeout(connectWS, 2500); };
}

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".nav-pill").forEach((b) =>
    b.addEventListener("click", () => switchTab(b.dataset.tab))
  );
  loadOpsData().catch((e) => toast(`Could not load data: ${e.message}`));
  connectWS();
});

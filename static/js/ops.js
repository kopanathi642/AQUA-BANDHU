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
};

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
  renderPage();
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

window.switchMoreTab = function (sub) {
  ops.moreTab = sub;
  renderPage();
};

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
      <section class="welcome-bar reveal">
        <div>
          <h2>Welcome back to Operations</h2>
          <p>Everything is running smoothly and connected live to the Buyer website.</p>
        </div>
        <div class="welcome-actions">
          <button class="btn-primary btn-shimmer" onclick="openStockModal()">+ Add New Stock</button>
          <button class="btn-outline" onclick="switchTab('orders')">View All Orders</button>
        </div>
      </section>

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
      body = `
        <div class="simple-grid">
          ${ops.agents.map((a) => `
            <div class="simple-card">
              <div class="simple-card-top"><h4>${a.name}</h4><span class="badge b-ok">${a.status}</span></div>
              <p>${a.role}</p>
              <p style="color:var(--ink-2)"><strong>Now:</strong> ${a.current_task || "Monitoring"}</p>
            </div>`).join("")}
        </div>`;
    }

    root.innerHTML = `
      <div class="card reveal">
        <div class="card-head">
          <div><h3>More Details</h3><div class="card-desc">Trucks, partner farms, market prices, and automated helpers.</div></div>
          <div class="sub-tabs">
            <button class="sub-tab ${ops.moreTab === 'trucks' ? 'active' : ''}" onclick="switchMoreTab('trucks')">Delivery Trucks</button>
            <button class="sub-tab ${ops.moreTab === 'farms' ? 'active' : ''}" onclick="switchMoreTab('farms')">Farms</button>
            <button class="sub-tab ${ops.moreTab === 'prices' ? 'active' : ''}" onclick="switchMoreTab('prices')">Prices</button>
            <button class="sub-tab ${ops.moreTab === 'helpers' ? 'active' : ''}" onclick="switchMoreTab('helpers')">AI Helpers</button>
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

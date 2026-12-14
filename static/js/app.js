const state = {
  mode: "split",
  opsTab: "overview",
  selectedListing: null,
  marketplace: [],
  overview: null,
  inventory: null,
  orders: [],
  farms: [],
  shipments: [],
  agents: [],
  aiLogs: [],
  procurement: [],
  marketPrices: [],
  auditLogs: [],
};

const speciesEmoji = (name = "") => {
  const n = name.toLowerCase();
  if (n.includes("prawn") || n.includes("shrimp")) return "🦐";
  if (n.includes("crab")) return "🦀";
  if (n.includes("lobster")) return "🦞";
  if (n.includes("squid") || n.includes("octopus")) return "🦑";
  return "🐟";
};

const statusBadge = (status = "") => {
  const s = status.toUpperCase();
  if (["DELIVERED", "COMPLETED", "PASS", "ACTIVE", "OPTIMAL", "RUNNING"].includes(s)) return "badge-success";
  if (["IN_TRANSIT", "IN TRANSIT", "PAID", "MONITORING", "CONFIRMED"].includes(s)) return "badge-info";
  if (["QUALITY_CHECK", "PACKED", "PENDING", "NEEDS APPROVAL", "GROWING"].includes(s)) return "badge-warn";
  return "badge-danger";
};

const fmtNum = (n) => Number(n || 0).toLocaleString("en-IN");
const fmtINR = (n) => `₹${Number(n || 0).toLocaleString("en-IN")}`;

function toast(message) {
  const wrap = document.getElementById("toast-container");
  if (!wrap) return;
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = message;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function fetchJSON(url, opts) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    let errText = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      errText = data.detail || errText;
    } catch (_) {}
    throw new Error(errText);
  }
  return res.json();
}

async function loadAll() {
  const [overview, market, inv, ord, farms, ship, ai, proc, prices, audit] = await Promise.all([
    fetchJSON("/api/v1/overview"),
    fetchJSON("/api/v1/marketplace"),
    fetchJSON("/api/v1/inventory"),
    fetchJSON("/api/v1/orders"),
    fetchJSON("/api/v1/farms"),
    fetchJSON("/api/v1/shipments"),
    fetchJSON("/api/v1/ai/agents"),
    fetchJSON("/api/v1/procurement"),
    fetchJSON("/api/v1/market-prices"),
    fetchJSON("/api/v1/audit-logs"),
  ]);

  state.overview = overview;
  state.marketplace = market.listings || [];
  state.inventory = inv;
  state.orders = ord.orders || [];
  state.farms = farms.farms || [];
  state.shipments = ship.shipments || [];
  state.agents = ai.agents || [];
  state.aiLogs = ai.logs || [];
  state.procurement = proc.requests || [];
  state.marketPrices = prices.prices || [];
  state.auditLogs = audit.logs || [];

  renderBuyer();
  renderOps();
}

function renderBuyer() {
  const marketEl = document.getElementById("buyer-marketplace");
  if (marketEl) {
    marketEl.innerHTML = state.marketplace
      .map(
        (item) => `
      <div class="product-card">
        <div class="product-thumb">
          <div class="product-emoji">${speciesEmoji(item.product_name)}</div>
          <span class="stock-pill">${fmtNum(item.available_kg)} kg avail</span>
        </div>
        <div class="product-body">
          <div class="product-name">${item.product_name}</div>
          <div class="product-meta">${item.farm_name || "Verified Farm"} · ${item.location}</div>
          <div class="product-meta">${item.grade_size}</div>
          <div class="product-footer">
            <div class="price">${fmtINR(item.price_per_kg)}<span style="font-size:11px;color:var(--text-muted)">/kg</span></div>
            <button class="btn btn-primary" onclick="openBuyModal('${item.id}')">Buy Now</button>
          </div>
        </div>
      </div>`
      )
      .join("");
  }

  const ordEl = document.getElementById("buyer-orders-body");
  if (ordEl) {
    ordEl.innerHTML = state.orders
      .slice(0, 10)
      .map(
        (o) => `
      <tr>
        <td><strong>#${o.order_number}</strong></td>
        <td>${o.product_name}</td>
        <td>${fmtNum(o.quantity_kg)} kg</td>
        <td>${fmtINR(o.total_amount)}</td>
        <td><span class="badge ${statusBadge(o.status)}">${o.status}</span></td>
        <td>${o.truck_id || "—"}</td>
      </tr>`
      )
      .join("");
  }
}

function renderOps() {
  const container = document.getElementById("ops-content");
  if (!container) return;

  const k = state.overview?.kpis || {};
  switch (state.opsTab) {
    case "overview":
      container.innerHTML = `
        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label">Available Stock</div>
            <div class="kpi-value">${fmtNum(k.available_quantity_kg)} kg</div>
            <div class="kpi-sub">Total: ${fmtNum(k.total_stock_kg)} kg</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Active Orders</div>
            <div class="kpi-value">${k.active_orders ?? 0}</div>
            <div class="kpi-sub">${k.total_orders ?? 0} total orders</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Order Volume</div>
            <div class="kpi-value">${fmtINR(k.total_revenue)}</div>
            <div class="kpi-sub">Escrow verified</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Cold Storage Util</div>
            <div class="kpi-value">${k.warehouse_utilization_pct ?? 0}%</div>
            <div class="kpi-sub">Avg temp ${k.cold_chain_temp_c ?? -2.1}°C</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">AI Agents Online</div>
            <div class="kpi-value">${k.active_agents ?? 0} / 7</div>
            <div class="kpi-sub">${k.active_shipments ?? 0} shipments live</div>
          </div>
        </div>
        <div class="section-title"><span>Live AI Orchestration Feed</span></div>
        <div class="log-list">
          ${state.aiLogs
            .slice(0, 10)
            .map(
              (l) => `
            <div class="log-item ${l.level}">
              <div class="log-head"><strong>${l.agent_name}</strong><span>${l.timestamp || ""}</span></div>
              <div>${l.message}</div>
            </div>`
            )
            .join("")}
        </div>`;
      break;

    case "agents":
      container.innerHTML = `
        <div class="section-title"><span>7-Agent AI Supply Chain Mesh</span></div>
        <div class="agent-grid">
          ${state.agents
            .map(
              (a) => `
            <div class="agent-card">
              <div class="agent-top">
                <div class="agent-name">${a.name}</div>
                <span class="badge ${statusBadge(a.status)}">${a.status}</span>
              </div>
              <div class="product-meta">${a.role}</div>
              <div style="font-size:11.5px;color:#cfe7ff">${a.current_task || ""}</div>
              <div class="progress-bar"><div class="progress-fill" style="width:${a.progress_pct || 0}%"></div></div>
              <div class="log-head"><span>${a.last_metric || ""}</span><span>${a.progress_pct || 0}%</span></div>
            </div>`
            )
            .join("")}
        </div>
        <div class="section-title"><span>Recent Agent Events</span></div>
        <div class="log-list">
          ${state.aiLogs
            .slice(0, 20)
            .map(
              (l) => `
            <div class="log-item ${l.level}">
              <div class="log-head"><strong>${l.agent_name}</strong><span>${l.timestamp || ""}</span></div>
              <div>${l.message}</div>
            </div>`
            )
            .join("")}
        </div>`;
      break;

    case "inventory":
      const invItems = state.inventory?.items || [];
      const locs = state.inventory?.storage_locations || [];
      container.innerHTML = `
        <div class="section-title"><span>Harvest Intake (Stock In)</span></div>
        <form class="form-grid" onsubmit="submitHarvest(event)">
          <div class="field">
            <label>Product</label>
            <select name="product_name">
              ${invItems.map((i) => `<option value="${i.name}">${i.name}</option>`).join("")}
            </select>
          </div>
          <div class="field">
            <label>Quantity (kg)</label>
            <input type="number" name="quantity_kg" min="1" value="500" required />
          </div>
          <div class="field">
            <label>Farm Source</label>
            <input type="text" name="farm_source" value="Farm - Kakinada" required />
          </div>
          <div class="field">
            <label>Storage Location</label>
            <select name="storage_location_id">
              ${locs.map((l) => `<option value="${l.id}">${l.name}</option>`).join("")}
            </select>
          </div>
          <div class="field" style="justify-content:flex-end">
            <button type="submit" class="btn btn-primary">+ Record Stock In</button>
          </div>
        </form>
        <div class="section-title"><span>Cold Storage Inventory</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Product</th><th>Total</th><th>Available</th><th>Reserved</th><th>Temp</th><th>Location</th></tr></thead>
            <tbody>
              ${invItems
                .map(
                  (i) => `
                <tr>
                  <td><strong>${i.name}</strong></td>
                  <td>${fmtNum(i.total_kg)} kg</td>
                  <td style="color:var(--success)">${fmtNum(i.available_kg)} kg</td>
                  <td style="color:var(--warning)">${fmtNum(i.reserved_kg)} kg</td>
                  <td>${i.temp_c}°C</td>
                  <td>${i.location_name || ""}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;
      break;

    case "orders":
      container.innerHTML = `
        <div class="section-title"><span>All Orders Pipeline</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Order</th><th>Buyer</th><th>Product</th><th>Qty</th><th>Total</th><th>Status</th><th>QC</th><th>Carrier</th></tr></thead>
            <tbody>
              ${state.orders
                .map(
                  (o) => `
                <tr>
                  <td><strong>#${o.order_number}</strong></td>
                  <td>${o.buyer_name}</td>
                  <td>${o.product_name}</td>
                  <td>${fmtNum(o.quantity_kg)} kg</td>
                  <td>${fmtINR(o.total_amount)}</td>
                  <td><span class="badge ${statusBadge(o.status)}">${o.status}</span></td>
                  <td>${o.quality_passed ? "✅ PASS" : "Pending"}</td>
                  <td>${o.truck_id || "—"}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;
      break;

    case "shipments":
      container.innerHTML = `
        <div class="section-title"><span>Cold Chain Shipments & Live GPS</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Truck</th><th>Driver</th><th>Route</th><th>Coords</th><th>Temp</th><th>Status</th><th>ETA</th></tr></thead>
            <tbody>
              ${state.shipments
                .map(
                  (s) => `
                <tr>
                  <td><strong>${s.truck_number}</strong></td>
                  <td>${s.driver_name || ""}</td>
                  <td>${s.origin} → ${s.destination}</td>
                  <td>${Number(s.current_lat || 0).toFixed(4)}, ${Number(s.current_lng || 0).toFixed(4)}</td>
                  <td style="color:var(--accent)">${s.temp_c}°C</td>
                  <td><span class="badge ${statusBadge(s.status)}">${s.status}</span></td>
                  <td>${s.eta || ""}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;
      break;

    case "farms":
      container.innerHTML = `
        <div class="section-title"><span>Partner Aquaculture Farms</span></div>
        <div class="agent-grid">
          ${state.farms
            .map(
              (f) => `
            <div class="agent-card">
              <div class="agent-top">
                <div class="agent-name">${f.name}</div>
                <span class="badge badge-success">${f.status}</span>
              </div>
              <div class="product-meta">${f.location} · ${f.size_acres} acres</div>
              <div style="font-size:11.5px;color:#cfe7ff">Ponds: ${(f.ponds || []).length} active</div>
            </div>`
            )
            .join("")}
        </div>`;
      break;

    case "procurement":
      container.innerHTML = `
        <div class="section-title"><span>AI Procurement Recommendations</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Code</th><th>Species</th><th>Qty</th><th>Best Offer</th><th>Status</th><th>Recommendation</th></tr></thead>
            <tbody>
              ${state.procurement
                .map(
                  (p) => `
                <tr>
                  <td><strong>${p.request_code}</strong></td>
                  <td>${p.species}</td>
                  <td>${fmtNum(p.quantity_kg)} kg</td>
                  <td>${fmtINR(p.best_offer_price)}/kg</td>
                  <td><span class="badge ${statusBadge(p.status)}">${p.status}</span></td>
                  <td>${p.recommendation || ""}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;
      break;

    case "prices":
      container.innerHTML = `
        <div class="section-title"><span>Live Seafood Market Prices</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Product</th><th>Market</th><th>Farm Gate</th><th>Global</th><th>7d Change</th><th>Source</th></tr></thead>
            <tbody>
              ${state.marketPrices
                .map(
                  (m) => `
                <tr>
                  <td><strong>${m.product_name}</strong></td>
                  <td>${fmtINR(m.market_price)}/kg</td>
                  <td>${fmtINR(m.farm_gate_price)}/kg</td>
                  <td>${fmtINR(m.global_price)}/kg</td>
                  <td style="color:${m.trend === "up" ? "var(--success)" : "var(--danger)"}">${m.change_7d}</td>
                  <td>${m.source}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;
      break;

    case "audit":
      container.innerHTML = `
        <div class="section-title"><span>Compliance & Audit Ledger</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Actor</th><th>Action</th><th>Entity</th><th>Details</th><th>Time</th></tr></thead>
            <tbody>
              ${state.auditLogs
                .map(
                  (a) => `
                <tr>
                  <td><strong>${a.actor}</strong></td>
                  <td><span class="badge badge-info">${a.action}</span></td>
                  <td>${a.entity}</td>
                  <td>${a.details}</td>
                  <td>${a.timestamp}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;
      break;
  }
}

window.openBuyModal = function (listingId) {
  const item = state.marketplace.find((l) => l.id === listingId);
  if (!item) return;
  state.selectedListing = item;
  document.getElementById("modal-product-title").textContent = `Buy ${item.product_name}`;
  document.getElementById("modal-product-meta").textContent = `${fmtINR(item.price_per_kg)}/kg · ${fmtNum(item.available_kg)} kg available`;
  document.getElementById("modal-qty").value = Math.min(200, item.available_kg);
  document.getElementById("buy-modal").classList.add("open");
};

window.closeBuyModal = function () {
  document.getElementById("buy-modal").classList.remove("open");
  state.selectedListing = null;
};

window.confirmBuyOrder = async function (event) {
  event.preventDefault();
  if (!state.selectedListing) return;
  const qty = Number(document.getElementById("modal-qty").value);
  const buyer = document.getElementById("modal-buyer").value.trim() || "Dubai Seafood LLC";
  try {
    const res = await fetchJSON("/api/v1/orders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        listing_id: state.selectedListing.id,
        quantity_kg: qty,
        buyer_name: buyer,
        buyer_id: "usr_buyer_dubai",
      }),
    });
    toast(`Order #${res.order.order_number} placed! AI pipeline orchestrating...`);
    window.closeBuyModal();
    await loadAll();
  } catch (err) {
    toast(`Order failed: ${err.message}`);
  }
};

window.submitHarvest = async function (event) {
  event.preventDefault();
  const fd = new FormData(event.target);
  const payload = {
    product_name: fd.get("product_name"),
    quantity_kg: Number(fd.get("quantity_kg")),
    farm_source: fd.get("farm_source"),
    storage_location_id: fd.get("storage_location_id"),
    grade_size: "30-40 pcs/kg",
    notes: "UI harvest intake",
  };
  try {
    const res = await fetchJSON("/api/v1/inventory/harvest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast(`Stock In recorded: ${res.result.reference} (+${fmtNum(res.result.quantity_added)} kg)`);
    await loadAll();
  } catch (err) {
    toast(`Stock In failed: ${err.message}`);
  }
};

function setupControls() {
  document.querySelectorAll(".view-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".view-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const mode = btn.dataset.mode;
      const ws = document.getElementById("workspace");
      ws.className = `workspace mode-${mode}`;
      state.mode = mode;
    });
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.opsTab = btn.dataset.tab;
      renderOps();
    });
  });
}

document.addEventListener("DOMContentLoaded", () => {
  setupControls();
  loadAll().catch((err) => toast(`Load error: ${err.message}`));

  if (window.AquaWS) {
    window.AquaWS.onMessage((msg) => {
      if (["order_created", "order_updated", "inventory_updated", "refresh_all"].includes(msg.type)) {
        loadAll().catch(() => {});
      } else if (msg.type === "ai_log") {
        state.aiLogs.unshift(msg.data);
        if (state.opsTab === "overview" || state.opsTab === "agents") {
          renderOps();
        }
      } else if (msg.type === "gps_update" && state.opsTab === "shipments") {
        const updates = msg.data?.shipments || [];
        updates.forEach((u) => {
          const s = state.shipments.find((x) => x.id === u.shipment_id);
          if (s) {
            s.current_lat = u.lat;
            s.current_lng = u.lng;
            s.temp_c = u.temp_c;
          }
        });
        renderOps();
      }
    });
    window.AquaWS.start();
  }
});

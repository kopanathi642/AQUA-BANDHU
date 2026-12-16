const buyerState = {
  tab: "market",
  category: "all",
  search: "",
  listings: [],
  orders: [],
  prices: [],
  kpis: {},
  selectedListing: null,
};

const fmtNum = (n) => Number(n || 0).toLocaleString("en-IN");
const fmtINR = (n) => `₹${Number(n || 0).toLocaleString("en-IN")}`;
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// This demo buyer site is signed in as one buyer organization; it only shows that buyer's own orders.
const BUYER_ID = "usr_buyer_dubai";
const ACTIVE_STATUSES = ["CONFIRMED", "PAID", "QUALITY_CHECK", "PACKED", "IN_TRANSIT"];

function fmtTemp(t) {
  const n = Number(t);
  return Number.isFinite(n) ? `${n > 0 ? "+" : ""}${n.toFixed(1)}°C` : "—";
}

function gradeLabel(gradeSize = "") {
  // "Grade: A | Size: 30-40 pcs/kg" -> { grade: "Grade A", size: "30-40 pcs/kg" }
  const parts = Object.fromEntries(String(gradeSize).split("|").map((p) => p.split(":").map((x) => x.trim())).filter((p) => p.length === 2));
  return { grade: parts.Grade ? `Grade ${parts.Grade}` : "Graded lot", size: parts.Size || "" };
}

function canBuy(item) {
  const avail = Number(item.available_kg || 0);
  const min = Number(item.min_order_kg || 1);
  if (item.status !== "Active" || avail <= 0) return { ok: false, label: "Sold Out" };
  if (avail < min) return { ok: false, label: `Only ${fmtNum(avail)} kg left` };
  return { ok: true, label: "Buy Now" };
}

const STATUS_TEXT = {
  CONFIRMED: "Confirmed", PAID: "Escrow Paid", QUALITY_CHECK: "QC Passed", PACKED: "QC Passed",
  IN_TRANSIT: "In Transit", DELIVERED: "Delivered", COMPLETED: "Delivered", CANCELLED: "Cancelled",
};
const statusText = (s = "") => STATUS_TEXT[s.toUpperCase()] || s;

function getCategory(name = "") {
  const n = name.toLowerCase();
  if (n.includes("prawn") || n.includes("shrimp")) return "prawns";
  if (n.includes("crab") || n.includes("lobster") || n.includes("squid")) return "shellfish";
  return "fish";
}

function getFallbackPhoto(name = "") {
  const n = name.toLowerCase();
  if (n.includes("tiger")) return "/static/assets/tiger_prawns.jpg";
  if (n.includes("prawn")) return "/static/assets/vannamei_prawns.jpg";
  if (n.includes("crab")) return "/static/assets/blue_crab.jpg";
  if (n.includes("seabass")) return "/static/assets/seabass.jpg";
  if (n.includes("pomfret")) return "/static/assets/pomfret.jpg";
  return "/static/assets/tilapia.jpg";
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

async function loadBuyerData() {
  const [market, orders, overview] = await Promise.all([
    apiJSON("/api/v1/marketplace"),
    apiJSON(`/api/v1/orders?buyer_id=${encodeURIComponent(BUYER_ID)}`),
    apiJSON("/api/v1/overview"),
  ]);
  buyerState.listings = market.listings || [];
  buyerState.prices = market.market_prices || [];
  buyerState.orders = orders.orders || [];
  buyerState.kpis = overview.kpis || {};
  renderAll();
}

function renderAll() {
  const sStock = document.getElementById("stat-stock");
  const sOrd = document.getElementById("stat-orders");
  const sTemp = document.getElementById("stat-temp");
  const sList = document.getElementById("stat-listings");
  sStock.dataset.countTo = Number(buyerState.kpis.available_quantity_kg || 0);
  sStock.dataset.suffix = " kg";
  sOrd.dataset.countTo = buyerState.orders.filter((o) => ACTIVE_STATUSES.includes(String(o.status).toUpperCase())).length;
  sTemp.dataset.countTo = Number(buyerState.kpis.cold_chain_temp_c ?? -2.1);
  sTemp.dataset.decimals = "1";
  sTemp.dataset.suffix = "°C";
  sList.dataset.countTo = buyerState.listings.filter((l) => canBuy(l).ok).length;
  const trustTemp = document.getElementById("trust-temp");
  if (trustTemp) trustTemp.textContent = `${fmtTemp(buyerState.kpis.cold_chain_temp_c ?? -2.1)} Cold Chain`;
  if (window.AquaFX) window.AquaFX.animateCounters(document.querySelector(".glass-stats"));

  renderTicker();
  renderMarketplace();
  renderOrders();
  renderPrices();
}

function renderTicker() {
  const track = document.getElementById("ticker-track");
  if (!track || !buyerState.prices.length) return;
  const items = [
    "<span>APEDA LIVE INDEX</span>",
    ...buyerState.prices.map((p) => `<span>${esc(p.product_name)} ${fmtINR(p.market_price)}/kg <span class="${p.trend === "up" ? "ticker-up" : "ticker-dn"}">${esc(p.change_7d)}</span></span>`),
    `<span>Avg Fleet Temp <span class="ticker-up">${fmtTemp(buyerState.kpis.cold_chain_temp_c ?? -2.1)}</span></span>`,
  ].join("");
  track.innerHTML = items + items;   // twice, so the scrolling loop is seamless
}

function renderMarketplace() {
  const grid = document.getElementById("market-grid");
  const q = buyerState.search.toLowerCase().trim();
  const filtered = buyerState.listings.filter((item) => {
    const matchCat = buyerState.category === "all" || getCategory(item.product_name) === buyerState.category;
    const matchQ =
      !q ||
      item.product_name.toLowerCase().includes(q) ||
      (item.species || "").toLowerCase().includes(q) ||
      (item.location || "").toLowerCase().includes(q) ||
      (item.farm_name || "").toLowerCase().includes(q);
    return matchCat && matchQ;
  });

  if (!filtered.length) {
    grid.innerHTML = `<div class="section-card" style="grid-column:1/-1;text-align:center;color:var(--muted)">No seafood lots match your current filter.</div>`;
    return;
  }

  grid.innerHTML = filtered
    .map((item) => {
      const imgUrl = item.image_url || getFallbackPhoto(item.product_name);
      // Share of this lot still free to buy (the rest is reserved for orders already placed).
      const lotTotal = Number(item.lot_total_kg || 0);
      const pct = lotTotal > 0 ? Math.max(0, Math.min(100, Math.round((item.available_kg / lotTotal) * 100))) : 0;
      const g = gradeLabel(item.grade_size);
      const buy = canBuy(item);
      return `
      <article class="product-card tilt-card reveal">
        <div class="photo-wrap">
          <img src="${imgUrl}" alt="${item.product_name}" loading="lazy" onerror="this.src='/static/assets/vannamei_prawns.jpg'" />
          <div class="photo-overlay"></div>
          <div class="photo-badges">
            <span class="frost-pill">${fmtTemp(item.storage_temp_c)} ${Number(item.storage_temp_c) > 0 ? "Live Chilled" : "Cold Chain"}</span>
            <span class="live-stock-pill">${fmtNum(item.available_kg)} kg</span>
          </div>
          <div class="photo-caption">
            <span>${esc(item.location)}</span>
            <span class="grade">${esc(g.grade)}</span>
          </div>
        </div>
        <div class="card-body">
          <div>
            <div class="card-title">${item.product_name}</div>
            <div class="card-species">${item.species}</div>
          </div>
          <div class="meta-row">
            <span class="meta-chip">${item.farm_name || "Verified Farm"}</span>
            ${g.size ? `<span class="meta-chip">${esc(g.size)}</span>` : ""}
            <span class="meta-chip">Min ${fmtNum(item.min_order_kg || 50)} kg</span>
          </div>
          <div class="stock-bar-wrap">
            <div class="stock-bar-top"><span>Lot Availability · ${fmtNum(item.available_kg)} of ${fmtNum(lotTotal)} kg</span><span>${pct}%</span></div>
            <div class="stock-bar"><div class="stock-bar-fill" style="width:${pct}%"></div></div>
          </div>
          <div class="card-footer">
            <div>
              <span class="price-val">${fmtINR(item.price_per_kg)}</span>
              <span class="price-unit">per kg · FOB</span>
            </div>
            ${buy.ok
              ? `<button class="btn-buy btn-shimmer" onclick="openCheckout('${esc(item.id)}')">Buy Now</button>`
              : `<button class="btn-buy" disabled style="opacity:.55;cursor:not-allowed">${buy.label}</button>`}
          </div>
        </div>
      </article>`;
    })
    .join("");

  if (window.AquaFX) {
    window.AquaFX.attachTilt(".product-card");
    window.AquaFX.staggerReveal("#market-grid .reveal");
  }
}

function getStepIndex(status = "") {
  const s = status.toUpperCase();
  if (s === "DELIVERED" || s === "COMPLETED") return 4;
  if (s === "IN_TRANSIT") return 3;
  if (s === "QUALITY_CHECK" || s === "PACKED") return 2;
  if (s === "PAID") return 1;
  return 0;
}

function renderOrders() {
  const stage = document.getElementById("buyer-transport-stage");
  if (stage && window.Aqua3D) {
    stage.innerHTML = window.Aqua3D.renderTransportStage(
      buyerState.orders.filter((o) => o.status === "IN_TRANSIT").map((o) => ({ truck_number: o.truck_id || "AP-31-TC-4021", status: "In Transit", temp_c: -2.1 }))
    );
  }
  const wrap = document.getElementById("order-track-list");
  const steps = ["Confirmed", "Escrow Paid", "QC Passed", "In Transit", "Delivered"];

  if (!buyerState.orders.length) {
    wrap.innerHTML = `<div style="text-align:center;color:var(--muted);padding:24px">No orders yet. Pick a lot in the Marketplace to place your first order.</div>`;
    return;
  }
  wrap.innerHTML = buyerState.orders
    .map((o) => {
      const idx = getStepIndex(o.status);
      const badgeCls = idx >= 4 ? "badge-success" : idx >= 2 ? "badge-info" : "badge-warn";
      return `
      <div class="order-track-card reveal">
        <div class="ot-head">
          <div>
            <div class="ot-title">Order #${o.order_number} · ${o.product_name} (${fmtNum(o.quantity_kg)} kg)</div>
            <div class="ot-meta">${esc(o.buyer_name)} · Total <strong>${fmtINR(o.total_amount)}</strong> · Carrier ${esc(o.truck_id || "Assigning")} · ${idx >= 4 ? "Delivered" : `ETA ${esc(o.eta || "Pending")}`}</div>
          </div>
          <span class="badge ${badgeCls}">${esc(statusText(o.status))}</span>
        </div>
        <div class="stepper">
          ${steps
            .map((label, i) => {
              const cls = i < idx ? "done" : i === idx ? "active" : "";
              return `
              <div class="step-node ${cls}">
                <div class="step-circle">${i < idx ? "✓" : i + 1}</div>
                <div class="step-label">${label}</div>
              </div>`;
            })
            .join("")}
        </div>
      </div>`;
    })
    .join("");
  if (window.AquaFX) {
    window.AquaFX.staggerReveal("#view-orders .reveal");
  }
}

function renderPrices() {
  const tbody = document.getElementById("prices-body");
  tbody.innerHTML = buyerState.prices
    .map(
      (p) => `
    <tr>
      <td><strong>${p.product_name}</strong></td>
      <td>${fmtINR(p.market_price)}/kg</td>
      <td>${fmtINR(p.farm_gate_price)}/kg</td>
      <td>${fmtINR(p.global_price)}/kg</td>
      <td style="font-weight:700;color:${p.trend === "up" ? "var(--success)" : "var(--danger)"}">${p.change_7d}</td>
      <td>${p.source}</td>
    </tr>`
    )
    .join("");
}

function switchTab(tab) {
  buyerState.tab = tab;
  document.querySelectorAll(".nav-pill").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.getElementById("view-market").classList.toggle("hidden", tab !== "market");
  document.getElementById("view-orders").classList.toggle("hidden", tab !== "orders");
  document.getElementById("view-prices").classList.toggle("hidden", tab !== "prices");
  if (window.AquaFX) window.AquaFX.staggerReveal(".reveal");
}

window.openCheckout = function (id) {
  const item = buyerState.listings.find((l) => l.id === id);
  if (!item) return;
  buyerState.selectedListing = item;
  document.getElementById("co-photo").src = item.image_url || getFallbackPhoto(item.product_name);
  document.getElementById("co-title").textContent = `${item.product_name}`;
  document.getElementById("co-meta").textContent = `${item.farm_name || "Verified Farm"} · ${fmtINR(item.price_per_kg)}/kg · ${fmtNum(item.available_kg)} kg available`;
  if (!canBuy(item).ok) { toast(`${item.product_name}: ${canBuy(item).label}`); return; }
  const qtyInput = document.getElementById("co-qty");
  qtyInput.min = item.min_order_kg || 1;
  qtyInput.value = Math.max(item.min_order_kg || 1, Math.min(200, item.available_kg));
  qtyInput.max = item.available_kg;
  updateSummaryTotal();
  document.getElementById("checkout-modal").classList.add("open");
};

window.setQuickQty = function (val) {
  if (!buyerState.selectedListing) return;
  const l = buyerState.selectedListing;
  document.getElementById("co-qty").value = Math.max(Number(l.min_order_kg || 1), Math.min(val, l.available_kg));
  updateSummaryTotal();
};

window.closeCheckout = function () {
  document.getElementById("checkout-modal").classList.remove("open");
  buyerState.selectedListing = null;
};

function updateSummaryTotal() {
  if (!buyerState.selectedListing) return;
  const qty = Number(document.getElementById("co-qty").value || 0);
  const sub = qty * Number(buyerState.selectedListing.price_per_kg);
  document.getElementById("co-sub").textContent = fmtINR(sub);
  document.getElementById("co-total").textContent = fmtINR(sub);
}

window.submitOrder = async function (event) {
  event.preventDefault();
  if (!buyerState.selectedListing) return;
  const qty = Number(document.getElementById("co-qty").value);
  const buyerName = document.getElementById("co-buyer").value.trim() || "Dubai Seafood LLC";
  try {
    const res = await apiJSON("/api/v1/orders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        listing_id: buyerState.selectedListing.id,
        quantity_kg: qty,
        buyer_name: buyerName,
        buyer_id: "usr_buyer_dubai",
      }),
    });
    window.closeCheckout();
    toast(`Order #${res.order.order_number} confirmed — dispatched live to Operations Console`);
    switchTab("orders");
    await loadBuyerData();
  } catch (err) {
    toast(`Order failed: ${err.message}`);
  }
};

function connectWS() {
  const chip = document.getElementById("sync-chip");
  const txt = document.getElementById("sync-text");
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${window.location.host}/ws`);

  ws.onopen = () => {
    chip.classList.remove("offline");
    txt.textContent = "Live Sync Connected";
  };

  ws.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.type === "inventory_updated") {
        toast(`Inventory updated: +${fmtNum(msg.data.quantity_added || 0)} kg ${msg.data.product_name}`);
        loadBuyerData().catch(() => {});
      } else if (msg.type === "order_updated") {
        if (buyerState.orders.some((o) => o.id === msg.data.order_id)) {
          toast(`Order #${msg.data.order_number}: ${statusText(msg.data.status)}`);
        }
        loadBuyerData().catch(() => {});
      } else if (["order_created", "refresh_all"].includes(msg.type)) {
        loadBuyerData().catch(() => {});
      }
    } catch (_) {}
  };

  ws.onclose = () => {
    chip.classList.add("offline");
    txt.textContent = "Reconnecting...";
    setTimeout(connectWS, 2500);
  };
}

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".nav-pill").forEach((b) =>
    b.addEventListener("click", () => switchTab(b.dataset.tab))
  );
  document.querySelectorAll(".filter-pill").forEach((b) =>
    b.addEventListener("click", () => {
      document.querySelectorAll(".filter-pill").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      buyerState.category = b.dataset.cat;
      renderMarketplace();
    })
  );
  document.getElementById("search-input").addEventListener("input", (e) => {
    buyerState.search = e.target.value;
    renderMarketplace();
  });
  document.getElementById("co-qty").addEventListener("input", updateSummaryTotal);
  loadBuyerData().catch((e) => toast(`Load error: ${e.message}`));
  connectWS();
});

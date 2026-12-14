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
    apiJSON("/api/v1/orders"),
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
  sOrd.dataset.countTo = Number(buyerState.kpis.active_orders || 0);
  sTemp.dataset.countTo = Number(buyerState.kpis.cold_chain_temp_c ?? -2.1);
  sTemp.dataset.decimals = "1";
  sTemp.dataset.suffix = "°C";
  sList.dataset.countTo = Number(buyerState.listings.length || 0);
  if (window.AquaFX) window.AquaFX.animateCounters(document.querySelector(".glass-stats"));

  renderMarketplace();
  renderOrders();
  renderPrices();
}

function renderMarketplace() {
  const grid = document.getElementById("market-grid");
  const q = buyerState.search.toLowerCase().trim();
  const filtered = buyerState.listings.filter((item) => {
    const matchCat = buyerState.category === "all" || getCategory(item.product_name) === buyerState.category;
    const matchQ =
      !q ||
      item.product_name.toLowerCase().includes(q) ||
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
      const pct = Math.min(100, Math.round((item.available_kg / 7000) * 100));
      return `
      <article class="product-card tilt-card reveal">
        <div class="photo-wrap">
          <img src="${imgUrl}" alt="${item.product_name}" loading="lazy" onerror="this.src='/static/assets/vannamei_prawns.jpg'" />
          <div class="photo-overlay"></div>
          <div class="photo-badges">
            <span class="frost-pill">-2.1°C Cold Chain</span>
            <span class="live-stock-pill">${fmtNum(item.available_kg)} kg</span>
          </div>
          <div class="photo-caption">
            <span>${item.location}</span>
            <span class="grade">Export Grade A</span>
          </div>
        </div>
        <div class="card-body">
          <div>
            <div class="card-title">${item.product_name}</div>
            <div class="card-species">${item.species}</div>
          </div>
          <div class="meta-row">
            <span class="meta-chip">${item.farm_name || "Verified Farm"}</span>
            <span class="meta-chip">Min ${fmtNum(item.min_order_kg || 50)} kg</span>
          </div>
          <div class="stock-bar-wrap">
            <div class="stock-bar-top"><span>Lot Availability</span><span>${pct}%</span></div>
            <div class="stock-bar"><div class="stock-bar-fill" style="width:${pct}%"></div></div>
          </div>
          <div class="card-footer">
            <div>
              <span class="price-val">${fmtINR(item.price_per_kg)}</span>
              <span class="price-unit">per kg · FOB</span>
            </div>
            <button class="btn-buy btn-shimmer" onclick="openCheckout('${item.id}')">Buy Now</button>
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
  const wrap = document.getElementById("order-track-list");
  const steps = ["Confirmed", "Escrow Paid", "QC Passed", "In Transit", "Delivered"];

  wrap.innerHTML = buyerState.orders
    .map((o) => {
      const idx = getStepIndex(o.status);
      const badgeCls = idx >= 4 ? "badge-success" : idx >= 2 ? "badge-info" : "badge-warn";
      return `
      <div class="order-track-card reveal">
        <div class="ot-head">
          <div>
            <div class="ot-title">Order #${o.order_number} · ${o.product_name} (${fmtNum(o.quantity_kg)} kg)</div>
            <div class="ot-meta">${o.buyer_name} · Total <strong>${fmtINR(o.total_amount)}</strong> · Carrier ${o.truck_id || "Assigning"} · ETA ${o.eta || "Pending"}</div>
          </div>
          <span class="badge ${badgeCls}">${o.status}</span>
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
  const qtyInput = document.getElementById("co-qty");
  qtyInput.min = item.min_order_kg || 1;
  qtyInput.value = Math.max(item.min_order_kg || 1, Math.min(200, item.available_kg));
  qtyInput.max = item.available_kg;
  updateSummaryTotal();
  document.getElementById("checkout-modal").classList.add("open");
};

window.setQuickQty = function (val) {
  if (!buyerState.selectedListing) return;
  document.getElementById("co-qty").value = Math.min(val, buyerState.selectedListing.available_kg);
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
        toast(`Order #${msg.data.order_number} status updated to ${msg.data.status}`);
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

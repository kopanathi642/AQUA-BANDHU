/* Aqua Bandhu AI: interactive frontend logic and modal controllers. */
(function () {
  "use strict";

  // ------------------------------------------------------------ helpers
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const kg = (n) => `${Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 1 })} kg`;
  const inr = (n) => `₹${Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
  const inrShort = (n) => {
    n = Number(n || 0);
    if (n >= 1e7) return `₹${(n / 1e7).toFixed(2)} Cr`;
    if (n >= 1e5) return `₹${(n / 1e5).toFixed(2)} L`;
    return inr(n);
  };
  const params = new URLSearchParams(location.search);
  const EMBED = params.get("embed") === "1";

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...opts,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const d = data.detail;
      throw new Error(Array.isArray(d) ? d.map((x) => x.msg).join("; ") : d || `Request failed (${res.status})`);
    }
    return data;
  }

  function toast(msg, kind = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.innerHTML = msg;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  const STATUS = {
    PENDING: ["Pending", "b-amber"], CONFIRMED: ["Confirmed", "b-blue"], PAID: ["Paid", "b-aqua"],
    QUALITY_CHECK: ["Quality Check", "b-violet"], READY: ["Ready", "b-aqua"], PACKED: ["Packed", "b-aqua"],
    IN_TRANSIT: ["In Transit", "b-amber"], DELIVERED: ["Delivered", "b-green"], COMPLETED: ["Completed", "b-green"],
  };
  const statusBadge = (s) => { const [t, c] = STATUS[s] || [s, ""]; return `<span class="badge ${c}">${esc(t)}</span>`; };
  const agentBadge = (s) => {
    const c = { Running: "b-aqua", Monitoring: "b-blue", Completed: "b-green", "Needs Approval": "b-violet", Idle: "" }[s] || "";
    return `<span class="badge ${c}">${esc(s)}</span>`;
  };
  const EMOJI = { "Vannamei Prawns": "🦐", "Tiger Prawns": "🦐", Tilapia: "🐟", Seabass: "🐠", Pomfret: "🐡", Crab: "🦀" };
  const emojiFor = (name) => EMOJI[name] || (/(prawn|shrimp)/i.test(name) ? "🦐" : /crab|lobster/i.test(name) ? "🦀" : "🐟");
  const AGENT_ICON = {
    agt_demand: "📈", agt_inventory: "📦", agt_procurement: "🤝", agt_quality: "🔬", agt_pricing: "💹",
    agt_logistics: "🚚", agt_orchestrator: "🧠",
  };

  function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

  // ------------------------------------------------------------ state
  const state = {
    view: params.get("view") || localStorage.getItem("ab_view") || "buyer",
    buyerTab: params.get("tab") || "market",
    opsPage: params.get("page") || "overview",
    buyer: JSON.parse(localStorage.getItem("ab_buyer") || "null") || { id: "usr_buyer_dubai", name: "Dubai Seafood LLC" },
    listings: [], orders: [], shipments: [], inventory: null, tracks: {}, agents: [],
    selectedShipment: null, opsSelectedShipment: null,
  };

  // ------------------------------------------------------------ view routing
  function setView(view) {
    state.view = view;
    if (!EMBED) localStorage.setItem("ab_view", view);
    $$("#viewSwitch button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
    if (view === "split") {
      if (!$("#splitBuyer").src) $("#splitBuyer").src = "/?view=buyer&embed=1";
      if (!$("#splitOps").src) $("#splitOps").src = "/?view=ops&embed=1";
    } else {
      refreshVisible();
    }
  }

  function setBuyerTab(tab) {
    state.buyerTab = tab;
    $$(".buyer-tabs .tab").forEach((b) => b.classList.toggle("active", b.dataset.btab === tab));
    $$("#view-buyer .page").forEach((p) => p.classList.toggle("active", p.id === `b-${tab}`));
    refreshVisible();
  }

  function setOpsPage(page) {
    state.opsPage = page;
    $$("#opsNav .nav-item").forEach((b) => b.classList.toggle("active", b.dataset.page === page));
    $$("#view-ops .page").forEach((p) => p.classList.toggle("active", p.id === `p-${page}`));
    refreshVisible();
  }

  const LOADERS = {
    "buyer:market": loadMarket, "buyer:myorders": loadMyOrders, "buyer:btrack": loadBuyerTracking,
    "ops:overview": loadOverview, "ops:orders": loadOrders, "ops:warehouse": loadWarehouse, "ops:farms": loadFarms,
    "ops:quality": loadQuality, "ops:logistics": loadLogistics, "ops:market": loadMarketPrices,
    "ops:procurement": loadProcurement, "ops:agents": loadAgents, "ops:feed": loadFeed, "ops:audit": loadAudit,
  };

  async function refreshVisible() {
    const key = state.view === "buyer" ? `buyer:${state.buyerTab}` : state.view === "ops" ? `ops:${state.opsPage}` : null;
    if (!key) return;
    try { await LOADERS[key](); } catch (e) { console.error(e); toast(`⚠️ ${esc(e.message)}`, "err"); }
    if (state.view === "ops") loadApprovals();
  }
  const refreshSoon = debounce(refreshVisible, 250);

  // ------------------------------------------------------------ buyer: marketplace
  async function loadMarket() {
    const { listings } = await api("/api/v1/marketplace");
    state.listings = listings;
    renderMarket();
  }

  function productImage(url, name) {
    return `<span>${emojiFor(name)}</span>${url ? `<img src="${esc(url)}" alt="" loading="lazy" onerror="this.remove()">` : ""}`;
  }

  function renderMarket() {
    const q = ($("#marketSearch").value || "").toLowerCase();
    const list = state.listings.filter((l) => !q || `${l.product_name} ${l.species} ${l.farm_name} ${l.location}`.toLowerCase().includes(q));
    $("#marketGrid").innerHTML = list.map((l) => {
      const total = (l.available_kg || 0) + (l.reserved_kg || 0);
      const pct = total ? Math.round((100 * l.available_kg) / total) : 0;
      const low = l.available_kg < 200;
      const trend = l.trend ? `<span class="${l.trend === "up" ? "trend-up" : "trend-down"}">${l.trend === "up" ? "▲" : "▼"} ${esc(l.change_7d)}</span>` : "";
      return `<div class="card product">
        <div class="img">${productImage(l.image_url, l.product_name)}
          <span class="tag badge ${l.status === "Active" ? "b-green" : "b-red"}">${l.status === "Active" ? "● Live stock" : esc(l.status)}</span>
          ${l.temp_c != null ? `<span class="temp badge b-blue">❄ ${l.temp_c}°C</span>` : ""}</div>
        <div class="body">
          <h4>${esc(l.product_name)}</h4>
          <div class="species">${esc(l.species)}</div>
          <div class="meta">${esc(l.grade_size)}</div>
          <div class="meta">🏡 ${esc(l.farm_name)} · 📍 ${esc(l.location)}</div>
          <div class="row-flex" style="justify-content:space-between"><div class="price">${inr(l.price_per_kg)}<small> /kg</small></div>${trend}</div>
          <div class="stock"><span>Available <b style="color:var(--text)">${kg(l.available_kg)}</b></span><span>Min ${kg(l.min_order_kg)}</span></div>
          <div class="bar ${low ? "red" : pct < 40 ? "amber" : ""}"><span style="width:${pct}%"></span></div>
          <div class="actions">
            <button class="btn primary" data-buy="${esc(l.id)}" ${l.status !== "Active" || l.available_kg < l.min_order_kg ? "disabled" : ""}>Buy Now</button>
          </div>
        </div></div>`;
    }).join("") || `<div class="empty">No products match “${esc(q)}”.</div>`;
  }

  function closeModal() { $("#modalRoot").innerHTML = ""; }
  function openModal(html) {
    $("#modalRoot").innerHTML = `<div class="modal-bg"><div class="modal">${html}</div></div>`;
    $(".modal-bg").addEventListener("click", (e) => { if (e.target.classList.contains("modal-bg")) closeModal(); });
    $$("[data-close]").forEach((b) => b.addEventListener("click", closeModal));
  }

  async function openBuyModal(listingId) {
    await loadMarket(); // live stock verification: always re-read stock before buying
    const l = state.listings.find((x) => x.id === listingId);
    if (!l) return;
    const startQty = Math.max(l.min_order_kg, Math.min(200, l.available_kg));
    openModal(`
      <h3>${emojiFor(l.product_name)} Buy ${esc(l.product_name)}</h3>
      <div class="sub">${esc(l.farm_name)} · ${esc(l.location)} · ${esc(l.grade_size)}</div>
      <div class="form-grid">
        <label class="field">Quantity (kg)<input type="number" id="buyQty" min="${l.min_order_kg}" max="${l.available_kg}" step="10" value="${startQty}"></label>
        <label class="field">Buyer<input id="buyName" value="${esc(state.buyer.name)}"></label>
      </div>
      <div class="verify" id="buyVerify"></div>
      <div class="row"><span>Price per kg</span><span>${inr(l.price_per_kg)}</span></div>
      <div class="row"><span>Live available stock</span><span>${kg(l.available_kg)}</span></div>
      <div class="row"><span>Storage</span><span>${esc(l.storage_name || "—")} ${l.temp_c != null ? `· ${l.temp_c}°C` : ""}</span></div>
      <div class="row"><span>Total</span><span class="total" id="buyTotal"></span></div>
      <div class="foot"><button class="btn" data-close>Cancel</button><button class="btn primary" id="buyConfirm">Confirm order</button></div>`);
    const update = () => {
      const q = Number($("#buyQty").value);
      const ok = q >= l.min_order_kg && q <= l.available_kg;
      $("#buyTotal").textContent = inr(q * l.price_per_kg);
      const v = $("#buyVerify");
      v.classList.toggle("bad", !ok);
      v.innerHTML = ok ? `✔ Stock verified: ${kg(q)} will be reserved from ${kg(l.available_kg)} available.`
        : q < l.min_order_kg ? `✖ Minimum order is ${kg(l.min_order_kg)}.` : `✖ Only ${kg(l.available_kg)} is available.`;
      $("#buyConfirm").disabled = !ok;
    };
    $("#buyQty").addEventListener("input", update);
    update();
    $("#buyConfirm").addEventListener("click", async () => {
      const btn = $("#buyConfirm");
      btn.disabled = true; btn.textContent = "Placing…";
      try {
        const name = $("#buyName").value.trim() || state.buyer.name;
        const { order } = await api("/api/v1/orders", { method: "POST", body: { listing_id: l.id, quantity_kg: Number($("#buyQty").value), buyer_name: name, buyer_id: state.buyer.id } });
        closeModal();
        toast(`✅ Order <b>#${esc(order.order_number)}</b> placed for ${kg(order.quantity_kg)} ${esc(order.product_name)} (${inr(order.total_amount)}). AI agents are processing it.`);
        setBuyerTab("myorders");
      } catch (e) {
        toast(`⚠️ ${esc(e.message)}`, "err");
        btn.disabled = false; btn.textContent = "Confirm order";
      }
    });
  }

  // ------------------------------------------------------------ buyer: orders
  const STEPS = [["CONFIRMED", "Confirmed"], ["PAID", "Paid"], ["QUALITY_CHECK", "Quality"], ["READY", "Ready"], ["IN_TRANSIT", "In transit"], ["DELIVERED", "Delivered"]];
  function stepIndex(status) {
    const map = { PENDING: 0, CONFIRMED: 0, PAID: 1, QUALITY_CHECK: 2, READY: 3, PACKED: 3, IN_TRANSIT: 4, DELIVERED: 5, COMPLETED: 5 };
    return map[status] ?? 0;
  }
  function stepper(status) {
    const idx = stepIndex(status);
    return `<div class="stepper">${STEPS.map(([, label], i) => {
      const cls = i < idx || (i === idx && i === STEPS.length - 1) ? "done" : i === idx ? "current done" : "";
      return `<div class="step ${cls}"><div class="c">${i < idx || (idx === 5 && i === 5) ? "✓" : i + 1}</div>${label}</div>`;
    }).join("")}</div>`;
  }

  async function loadMyOrders() {
    const { orders } = await api(`/api/v1/orders?buyer_id=${encodeURIComponent(state.buyer.id)}`);
    $("#myOrders").innerHTML = orders.map((o) => `
      <div class="card order-card" data-order="${esc(o.id)}">
        <div class="top"><b>#${esc(o.order_number)}</b>${statusBadge(o.status)}${o.needs_approval ? '<span class="badge b-violet">Awaiting approval</span>' : ""}<span class="amt">${inr(o.total_amount)}</span></div>
        <div class="muted">${emojiFor(o.product_name)} ${esc(o.product_name)} · ${kg(o.quantity_kg)} @ ${inr(o.price_per_kg)}/kg</div>
        ${stepper(o.status)}
        <div class="row-flex dim" style="font-size:12px">
          <span>🕒 ${esc(o.created_at)}</span>
          ${o.truck_id ? `<span>🚚 ${esc(o.truck_id)}</span>` : ""}
          <span>ETA: ${esc(o.eta || "—")}</span>
          <span>${o.quality_passed ? "🔬 Quality passed" : ""}</span>
        </div>
        <div class="row-flex">
          <button class="btn small" data-details="${esc(o.id)}">AI timeline</button>
          ${o.truck_id ? `<button class="btn small" data-track="${esc(o.id)}">Track shipment</button>` : ""}
        </div>
      </div>`).join("") || `<div class="card empty">No orders yet for ${esc(state.buyer.name)}. Head to the Marketplace and hit <b>Buy Now</b>.</div>`;
  }

  async function openOrderDetails(orderId) {
    const { order: o } = await api(`/api/v1/orders/${encodeURIComponent(orderId)}`);
    openModal(`
      <h3>Order #${esc(o.order_number)} ${statusBadge(o.status)}</h3>
      <div class="sub">${esc(o.buyer_name)} · ${kg(o.quantity_kg)} ${esc(o.product_name)} · ${inr(o.total_amount)}</div>
      ${stepper(o.status)}
      ${o.inspection ? `<div class="row"><span>Quality</span><span>${esc(o.inspection.result)} · ${esc(o.inspection.grade)} · Freshness ${o.inspection.freshness_score}%</span></div>` : ""}
      ${o.shipment ? `<div class="row"><span>Truck</span><span>${esc(o.shipment.truck_number)} · ${esc(o.shipment.driver_name)}</span></div>
        <div class="row"><span>Route</span><span>${esc(o.shipment.origin)} → ${esc(o.shipment.destination)}</span></div>
        <div class="row"><span>ETA</span><span>${esc(o.shipment.eta)}</span></div>` : ""}
      <h4 style="margin:16px 0 8px">AI agent timeline</h4>
      <div class="feed" style="max-height:300px">${o.logs.map(feedItem).join("") || '<div class="empty">No agent activity yet.</div>'}</div>
      <div class="foot">${o.needs_approval ? `<button class="btn warn" data-approve="${esc(o.id)}">Approve dispatch</button>` : ""}<button class="btn" data-close>Close</button></div>`);
  }

  // ------------------------------------------------------------ maps
  const BOUNDS = { latMin: 12.6, latMax: 18.9, lngMin: 77.7, lngMax: 84.9 };
  const W = 800, H = 560;
  const proj = (lat, lng) => [((lng - BOUNDS.lngMin) / (BOUNDS.lngMax - BOUNDS.lngMin)) * W, ((BOUNDS.latMax - lat) / (BOUNDS.latMax - BOUNDS.latMin)) * H];
  const COAST = [[18.9, 84.9], [18.75, 84.6], [18.45, 84.2], [18.1, 83.75], [17.69, 83.3], [17.4, 82.9], [17.05, 82.35], [16.75, 82.3], [16.5, 82.1], [16.35, 81.75], [16.2, 81.3], [15.95, 81.15], [15.75, 80.85], [15.65, 80.4], [15.3, 80.15], [14.9, 80.1], [14.5, 80.2], [14.25, 80.15], [13.85, 80.25], [13.4, 80.32], [13.08, 80.3], [12.6, 80.2]];
  const CITIES = [["Visakhapatnam", 17.6868, 83.2185], ["Kakinada", 16.9891, 82.2475], ["Rajahmundry", 17.0005, 81.804], ["Vijayawada", 16.5062, 80.648], ["Ongole", 15.5057, 80.0499], ["Nellore", 14.4426, 79.9865], ["Krishnapatnam Port", 14.251, 80.124], ["Chennai", 13.0827, 80.2707], ["Hyderabad", 17.385, 78.4867], ["Bhimavaram", 16.5449, 81.5212]];
  const ROUTE_COLORS = ["#2fd4d0", "#ffc25c", "#a68bff", "#4d9fff", "#3ddc97", "#ff6b7a"];

  function renderMap(svg, shipments, selectedId) {
    const land = [[18.9, 77.7], ...COAST, [12.6, 77.7]].map(([a, b]) => proj(a, b).join(",")).join(" ");
    let out = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">`;
    for (let lat = 13; lat <= 18; lat++) { const y = proj(lat, 0)[1]; out += `<line class="grid-line" x1="0" x2="${W}" y1="${y}" y2="${y}"/>`; }
    for (let lng = 78; lng <= 84; lng++) { const x = proj(0, lng)[0]; out += `<line class="grid-line" y1="0" y2="${H}" x1="${x}" x2="${x}"/>`; }
    out += `<polygon class="land" points="${land}"/>`;
    out += `<text x="${W - 120}" y="${H - 40}" fill="rgba(120,200,255,.35)" font-size="13" font-style="italic">Bay of Bengal</text>`;
    CITIES.forEach(([n, a, b]) => { const [x, y] = proj(a, b); out += `<g class="city"><circle cx="${x}" cy="${y}" r="3"/><text x="${x - 6}" y="${y - 7}" text-anchor="end">${n}</text></g>`; });
    shipments.forEach((s, i) => {
      const color = ROUTE_COLORS[i % ROUTE_COLORS.length];
      const pts = state.tracks[s.id] || [];
      const sel = !selectedId || s.id === selectedId;
      if (s.dest_lat != null && s.status !== "Delivered") {
        const plan = (s.route && s.route.length ? s.route : [[s.current_lat, s.current_lng], [s.dest_lat, s.dest_lng]]).map(([a, b]) => proj(a, b).join(",")).join(" ");
        const [x2, y2] = proj(s.dest_lat, s.dest_lng);
        out += `<polyline class="route-plan" points="${plan}" opacity="${sel ? 1 : 0.35}"/>`;
        out += `<rect x="${x2 - 5}" y="${y2 - 5}" width="10" height="10" rx="2" fill="none" stroke="${color}" stroke-width="2"/>`;
      }
      // draw the travelled path, breaking it wherever the GPS log jumps (> ~1.2° between fixes)
      let seg = [];
      const flush = () => { if (seg.length > 1) out += `<polyline class="route" stroke="${color}" opacity="${sel ? 0.95 : 0.3}" points="${seg.join(" ")}"/>`; seg = []; };
      pts.forEach((p, j) => {
        const prev = pts[j - 1];
        if (prev && Math.hypot(p.lat - prev.lat, p.lng - prev.lng) > 1.2) flush();
        seg.push(proj(p.lat, p.lng).join(","));
      });
      flush();
      if (s.current_lat != null) {
        const [x, y] = proj(s.current_lat, s.current_lng);
        out += `<g class="truck" opacity="${sel ? 1 : 0.45}"><circle class="halo" cx="${x}" cy="${y}" r="10" fill="${color}" opacity=".5"/><circle cx="${x}" cy="${y}" r="6" fill="${color}" stroke="#03101c" stroke-width="2"/>${selectedId && s.id === selectedId ? `<text x="${x + 10}" y="${y + 4}">🚚 ${esc(s.truck_number)}${s.order_number ? ` · #${esc(s.order_number)}` : ""}</text>` : ""}</g>`;
      }
    });
    out += "</svg>";
    svg.outerHTML = out.replace("<svg ", `<svg class="map" id="${svg.id}" `);
  }

  async function ensureTracks(list) {
    await Promise.all(list.map(async (s) => {
      if (state.tracks[s.id]) return;
      const { points } = await api(`/api/v1/shipments/${encodeURIComponent(s.id)}/track`);
      state.tracks[s.id] = points;
    }));
  }

  function shipCard(s, selected) {
    const pts = state.tracks[s.id] || [];
    const last = pts[pts.length - 1];
    return `<div class="ship ${selected ? "sel" : ""}" data-ship="${esc(s.id)}">
      <div class="l1"><b>${esc(s.truck_number)}</b>${s.status === "Delivered" ? '<span class="badge b-green">Delivered</span>' : '<span class="badge b-amber">In Transit</span>'}<span class="badge b-blue" style="margin-left:auto">❄ ${s.temp_c ?? "—"}°C</span></div>
      <div class="l2">#${esc(s.order_number || "")} · ${esc(s.product_name || "")} ${s.quantity_kg ? "· " + kg(s.quantity_kg) : ""}</div>
      <div class="l2">${esc(s.origin)} → ${esc(s.destination)}</div>
      <div class="l2">👤 ${esc(s.driver_name || "—")} · ETA ${esc(s.eta || "—")}${last && last.speed_kmh ? ` · ${last.speed_kmh} km/h` : ""}</div>
    </div>`;
  }

  async function loadBuyerTracking() {
    const { shipments } = await api("/api/v1/shipments");
    const { orders } = await api(`/api/v1/orders?buyer_id=${encodeURIComponent(state.buyer.id)}`);
    const mine = new Set(orders.map((o) => o.id));
    const list = shipments.filter((s) => mine.has(s.order_id));
    state.buyerShipments = list;
    if (!state.selectedShipment || !list.find((s) => s.id === state.selectedShipment)) state.selectedShipment = list[0]?.id || null;
    await ensureTracks(list);
    renderBuyerTracking();
  }
  function renderBuyerTracking() {
    const list = state.buyerShipments || [];
    renderMap($("#buyerMap"), list, state.selectedShipment);
    $("#buyerShips").innerHTML = list.map((s) => shipCard(s, s.id === state.selectedShipment)).join("") || '<div class="empty">No shipments yet. They appear once the Logistics Agent assigns a truck.</div>';
  }

  // ------------------------------------------------------------ ops: overview
  function feedItem(l) {
    return `<div class="feed-item ${esc(l.level)}"><div class="lvl"></div><div><div class="who">${esc(l.agent_name)}<span>${esc(l.timestamp)}${l.order_id ? " · #" + esc(l.order_id) : ""}</span></div><div class="msg">${esc(l.message)}</div></div></div>`;
  }

  async function loadOverview() {
    const d = await api("/api/v1/overview");
    const k = d.kpis;
    const cards = [
      ["Available stock", kg(k.available_quantity_kg), `${kg(k.reserved_kg)} reserved`, "rgba(47,212,208,.3)"],
      ["Active orders", k.active_orders, `${k.delivered} delivered`, "rgba(77,159,255,.3)"],
      ["Order value", inrShort(k.total_revenue), `${k.listings} live listings`, "rgba(166,139,255,.3)"],
      ["Trucks in transit", k.in_transit, `Quality pass ${k.quality_pass_rate}% · Storage ${k.storage_utilization_pct}% full`, "rgba(255,194,92,.3)"],
    ];
    const prev = $$("#kpis .value").map((e) => e.textContent);
    $("#kpis").innerHTML = cards.map(([l, v, f, a], i) => `<div class="card kpi ${prev.length && prev[i] !== String(v) ? "flash" : ""}" style="--accent:${a}"><div class="label">${l}</div><div class="value">${v}</div><div class="foot">${f}</div></div>`).join("");

    const max = Math.max(...d.stock_by_product.map((p) => p.total_kg), 1);
    $("#stockBars").innerHTML = d.stock_by_product.map((p) => `<div class="hbar"><div class="row1"><span>${emojiFor(p.name)} ${esc(p.name)}</span><span>${kg(p.available_kg)} / ${kg(p.total_kg)}</span></div>
      <div class="stack" style="width:${Math.max(8, (100 * p.total_kg) / max)}%"><div class="a" style="width:${(100 * p.available_kg) / (p.total_kg || 1)}%"></div><div class="r" style="width:${(100 * p.reserved_kg) / (p.total_kg || 1)}%"></div></div></div>`).join("");

    const colors = { CONFIRMED: "#4d9fff", PAID: "#2fd4d0", QUALITY_CHECK: "#a68bff", READY: "#1aa6c9", PACKED: "#1aa6c9", IN_TRANSIT: "#ffc25c", DELIVERED: "#3ddc97", COMPLETED: "#3ddc97", PENDING: "#ff9b5c" };
    const total = d.status_mix.reduce((a, s) => a + s.count, 0) || 1;
    let acc = 0;
    const stops = d.status_mix.map((s) => { const from = acc; acc += (360 * s.count) / total; return `${colors[s.status] || "#6a8aa3"} ${from}deg ${acc}deg`; }).join(",");
    $("#statusDonut").innerHTML = `<div class="donut" style="background:conic-gradient(${stops})"><div class="center"><div><b>${total}</b>orders</div></div></div>
      <div class="legend" style="display:grid;gap:6px">${d.status_mix.map((s) => `<span><i style="background:${colors[s.status] || "#6a8aa3"}"></i>${(STATUS[s.status] || [s.status])[0]} · ${s.count}</span>`).join("")}</div>`;

    $("#recentOrders").innerHTML = `<thead><tr><th>Order</th><th>Buyer</th><th>Product</th><th class="num">Qty</th><th class="num">Amount</th><th>Status</th></tr></thead><tbody>${d.recent_orders.map((o) => `<tr><td class="mono">#${esc(o.order_number)}</td><td>${esc(o.buyer_name)}</td><td>${esc(o.product_name)}</td><td class="num">${kg(o.quantity_kg)}</td><td class="num">${inr(o.total_amount)}</td><td>${statusBadge(o.status)}</td></tr>`).join("")}</tbody>`;
    $("#miniFeed").innerHTML = d.recent_logs.map(feedItem).join("");
  }

  // ------------------------------------------------------------ ops: orders
  async function loadOrders() {
    const status = $("#orderFilter").value;
    const { orders } = await api(`/api/v1/orders${status ? `?status=${status}` : ""}`);
    $("#ordersTable").innerHTML = `<thead><tr><th>Order</th><th>Buyer</th><th>Product</th><th class="num">Qty</th><th class="num">Rate</th><th class="num">Amount</th><th>Status</th><th>Payment</th><th>Quality</th><th>Truck</th><th>ETA</th><th></th></tr></thead><tbody>${orders.map((o) => `<tr>
      <td class="mono">#${esc(o.order_number)}</td><td>${esc(o.buyer_name)}</td><td>${esc(o.product_name)}</td><td class="num">${kg(o.quantity_kg)}</td><td class="num">${inr(o.price_per_kg)}</td><td class="num">${inr(o.total_amount)}</td>
      <td>${statusBadge(o.status)}${o.needs_approval ? ' <span class="badge b-violet">Needs approval</span>' : ""}</td>
      <td>${o.payment_verified ? '<span class="badge b-green">Verified</span>' : '<span class="badge b-amber">Pending</span>'}</td>
      <td>${o.quality_passed ? '<span class="badge b-green">Passed</span>' : '<span class="badge">—</span>'}</td>
      <td class="mono">${esc(o.truck_id || "—")}</td><td>${esc(o.eta || "—")}</td>
      <td><div class="row-flex">${o.needs_approval ? `<button class="btn small warn" data-approve="${esc(o.id)}">Approve</button>` : ""}
        ${!o.truck_id && ["CONFIRMED", "PENDING", "PAID", "READY", "PACKED"].includes(o.status) && !o.needs_approval ? `<button class="btn small" data-process="${esc(o.id)}">▶ Run AI</button>` : ""}
        <button class="btn small" data-details="${esc(o.id)}">Details</button></div></td></tr>`).join("")}</tbody>`;
  }

  async function loadApprovals() {
    const { pending_approvals } = await api("/api/v1/agents");
    const b = $("#approvalBadge");
    b.textContent = pending_approvals.length;
    b.classList.toggle("hidden", !pending_approvals.length);
  }

  // ------------------------------------------------------------ ops: warehouse
  async function loadWarehouse() {
    const d = await api("/api/v1/inventory");
    state.inventory = d;
    $("#locations").innerHTML = d.locations.map((l) => {
      const pct = Math.round((100 * l.current_stock_kg) / l.capacity_kg);
      return `<div class="card"><div class="row-flex" style="justify-content:space-between"><b>${l.type === "Cold Storage" ? "❄️" : "🏡"} ${esc(l.name)}</b><span class="badge ${pct > 90 ? "b-red" : "b-green"}">${pct > 90 ? "Near full" : esc(l.status)}</span></div>
        <div class="dim" style="font-size:12px;margin:4px 0 10px">${esc(l.location)} · ${l.temperature_c}°C</div>
        <div class="bar ${pct > 90 ? "red" : pct > 75 ? "amber" : ""}"><span style="width:${Math.min(pct, 100)}%"></span></div>
        <div class="row-flex muted" style="justify-content:space-between;font-size:12px;margin-top:6px"><span>${kg(l.current_stock_kg)}</span><span>${pct}% of ${kg(l.capacity_kg)}</span></div></div>`;
    }).join("");
    $("#invTable").innerHTML = `<thead><tr><th>Code</th><th>Product</th><th>Location</th><th>Grade/size</th><th class="num">Total</th><th class="num">Available</th><th class="num">Reserved</th><th class="num">Temp</th><th>Updated</th></tr></thead><tbody>${d.items.map((i) => `<tr><td class="mono">${esc(i.product_code)}</td><td>${emojiFor(i.name)} ${esc(i.name)}<div class="dim" style="font-size:11px;font-style:italic">${esc(i.species)}</div></td><td>${esc(i.location_name)}</td><td>${esc(i.avg_grade_size)}</td><td class="num">${kg(i.total_kg)}</td><td class="num" style="color:var(--aqua)">${kg(i.available_kg)}</td><td class="num" style="color:var(--amber)">${kg(i.reserved_kg)}</td><td class="num">${i.temp_c}°C</td><td class="dim">${esc(i.last_updated)}</td></tr>`).join("")}</tbody>`;
    $("#historyTable").innerHTML = `<thead><tr><th>Type</th><th>Product</th><th class="num">Qty</th><th>Source / destination</th><th>Reference</th><th>Status</th><th>Time</th></tr></thead><tbody>${d.history.map((h) => `<tr><td>${h.type === "Stock In" ? '<span class="badge b-green">⬇ Stock In</span>' : '<span class="badge b-amber">⬆ Stock Out</span>'}</td><td>${esc(h.product_name)}</td><td class="num">${kg(h.quantity_kg)}</td><td>${esc(h.source_destination)}</td><td class="mono">${esc(h.reference)}</td><td>${esc(h.status)}</td><td class="dim">${esc(h.timestamp)}</td></tr>`).join("")}</tbody>`;
  }

  async function openStockIn() {
    if (!state.inventory) await loadWarehouse();
    const { farms } = await api("/api/v1/farms");
    const inv = state.inventory;
    openModal(`<h3>⬇ Stock In · Harvest intake</h3><div class="sub">Receive a harvest into cold storage or a farm hold.</div>
      <div class="form-grid">
        <label class="field">Product<select id="siProduct">${inv.items.map((i) => `<option>${esc(i.name)}</option>`).join("")}</select></label>
        <label class="field">Quantity (kg)<input type="number" id="siQty" value="500" min="1"></label>
        <label class="field">Source<select id="siSource">${inv.locations.filter((l) => l.type === "Farm Hold").map((l) => `<option>${esc(l.name)}</option>`).join("")}${farms.map((f) => `<option>${esc(f.name)}</option>`).join("")}<option>Local Farmer - Raju</option></select></label>
        <label class="field">Grade / size<input id="siGrade" placeholder="e.g. 30-40 pcs/kg"></label>
        <label class="field full">Storage location<select id="siLoc">${inv.locations.map((l) => `<option value="${esc(l.id)}">${esc(l.name)} (${kg(l.capacity_kg - l.current_stock_kg)} free)</option>`).join("")}</select></label>
        <label class="field full">Notes<input id="siNotes" placeholder="Harvest from Pond 1"></label>
      </div>
      <div class="foot"><button class="btn" data-close>Cancel</button><button class="btn primary" id="siGo">Receive stock</button></div>`);
    const syncGrade = () => { const it = inv.items.find((i) => i.name === $("#siProduct").value); $("#siGrade").value = it?.avg_grade_size || ""; };
    $("#siProduct").addEventListener("change", syncGrade); syncGrade();
    $("#siGo").addEventListener("click", async () => {
      try {
        const { result } = await api("/api/v1/inventory/harvest", { method: "POST", body: { product_name: $("#siProduct").value, quantity_kg: Number($("#siQty").value), farm_source: $("#siSource").value, grade_size: $("#siGrade").value || null, storage_location_id: $("#siLoc").value, notes: $("#siNotes").value || null } });
        closeModal(); toast(`✅ Stock In <b>${esc(result.reference)}</b>: +${kg(result.quantity_added)} ${esc(result.product_name)}`);
      } catch (e) { toast(`⚠️ ${esc(e.message)}`, "err"); }
    });
  }

  async function openStockOut() {
    if (!state.inventory) await loadWarehouse();
    const inv = state.inventory;
    openModal(`<h3>⬆ Stock Out</h3><div class="sub">Local sale, transfer or wastage. Buyer orders are dispatched automatically by the Logistics Agent.</div>
      <div class="form-grid">
        <label class="field">Product<select id="soProduct">${inv.items.map((i) => `<option>${esc(i.name)}</option>`).join("")}</select></label>
        <label class="field">Quantity (kg)<input type="number" id="soQty" value="50" min="1"></label>
        <label class="field">Destination<input id="soDest" value="Local Market - Vizag"></label>
        <label class="field">Reason<select id="soReason"><option>Local sale</option><option>Transfer</option><option>Wastage</option><option>Sample</option></select></label>
        <div class="full dim" id="soAvail"></div>
      </div>
      <div class="foot"><button class="btn" data-close>Cancel</button><button class="btn primary" id="soGo">Dispatch</button></div>`);
    const sync = () => { const it = inv.items.find((i) => i.name === $("#soProduct").value); $("#soAvail").textContent = `Available: ${kg(it?.available_kg)}`; };
    $("#soProduct").addEventListener("change", sync); sync();
    $("#soGo").addEventListener("click", async () => {
      try {
        const { result } = await api("/api/v1/inventory/stock-out", { method: "POST", body: { product_name: $("#soProduct").value, quantity_kg: Number($("#soQty").value), destination: $("#soDest").value, reason: $("#soReason").value } });
        closeModal(); toast(`✅ Stock Out <b>${esc(result.reference)}</b>: -${kg(result.quantity_removed)} ${esc(result.product_name)}`);
      } catch (e) { toast(`⚠️ ${esc(e.message)}`, "err"); }
    });
  }

  // ------------------------------------------------------------ ops: farms / quality
  async function loadFarms() {
    const { farms } = await api("/api/v1/farms");
    $("#farmsGrid").innerHTML = farms.map((f) => `<div class="card"><h3>🌊 ${esc(f.name)} <span class="sub">${esc(f.location)}</span></h3>
      <div class="row-flex dim" style="font-size:12px;margin-bottom:10px"><span>${f.size_acres} acres</span><span>📍 ${f.coords_lat}, ${f.coords_lng}</span><span class="badge b-green">${esc(f.status)}</span></div>
      <div class="grid" style="gap:10px">${f.ponds.map((p) => `<div class="pond"><div class="row-flex" style="justify-content:space-between"><b>${esc(p.pond_number)} · ${esc(p.species)}</b><span class="badge ${p.status === "Ready for Harvest" ? "b-amber" : "b-blue"}">${esc(p.status)}</span></div>
        <div class="wq"><div><b>${p.water_ph}</b>pH</div><div><b>${p.water_o2_ppm}</b>O₂ ppm</div><div><b>${p.water_salinity_ppt}</b>Salinity ppt</div><div><b>${p.water_temp_c}°</b>Temp</div></div>
        <div class="dim" style="font-size:12px">Stocked ${esc(p.stocking_date)} · Harvest ${esc(p.expected_harvest_date)} · ${Number(p.size_sqm).toLocaleString("en-IN")} m²</div></div>`).join("") || '<div class="dim">No ponds registered.</div>'}</div></div>`).join("");
  }

  async function loadQuality() {
    const { inspections } = await api("/api/v1/quality");
    const n = inspections.length;
    const pass = inspections.filter((i) => i.result === "PASS").length;
    const avg = n ? (inspections.reduce((a, i) => a + (i.freshness_score || 0), 0) / n).toFixed(1) : "—";
    const kgChecked = inspections.reduce((a, i) => a + (i.quantity_kg || 0), 0);
    $("#qualityKpis").innerHTML = [["Inspections", n, `${pass} passed`], ["Avg. freshness", `${avg}%`, "AI Vision score"], ["Quantity checked", kg(kgChecked), `Pass rate ${n ? Math.round((100 * pass) / n) : 100}%`]]
      .map(([l, v, f]) => `<div class="card kpi"><div class="label">${l}</div><div class="value">${v}</div><div class="foot">${f}</div></div>`).join("");
    $("#qualityTable").innerHTML = `<thead><tr><th>Order</th><th>Product</th><th>Inspector</th><th>Grade</th><th class="num">Count/kg</th><th>Freshness</th><th class="num">Temp</th><th>Result</th><th>Notes</th><th>Time</th></tr></thead><tbody>${inspections.map((i) => `<tr><td class="mono">#${esc(i.order_number || i.order_id)}</td><td>${esc(i.product_name || "")}</td><td>${esc(i.inspector_name)}</td><td>${esc(i.grade)}</td><td class="num">${i.sample_count_per_kg ?? "—"}</td>
      <td style="min-width:140px"><div class="gauge"><span style="width:${i.freshness_score}%"></span></div><span class="dim" style="font-size:11px">${i.freshness_score}%</span></td><td class="num">${i.temperature_c}°C</td><td><span class="badge ${i.result === "PASS" ? "b-green" : i.result === "FAIL" ? "b-red" : "b-amber"}">${esc(i.result)}</span></td><td class="dim">${esc(i.notes)}</td><td class="dim">${esc(i.inspected_at)}</td></tr>`).join("")}</tbody>` || "";
  }

  // ------------------------------------------------------------ ops: logistics
  async function loadLogistics() {
    const { shipments } = await api("/api/v1/shipments");
    state.shipments = shipments;
    if (!state.opsSelectedShipment || !shipments.find((s) => s.id === state.opsSelectedShipment)) state.opsSelectedShipment = shipments[0]?.id || null;
    await ensureTracks(shipments);
    renderLogistics();
  }
  function renderLogistics() {
    const list = state.shipments;
    renderMap($("#opsMap"), list, state.opsSelectedShipment);
    $("#opsShips").innerHTML = list.map((s) => shipCard(s, s.id === state.opsSelectedShipment)).join("") || '<div class="empty">No shipments.</div>';
    const s = list.find((x) => x.id === state.opsSelectedShipment);
    const pts = (state.tracks[state.opsSelectedShipment] || []).slice(-12).reverse();
    $("#telemetryTitle").textContent = s ? `${s.truck_number} · #${s.order_number || ""}` : "";
    $("#telemetryTable").innerHTML = `<thead><tr><th>Time</th><th>Location</th><th class="num">Lat</th><th class="num">Lng</th><th class="num">Speed</th><th class="num">Reefer temp</th></tr></thead><tbody>${pts.map((p) => `<tr><td class="dim">${esc(p.timestamp)}</td><td>${esc(p.location_name)}</td><td class="num mono">${Number(p.lat).toFixed(4)}</td><td class="num mono">${Number(p.lng).toFixed(4)}</td><td class="num">${p.speed_kmh ?? "—"} km/h</td><td class="num" style="color:${p.temp_c > -1.5 ? "var(--red)" : "var(--aqua)"}">${p.temp_c}°C</td></tr>`).join("")}</tbody>`;
  }

  function onTelemetry(t) {
    const pt = { lat: t.lat, lng: t.lng, temp_c: t.temp_c, speed_kmh: t.speed_kmh, location_name: t.status === "Delivered" ? "Delivered" : `${t.remaining_km} km to destination`, timestamp: new Date().toLocaleTimeString() };
    if (state.tracks[t.shipment_id]) state.tracks[t.shipment_id].push(pt);
    for (const list of [state.shipments, state.buyerShipments || []]) {
      const s = list.find((x) => x.id === t.shipment_id);
      if (s) { s.current_lat = t.lat; s.current_lng = t.lng; s.temp_c = t.temp_c; s.status = t.status; s.route = t.route; }
    }
    if (state.view === "ops" && state.opsPage === "logistics") renderLogistics();
    if (state.view === "buyer" && state.buyerTab === "btrack") renderBuyerTracking();
  }

  // ------------------------------------------------------------ ops: market / procurement
  async function loadMarketPrices() {
    const { prices } = await api("/api/v1/market-prices");
    $("#marketTable").innerHTML = `<thead><tr><th>Product</th><th class="num">Farm gate</th><th class="num">Market</th><th class="num">Global</th><th class="num">Export premium</th><th>7d</th><th>Source</th><th>Updated</th></tr></thead><tbody>${prices.map((p) => `<tr><td>${emojiFor(p.species)} ${esc(p.product_name)}</td><td class="num">${inr(p.farm_gate_price)}</td><td class="num">${inr(p.market_price)}</td><td class="num">${inr(p.global_price)}</td><td class="num">${Math.round((100 * (p.global_price - p.market_price)) / p.market_price)}%</td><td class="${p.trend === "up" ? "trend-up" : "trend-down"}">${p.trend === "up" ? "▲" : "▼"} ${esc(p.change_7d)}</td><td class="dim">${esc(p.source)}</td><td class="dim">${esc(p.updated_at)}</td></tr>`).join("")}</tbody>`;
    const max = Math.max(...prices.map((p) => p.global_price), 1);
    $("#spreadBars").innerHTML = prices.map((p) => `<div class="hbar"><div class="row1"><span>${esc(p.species)}</span><span>${inr(p.farm_gate_price)} → ${inr(p.market_price)} → ${inr(p.global_price)}</span></div>
      <div style="display:grid;gap:3px">${[["#6a8aa3", p.farm_gate_price], ["var(--aqua)", p.market_price], ["var(--violet)", p.global_price]].map(([c, v]) => `<div class="bar"><span style="width:${(100 * v) / max}%;background:${c}"></span></div>`).join("")}</div></div>`).join("");
  }

  async function loadProcurement() {
    const { requests } = await api("/api/v1/procurement");
    $("#procGrid").innerHTML = requests.map((r) => `<div class="card"><h3>🤝 ${esc(r.request_code)} · ${esc(r.species)} <span class="sub">${esc(r.created_at)}</span></h3>
      <div class="row-flex" style="gap:18px"><div><div class="dim" style="font-size:11px">QUANTITY</div><b>${kg(r.quantity_kg)}</b></div><div><div class="dim" style="font-size:11px">BEST OFFER</div><b style="color:var(--aqua)">${inr(r.best_offer_price)}/kg</b></div><div><div class="dim" style="font-size:11px">OFFERS</div><b>${r.offers_count}</b></div><div><div class="dim" style="font-size:11px">VALUE</div><b>${inrShort(r.quantity_kg * r.best_offer_price)}</b></div><span class="badge b-green" style="margin-left:auto">${esc(r.status)}</span></div>
      <div class="verify" style="margin-bottom:0">🤖 ${esc(r.recommendation)}</div></div>`).join("");
  }

  // ------------------------------------------------------------ ops: agents / feed / audit
  const PIPE = ["agt_orchestrator", "agt_inventory", "agt_quality", "agt_pricing", "agt_logistics", "agt_demand", "agt_procurement"];
  function renderAgents() {
    const byId = Object.fromEntries(state.agents.map((a) => [a.id, a]));
    $("#pipeline").innerHTML = PIPE.filter((id) => byId[id]).map((id, i) => `${i ? '<span class="arrow">→</span>' : ""}<span class="node ${["Running", "Needs Approval"].includes(byId[id].status) ? "on" : ""}">${AGENT_ICON[id] || "🤖"} ${esc(byId[id].name.replace(" Agent", ""))}</span>`).join("");
    $("#agentsGrid").innerHTML = state.agents.map((a) => `<div class="card agent" data-agent="${esc(a.id)}"><div class="head"><div class="avatar">${AGENT_ICON[a.id] || "🤖"}</div><div><div class="name">${esc(a.name)}</div><div class="role">${esc(a.role)}</div></div><div style="margin-left:auto">${agentBadge(a.status)}</div></div>
      <div class="task">${esc(a.current_task)}</div><div class="bar"><span style="width:${a.progress_pct}%"></span></div>
      <div class="row-flex" style="justify-content:space-between"><span class="metric">${esc(a.last_metric)}</span><span class="dim" style="font-size:11px">${a.progress_pct}% · ${esc(a.last_active)}</span></div></div>`).join("");
  }
  async function loadAgents() { state.agents = (await api("/api/v1/agents")).agents; renderAgents(); }
  async function loadFeed() { $("#fullFeed").innerHTML = (await api("/api/v1/ai/logs?limit=120")).logs.map(feedItem).join(""); }
  async function loadAudit() {
    const { logs } = await api("/api/v1/audit");
    $("#auditTable").innerHTML = `<thead><tr><th>#</th><th>Time</th><th>Actor</th><th>Action</th><th>Entity</th><th>Details</th></tr></thead><tbody>${logs.map((l) => `<tr><td class="dim">${l.id}</td><td class="dim">${esc(l.timestamp)}</td><td>${esc(l.actor)}</td><td><span class="badge b-blue">${esc(l.action)}</span></td><td class="mono">${esc(l.entity)}:${esc(l.entity_id)}</td><td style="white-space:normal">${esc(l.details)}</td></tr>`).join("")}</tbody>` ;
  }

  // ------------------------------------------------------------ buyers
  async function loadBuyers() {
    const { users } = await api("/api/v1/users");
    const { orders } = await api("/api/v1/orders");
    const seen = new Map();
    users.filter((u) => u.role === "buyer").forEach((u) => seen.set(u.id, u.organization));
    orders.forEach((o) => { if (!seen.has(o.buyer_id)) seen.set(o.buyer_id, o.buyer_name); });
    if (!seen.has(state.buyer.id)) seen.set(state.buyer.id, state.buyer.name);
    $("#buyerSelect").innerHTML = [...seen].map(([id, name]) => `<option value="${esc(id)}" ${id === state.buyer.id ? "selected" : ""}>${esc(name)}</option>`).join("");
  }

  // ------------------------------------------------------------ events
  function bind() {
    $$("#viewSwitch button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
    $$(".buyer-tabs .tab").forEach((b) => b.addEventListener("click", () => setBuyerTab(b.dataset.btab)));
    $$("#opsNav .nav-item").forEach((b) => b.addEventListener("click", () => setOpsPage(b.dataset.page)));
    $("#marketSearch").addEventListener("input", renderMarket);
    $("#orderFilter").innerHTML += Object.entries(STATUS).map(([k, [t]]) => `<option value="${k}">${t}</option>`).join("");
    $("#orderFilter").addEventListener("change", loadOrders);
    $("#btnStockIn").addEventListener("click", openStockIn);
    $("#btnStockOut").addEventListener("click", openStockOut);
    $("#buyerSelect").addEventListener("change", (e) => {
      state.buyer = { id: e.target.value, name: e.target.selectedOptions[0].textContent };
      localStorage.setItem("ab_buyer", JSON.stringify(state.buyer));
      state.selectedShipment = null;
      refreshVisible();
    });
    document.addEventListener("click", async (e) => {
      const t = e.target.closest("[data-buy],[data-details],[data-track],[data-approve],[data-process],[data-ship]");
      if (!t) return;
      try {
        if (t.dataset.buy) await openBuyModal(t.dataset.buy);
        else if (t.dataset.details) await openOrderDetails(t.dataset.details);
        else if (t.dataset.track) {
          const { order } = await api(`/api/v1/orders/${t.dataset.track}`);
          state.selectedShipment = order.shipment?.id || null; setBuyerTab("btrack");
        } else if (t.dataset.approve) {
          await api(`/api/v1/orders/${t.dataset.approve}/approve`, { method: "POST" });
          closeModal(); toast("✅ Dispatch approved. Logistics Agent is assigning a truck.");
        } else if (t.dataset.process) {
          await api(`/api/v1/orders/${t.dataset.process}/process`, { method: "POST" });
          toast("🤖 AI pipeline started for this order.");
        } else if (t.dataset.ship) {
          if (state.view === "ops") { state.opsSelectedShipment = t.dataset.ship; renderLogistics(); }
          else { state.selectedShipment = t.dataset.ship; renderBuyerTracking(); }
        }
      } catch (err) { toast(`⚠️ ${esc(err.message)}`, "err"); }
    });
    window.addEventListener("storage", (e) => {
      if (e.key === "ab_buyer" && e.newValue) { state.buyer = JSON.parse(e.newValue); loadBuyers(); refreshVisible(); }
    });
    setInterval(() => { $("#clock").textContent = new Date().toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "medium" }); }, 1000);
  }

  function bindLive() {
    LiveSync.on("connected", refreshVisible);
    LiveSync.on("telemetry", onTelemetry);
    LiveSync.on("ai_log", (l) => {
      for (const id of ["#miniFeed", "#fullFeed"]) {
        const el = $(id);
        if (!el) continue;
        el.insertAdjacentHTML("afterbegin", feedItem(l));
        el.firstElementChild.classList.add("new");
        while (el.children.length > 150) el.lastElementChild.remove();
      }
    });
    LiveSync.on("agent_update", (a) => {
      const i = state.agents.findIndex((x) => x.id === a.id);
      if (i >= 0) state.agents[i] = a; else state.agents.push(a);
      if (state.view === "ops" && state.opsPage === "agents") {
        renderAgents();
        $(`[data-agent="${a.id}"]`)?.classList.add("pulse");
      }
    });
    LiveSync.on("order_created", (o) => {
      if (state.view === "ops") toast(`🛒 New order <b>#${esc(o.order_number)}</b> from ${esc(o.buyer_name)}: ${kg(o.quantity_kg)} ${esc(o.product_name)}`);
      refreshSoon();
    });
    LiveSync.on("approval_required", (d) => { if (state.view === "ops") toast(`🟣 Order <b>#${esc(d.order_number)}</b> needs manager approval (Orders page).`); refreshSoon(); });
    LiveSync.on("pipeline_complete", (d) => { if (state.view === "buyer") toast(`🚚 Order <b>#${esc(d.order_number)}</b> is on its way!`); refreshSoon(); });
    for (const ev of ["order_update", "inventory_update"]) {
      LiveSync.on(ev, () => {
        // tracking pages refresh from telemetry; avoid refetching tracks on every order step
        if (ev === "order_update" && ((state.view === "ops" && state.opsPage === "logistics") || (state.view === "buyer" && state.buyerTab === "btrack"))) { state.tracks = {}; }
        refreshSoon();
      });
    }
  }

  // ------------------------------------------------------------ boot
  async function boot() {
    if (EMBED) document.body.classList.add("embed");
    bind();
    bindLive();
    await loadBuyers().catch(console.error);
    setBuyerTab(state.buyerTab);
    setOpsPage(state.opsPage);
    setView(state.view);
    LiveSync.start();
  }
  document.addEventListener("DOMContentLoaded", boot);
})();

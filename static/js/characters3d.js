/* Aqua Bandhu — 3D Animated Bot Characters & Dual Transport Action Renderer */
(function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const BOT_STYLES = {
    agt_demand:      { img: "/static/assets/bot_command.jpg",    c1: "#0284c7", c2: "#38bdf8", delay: "0s" },
    agt_inventory:   { img: "/static/assets/bot_negotiator.jpg", c1: "#0d9488", c2: "#2dd4bf", delay: "-0.6s" },
    agt_procurement: { img: "/static/assets/bot_negotiator.jpg", c1: "#d97706", c2: "#fbbf24", delay: "-1.2s" },
    agt_payment:     { img: "/static/assets/bot_command.jpg",    c1: "#059669", c2: "#34d399", delay: "-1.8s" },
    agt_quality:     { img: "/static/assets/bot_command.jpg",    c1: "#0e7490", c2: "#22d3ee", delay: "-2.4s" },
    agt_logistics:   { img: "/static/assets/truck_3d.jpg",       c1: "#2563eb", c2: "#60a5fa", delay: "-0.9s" },
    agt_compliance:  { img: "/static/assets/bot_negotiator.jpg", c1: "#4f46e5", c2: "#818cf8", delay: "-1.5s" },
  };

  function renderBotSquad(agents = []) {
    return `
      <div class="bot-squad-grid">
        ${agents.map((a, idx) => {
          const st = BOT_STYLES[a.id] || {
            img: idx % 2 === 0 ? "/static/assets/bot_command.jpg" : "/static/assets/bot_negotiator.jpg",
            c1: "#0d9488",
            c2: "#0284c7",
            delay: `${-(idx * 0.45)}s`,
          };
          return `
            <div class="bot-card reveal" style="--bot-c1:${st.c1};--bot-c2:${st.c2};--bot-delay:${st.delay}">
              <span class="bot-live-dot" title="${esc(a.status)}"></span>
              <div class="bot-stage">
                <div class="bot-orbit"></div>
                <div class="bot-avatar-wrap">
                  <img src="${st.img}" alt="${esc(a.name)}" loading="lazy" />
                </div>
                <div class="bot-shadow"></div>
              </div>
              <div class="bot-name">${esc(a.name)}</div>
              <div class="bot-role">${esc(a.role)}</div>
              <div class="bot-bubble">“${esc(a.current_task || "Ready & monitoring")}”</div>
              <div class="bot-metric">${esc(a.last_metric || a.status)}</div>
            </div>`;
        }).join("")}
      </div>`;
  }

  function renderMiniBot(variant, title, subtitle) {
    const img =
      variant === "negotiator" ? "/static/assets/bot_negotiator.jpg" :
      variant === "truck"      ? "/static/assets/truck_3d.jpg" :
      variant === "ship"       ? "/static/assets/ship_3d.jpg" :
                                 "/static/assets/bot_command.jpg";
    return `
      <div class="mini-bot-callout reveal">
        <div class="mini-bot-img"><img src="${img}" alt="${esc(title)}" /></div>
        <div class="mini-bot-text">
          <strong>${esc(title)}</strong>
          <span>${esc(subtitle)}</span>
        </div>
      </div>`;
  }

  function renderTransportStage(shipments = []) {
    const activeRoad = shipments.filter((s) => s.status === "In Transit").length || 1;
    const sampleTruck = shipments[0]?.truck_number || "AP-31-TC-4021";
    const sampleTemp = shipments[0]?.temp_c ?? -2.1;

    return `
      <div class="transport-stage-grid">
        <div class="transport-card road reveal">
          <img class="transport-bg-img" src="/static/assets/truck_3d.jpg" alt="3D Refrigerated Seafood Truck" />
          <div class="transport-scrim"></div>
          <div class="transport-top">
            <div>
              <div class="transport-title">Road Fleet · Reefer Dispatch</div>
              <div class="transport-sub">Kakinada Farms → Chennai Cold Terminal</div>
            </div>
            <span class="transport-pill">${sampleTemp}°C · Live</span>
          </div>
          <div class="transport-route-bar">
            <div class="route-track">
              <div class="route-track-fill" style="width:68%"><span class="route-track-dot"></span></div>
            </div>
            <div class="transport-foot">
              <span>Carrier: ${esc(sampleTruck)}</span>
              <span>${activeRoad} Active · On Schedule</span>
            </div>
          </div>
        </div>

        <div class="transport-card sea reveal">
          <img class="transport-bg-img" src="/static/assets/ship_3d.jpg" alt="3D Cold-Chain Cargo Ship" />
          <div class="transport-scrim"></div>
          <div class="transport-top">
            <div>
              <div class="transport-title">Sea Freight · Export Vessel</div>
              <div class="transport-sub">Visakhapatnam Port → Dubai &amp; EU Hubs</div>
            </div>
            <span class="transport-pill">-18°C · Active</span>
          </div>
          <div class="transport-route-bar">
            <div class="route-track">
              <div class="route-track-fill" style="width:46%"><span class="route-track-dot"></span></div>
            </div>
            <div class="transport-foot">
              <span>Reefer Container Vessel</span>
              <span>Export Lane Open</span>
            </div>
          </div>
        </div>
      </div>`;
  }

  window.Aqua3D = { renderBotSquad, renderMiniBot, renderTransportStage };
})();

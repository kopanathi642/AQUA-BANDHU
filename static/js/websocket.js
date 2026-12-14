/* Live WebSocket synchronization client with auto-reconnect. */
(function () {
  const listeners = {};
  let ws = null;
  let retry = 0;

  function setStatus(on, text) {
    const dot = document.getElementById("wsDot");
    const label = document.getElementById("wsText");
    if (dot) dot.classList.toggle("on", on);
    if (label) label.textContent = text;
  }

  function emit(event, data) {
    (listeners[event] || []).forEach((fn) => { try { fn(data); } catch (e) { console.error(e); } });
    (listeners["*"] || []).forEach((fn) => { try { fn(event, data); } catch (e) { console.error(e); } });
  }

  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => { retry = 0; setStatus(true, "Live sync"); emit("connected", {}); };
    ws.onmessage = (m) => {
      let msg;
      try { msg = JSON.parse(m.data); } catch { return; }
      emit(msg.event, msg.data);
    };
    ws.onclose = () => {
      setStatus(false, "Reconnecting…");
      retry = Math.min(retry + 1, 6);
      setTimeout(connect, 500 * 2 ** retry);
    };
    ws.onerror = () => ws.close();
  }

  setInterval(() => { if (ws && ws.readyState === 1) ws.send("ping"); }, 25000);

  window.LiveSync = {
    on(event, fn) { (listeners[event] = listeners[event] || []).push(fn); },
    start: connect,
  };
})();

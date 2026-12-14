(function () {
  const listeners = [];
  let ws = null;
  let retryTimer = null;

  function setStatus(connected) {
    const el = document.getElementById("ws-status");
    const txt = document.getElementById("ws-status-text");
    if (!el || !txt) return;
    if (connected) {
      el.classList.add("connected");
      txt.textContent = "Live Sync Connected";
    } else {
      el.classList.remove("connected");
      txt.textContent = "Reconnecting...";
    }
  }

  function connect() {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}/ws`;
    ws = new WebSocket(url);

    ws.onopen = () => {
      setStatus(true);
      if (retryTimer) {
        clearTimeout(retryTimer);
        retryTimer = null;
      }
    };

    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        listeners.forEach((fn) => fn(msg));
      } catch (err) {
        console.warn("Invalid WS message", err);
      }
    };

    ws.onclose = () => {
      setStatus(false);
      retryTimer = setTimeout(connect, 2500);
    };

    ws.onerror = () => {
      setStatus(false);
      ws.close();
    };
  }

  window.AquaWS = {
    onMessage(fn) {
      listeners.push(fn);
    },
    start: connect,
  };
})();

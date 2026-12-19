// Small helpers shared by every dashboard page (loaded before Alpine.js).
//
//   await api.get("/api/summary")
//   await api.send("POST", "/api/credits", {provider: "anthropic", amount_usd: 10})
//   api.live({usage(e) {...}, mood(m) {...}})   // Server-Sent Events from /api/stream
//
// Every changing request carries the CSRF token from <meta name="csrf-token">.
"use strict";

window.api = (() => {
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";

  async function request(method, url, body) {
    const options = { method, headers: { Accept: "application/json" }, credentials: "same-origin" };
    if (method !== "GET") options.headers["X-CSRF-Token"] = csrf();
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const res = await fetch(url, options);
    if (res.status === 401) {
      window.location.href = "/login"; // session expired
      throw new Error("Not logged in");
    }
    if (!res.ok) {
      let message = `${res.status} ${res.statusText}`;
      try {
        const data = await res.json();
        if (typeof data.detail === "string") message = data.detail;
        else if (Array.isArray(data.detail)) {
          message = data.detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
        }
      } catch (_) { /* not JSON */ }
      throw new Error(message);
    }
    return res.status === 204 ? null : res.json();
  }

  // Live updates. Returns the EventSource (call .close() to stop).
  function live(handlers) {
    const es = new EventSource("/api/stream");
    for (const name of ["hello", "usage", "mood", "refresh"]) {
      if (handlers[name]) es.addEventListener(name, (e) => handlers[name](JSON.parse(e.data)));
    }
    return es;
  }

  return {
    get: (url) => request("GET", url),
    send: (method, url, body) => request(method, url, body),
    live,
  };
})();

// Formatting helpers (used in templates as fmt.usd(x) etc.).
window.fmt = {
  usd(x, digits) {
    if (x === null || x === undefined) return "-";
    const d = digits ?? (Math.abs(x) < 1 && x !== 0 ? 4 : 2);
    return (x < 0 ? "-$" : "$") + Math.abs(x).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });
  },
  num(n) {
    return n === null || n === undefined ? "-" : Number(n).toLocaleString();
  },
  compact(n) {
    return n === null || n === undefined ? "-" : Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(n);
  },
  provider(p) {
    return { anthropic: "Anthropic", openai: "OpenAI" }[p] || p;
  },
  pct(f) {
    return f === null || f === undefined ? "-" : `${Math.round(f * 100)}%`;
  },
  days(d) {
    if (d === null || d === undefined) return "-";
    if (d < 1) return `${Math.max(0, Math.round(d * 24))} h`;
    return d < 10 ? `${d.toFixed(1)} days` : `${Math.round(d)} days`;
  },
  time(iso) {
    return iso ? new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "-";
  },
  day(isoDate) {
    // "2026-12-12" is a LOCAL calendar day: don't let Date() shift it through UTC.
    const [y, m, d] = isoDate.split("-").map(Number);
    return new Date(y, m - 1, d).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  },
  // "FFA7B4CB" (ARGB, like Rive) -> "rgba(167,180,203,1)"
  argb(hex) {
    if (!hex || hex.length !== 8) return "transparent";
    const n = (i) => parseInt(hex.slice(i, i + 2), 16);
    return `rgba(${n(2)},${n(4)},${n(6)},${(n(0) / 255).toFixed(3)})`;
  },
  argbToRgb(hex) { return hex ? `#${hex.slice(2)}` : "#000000"; },
  rgbToArgb(rgb, alpha = "FF") { return (alpha + rgb.replace("#", "")).toUpperCase(); },
};

// Talks to the NEXUS backend: REST with the API token, and one WebSocket for live events and streamed text. In the
// browser editions both go to the Python backend running in this tab (runtime.js) instead of a server.
import { BridgeSocket, bridgeFetch, IN_BROWSER } from "./runtime.js";

const tokenMeta = document.querySelector('meta[name="nexus-token"]');
let TOKEN = (tokenMeta && tokenMeta.content) || "";
if (!TOKEN) {
  try {
    const q = new URLSearchParams(location.search).get("token");
    if (q) { localStorage.setItem("nexus-token", q); history.replaceState(null, "", location.pathname); }
    TOKEN = q || localStorage.getItem("nexus-token") || "";
  } catch { /* storage can be unavailable */ }
}

export class ApiError extends Error {
  constructor(status, detail) { super(detail); this.status = status; }
}

async function call(method, path, body, opts = {}) {
  const headers = { "X-Nexus-Token": TOKEN };
  let payload;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const r = await (IN_BROWSER ? bridgeFetch : fetch)(path, { method, headers, body: payload, signal: opts.signal });
  if (opts.raw) { if (!r.ok) throw new ApiError(r.status, await r.text()); return r; }
  const text = await r.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!r.ok) {
    let msg = data && data.detail ? data.detail : `${r.status} ${r.statusText}`;
    if (Array.isArray(msg)) msg = msg.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
    throw new ApiError(r.status, msg);
  }
  return data;
}

export const api = {
  get: (p, o) => call("GET", p, undefined, o),
  post: (p, b, o) => call("POST", p, b === undefined ? {} : b, o),
  put: (p, b) => call("PUT", p, b),
  patch: (p, b) => call("PATCH", p, b),
  del: (p) => call("DELETE", p),
  upload: (p, form) => call("POST", p, form),
  raw: (p) => call("GET", p, undefined, { raw: true }),
  token: () => TOKEN,
};

// ------------------------------------------------------------------------------------------- live stream
export class Live {
  constructor() { this.handlers = new Set(); this.status = "connecting"; this.retry = 0; this.onstatus = null; }
  on(fn) { this.handlers.add(fn); return () => this.handlers.delete(fn); }
  connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    let ws;
    try { ws = IN_BROWSER ? new BridgeSocket() : new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(TOKEN)}`); } catch { return this.later(); }
    this.ws = ws;
    ws.onopen = () => { this.retry = 0; this.set("live"); };
    ws.onmessage = (e) => {
      let m; try { m = JSON.parse(e.data); } catch { return; }
      for (const h of this.handlers) { try { h(m); } catch (err) { console.error(err); } }
    };
    ws.onclose = () => { this.set("down"); this.later(); };
    ws.onerror = () => { try { ws.close(); } catch { /* closing */ } };
  }
  later() { this.retry = Math.min(this.retry + 1, 6); setTimeout(() => this.connect(), 400 * 2 ** this.retry); }
  set(s) { this.status = s; if (this.onstatus) this.onstatus(s); }
}

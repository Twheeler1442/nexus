// Where the backend lives. "local": the Python server that served this page. "web" and "claude": the same Python
// package running in a Web Worker in this tab (CPython on WebAssembly), reached through the fetch and socket shims
// below, so the rest of the interface cannot tell the difference.
export const EDITION = document.documentElement.dataset.edition || "local";
export const IN_BROWSER = EDITION !== "local";
const PYODIDE_CDN = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/";

let worker = null, seq = 0, ready = null;
const pending = new Map(), sockets = new Map(), listeners = new Set();
export const info = { edition: EDITION, summary: null, saved: null, persistent: null, log: [] };

function emit(ev) { info.log.push(ev); for (const f of listeners) { try { f(ev); } catch (e) { console.error(e); } } }
export function onRuntime(fn) { listeners.add(fn); for (const ev of info.log) fn(ev); return () => listeners.delete(fn); }

// ------------------------------------------------------------------------------------- claude.ai capabilities
const hostCalls = new Map();
async function capability(name) {
  try { return window.claude && window.claude.use ? await window.claude.use(name) : null; } catch { return null; }
}
async function hostOp(m) {
  const reply = (ok, value, error) => worker.postMessage({ t: "host-reply", id: m.id, ok, value, error });
  if (m.op === "abort") { for (const c of hostCalls.values()) c.abort(); hostCalls.clear(); return reply(true, "null"); }
  if (m.op !== "sample") return reply(false, null, `unknown host operation ${m.op}`);
  const sample = await capability("sample");
  if (!sample) return reply(false, null, "not_granted: Claude is not available on this page");
  const p = JSON.parse(m.payload);
  const ctrl = new AbortController(); hostCalls.set(m.id, ctrl);
  try {
    const res = await sample(p.messages, {
      modelTier: p.modelTier || "default", cache: false, signal: ctrl.signal,
      onText: m.stream ? ({ text }) => worker.postMessage({ t: "host-text", id: m.id, text }) : undefined,
    });
    reply(true, JSON.stringify({ text: res.text || "", truncated: !!res.truncated }));
  } catch (e) {
    reply(false, null, `${(e && e.code) || "error"}: ${(e && e.message) || e}`);
  } finally { hostCalls.delete(m.id); }
}

// ------------------------------------------------------------------------------------------------------ start
export function start() {
  if (!IN_BROWSER) return Promise.resolve(null);
  if (ready) return ready;
  ready = new Promise((resolve, reject) => {
    const base = new URL("./", document.baseURI).href;
    const selfHosted = document.documentElement.dataset.pyodide === "self";
    try { worker = new Worker(new URL("./js/worker.js", document.baseURI), { type: "module" }); }
    catch (e) { reject(new Error(`This browser cannot start the NEXUS worker: ${e.message}`)); return; }
    // a boot that stops producing news says so, instead of looking frozen
    let lastNews = performance.now(), stage = "starting", done = false;
    const watch = setInterval(() => {
      if (done) return clearInterval(watch);
      const s = Math.round((performance.now() - lastNews) / 1000);
      if (s >= 30) emit({ t: "progress", stage, detail: `No progress for ${s} s while loading ${stage}. Check the connection, or reload to retry.`, frac: 0.05, stall: true });
    }, 10000);
    worker.onmessage = (e) => {
      const m = e.data;
      lastNews = performance.now();
      if (m.t === "progress" && !m.stall) stage = m.detail;
      if (m.t === "ready" || m.t === "fatal") done = true;
      if (m.t === "progress" || m.t === "bytes") emit(m);
      else if (m.t === "ready") { info.summary = m.summary; info.persistent = m.summary.persistent; emit(m); resolve(m.summary); }
      else if (m.t === "fatal") { emit(m); reject(new Error(m.message)); }
      else if (m.t === "http") {
        const p = pending.get(m.id); pending.delete(m.id);
        if (!p) return;
        if (m.error) p.resolve(new Response(JSON.stringify({ detail: m.error }), { status: 500, headers: { "content-type": "application/json" } }));
        else p.resolve(new Response(m.status === 204 ? null : m.body, { status: m.status, headers: m.headers }));
      } else if (m.t === "ws") { const s = sockets.get(m.cid); if (s) s._event(m.ev, m.data); }
      else if (m.t === "host") hostOp(m);
      else if (m.t === "saved") { info.saved = m.at; emit(m); }
      else if (m.t === "save-error") emit(m);
    };
    worker.onerror = (e) => { emit({ t: "fatal", message: e.message || "worker failed to load" }); reject(new Error(e.message || "worker failed")); };
    const caps = [];
    worker.postMessage({ t: "init", cfg: { edition: EDITION, pyBase: selfHosted ? base + "pyodide/" : PYODIDE_CDN, bundle: base + "py/", capabilities: caps, packed: document.documentElement.dataset.packed === "b64" } });
    if (EDITION === "claude") capability("sample").then((s) => { if (s) worker.postMessage({ t: "caps", caps: ["sample"] }); });
    const flush = () => { try { worker.postMessage({ t: "flush" }); } catch { /* closing */ } };
    addEventListener("pagehide", flush);
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flush(); });
    try { navigator.storage && navigator.storage.persist && navigator.storage.persist(); } catch { /* optional */ }
  });
  return ready;
}

// ------------------------------------------------------------------------------------------------ fetch shim
export async function bridgeFetch(url, init = {}) {
  await start();
  const headers = [];
  new Headers(init.headers || {}).forEach((v, k) => headers.push([k, v]));
  let body = null;
  if (init.body instanceof FormData) {
    const r = new Response(init.body);
    headers.push(["content-type", r.headers.get("content-type")]);
    body = await r.arrayBuffer();
  } else if (typeof init.body === "string") body = new TextEncoder().encode(init.body).buffer;
  else if (init.body) body = await new Response(init.body).arrayBuffer();
  const id = ++seq;
  const path = typeof url === "string" ? url : url.toString();
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    if (init.signal) init.signal.addEventListener("abort", () => { pending.delete(id); reject(new DOMException("aborted", "AbortError")); });
    worker.postMessage({ t: "http", id, method: (init.method || "GET").toUpperCase(), url: path, headers, body }, body ? [body] : []);
  });
}

// ----------------------------------------------------------------------------------------------- socket shim
export class BridgeSocket {
  constructor() {
    this.cid = ++seq; this.readyState = 0;
    this.onopen = this.onmessage = this.onclose = this.onerror = null;
    sockets.set(this.cid, this);
    start().then(() => worker.postMessage({ t: "ws-open", cid: this.cid }), () => this._event("close", "1011"));
  }
  _event(ev, data) {
    if (ev === "open") { this.readyState = 1; if (this.onopen) this.onopen({}); }
    else if (ev === "message") { if (this.onmessage) this.onmessage({ data }); }
    else if (ev === "close" && this.readyState !== 3) { this.readyState = 3; sockets.delete(this.cid); if (this.onclose) this.onclose({ code: Number(data) }); }
  }
  send(text) { if (this.readyState === 1) worker.postMessage({ t: "ws-send", cid: this.cid, text }); }
  close() { if (this.readyState < 2) { this.readyState = 2; worker.postMessage({ t: "ws-close", cid: this.cid }); } }
}

// ----------------------------------------------------------------------------------- page-level affordances
export async function saveFile(name, blob) {
  if (EDITION === "claude") {
    const dl = await capability("downloads");
    if (!dl) throw new Error("Saving files is not available in this view");
    await dl.save({ filename: name, data: blob });
    return;
  }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = name;
  document.body.append(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

export async function desktopInstall() {
  if (EDITION !== "claude") return null;
  const d = await capability("desktop");
  if (!d || !d.install) return null;
  try { return { state: await d.install.state(), request: () => d.install.request(), open: d.open ? () => d.open() : null }; } catch { return null; }
}

// Hosts that refuse binary files (claude.ai serves only listed types) get them as base64 inside JSON: the build
// marks the page with data-packed="b64" and writes X.b64.json next to where X would be.
export const decodeB64 = (b64) => { const s = atob(b64); const out = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i); return out; };
export async function fetchBinary(url) {
  if (document.documentElement.dataset.packed === "b64") {
    const r = await fetch(url + ".b64.json");
    if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
    return decodeB64(await r.json()).buffer;
  }
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.arrayBuffer();
}

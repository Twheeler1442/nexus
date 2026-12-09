// The browser editions' backend: CPython (Pyodide) in this Web Worker runs the same NEXUS package a computer runs.
// The page talks to it with the messages below; files persist to IndexedDB between visits.
let py = null, bridge = null, cfg = null, dirty = false, syncing = false, persistent = false, pendingCaps = null;
const hostPending = new Map();
let hostSeq = 0;

const post = (m, transfer) => postMessage(m, transfer || []);
const progress = (stage, detail, frac) => post({ t: "progress", stage, detail, frac });

function hostCall(op, payload, onText) {
  return new Promise((resolve, reject) => {
    const id = ++hostSeq;
    hostPending.set(id, { resolve, reject, onText });
    post({ t: "host", id, op, payload, stream: !!onText });
  });
}

async function fetchBytes(url, label) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${label}: HTTP ${r.status}`);
  const total = Number(r.headers.get("content-length")) || 0;
  const reader = r.body.getReader();
  const parts = []; let got = 0, last = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value); got += value.length;
    if (got - last > 262144) { last = got; post({ t: "bytes", label, got, total }); }
  }
  post({ t: "bytes", label, got, total: total || got });
  const out = new Uint8Array(got); let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}

// Every file the Python runtime loads goes through here: byte progress for the boot log, and on hosts that refuse
// archives (claude.ai) the .zip and .whl files are read from their base64 copies (X.b64.json) and handed over unchanged.
function wrapFetch(base, packed) {
  const real = self.fetch.bind(self);
  let got = 0;
  self.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : String(input.url || input);
    if (!url.startsWith(base)) return real(input, init);
    const name = url.slice(base.length).split("?")[0];
    const isPacked = packed && /\.(zip|whl)$/.test(name);
    // a packed file is not the bytes the integrity hash names, so the hash is checked after unpacking instead
    const integrity = isPacked && init && init.integrity;
    const opts = integrity ? Object.fromEntries(Object.entries(init).filter(([k]) => k !== "integrity")) : init;
    const r = await real(isPacked ? url + ".b64.json" : input, opts);
    if (!r.ok) return r;
    const reader = r.body.getReader(); const parts = []; let n = 0, last = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      parts.push(value); n += value.length; got += value.length;
      if (got - last > 524288) { last = got; post({ t: "bytes", label: "Python runtime and packages", got, total: 0 }); }
    }
    let bytes = new Uint8Array(n); let o = 0;
    for (const p of parts) { bytes.set(p, o); o += p.length; }
    if (isPacked) bytes = b64(JSON.parse(new TextDecoder().decode(bytes)));
    if (integrity && integrity.startsWith("sha256-")) {
      const d = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
      let bin = ""; for (const c of d) bin += String.fromCharCode(c);
      if ("sha256-" + btoa(bin) !== integrity) throw new TypeError(`integrity check failed for ${name}`);
    }
    const type = name.endsWith(".wasm") ? "application/wasm" : name.endsWith(".mjs") || name.endsWith(".js") ? "text/javascript" : name.endsWith(".json") ? "application/json" : "application/octet-stream";
    post({ t: "bytes", label: "Python runtime and packages", got, total: 0 });
    return new Response(bytes, { status: 200, headers: { "Content-Type": type } });
  };
}

function b64(s) { const bin = atob(s); const out = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i); return out; }

function syncfs(populate) {
  return new Promise((res, rej) => py.FS.syncfs(populate, (err) => (err ? rej(err) : res())));
}

async function save() {
  if (!persistent || !dirty || syncing) return;
  syncing = true; dirty = false;
  try { await syncfs(false); post({ t: "saved", at: Date.now() }); }
  catch (e) { dirty = true; post({ t: "save-error", message: String(e && e.message || e) }); }
  finally { syncing = false; }
}

async function init(c) {
  cfg = c;
  const t0 = performance.now();
  progress("runtime", "Python runtime (WebAssembly)", 0.04);
  wrapFetch(cfg.pyBase, cfg.packed);
  const { loadPyodide } = await import(cfg.pyBase + "pyodide.mjs");
  py = await loadPyodide({ indexURL: cfg.pyBase, stdout: () => {}, stderr: (s) => console.warn("[py]", s) });
  progress("runtime", `CPython ${py.version} ready in ${Math.round(performance.now() - t0)} ms`, 0.22);

  const pkgs = ["numpy", "pydantic", "cryptography", "lxml", "httpx", "fastapi", "anyio"];
  await py.loadPackage(pkgs, { messageCallback: (m) => { if (/^Loaded/.test(m)) progress("packages", m, 0.4); }, errorCallback: (m) => console.warn(m) });
  progress("packages", `${pkgs.length} compiled packages loaded`, 0.5);

  const bundle = JSON.parse(new TextDecoder().decode(await fetchBytes(cfg.bundle + "nexus-py.json", "NEXUS code")));
  for (const [path, text] of Object.entries(bundle.files)) {
    const full = "/lib/py/" + path;
    py.FS.mkdirTree(full.slice(0, full.lastIndexOf("/")));
    py.FS.writeFile(full, text);
  }
  const data = "/lib/py/nexus/data/";
  py.FS.mkdirTree(data);
  for (const f of bundle.data) {
    const packed = cfg.packed && (bundle.packed || []).includes(f);
    const bytes = packed ? b64(JSON.parse(new TextDecoder().decode(await fetchBytes(cfg.bundle + f + ".b64.json", f)))) : await fetchBytes(cfg.bundle + f, f);
    py.FS.writeFile(data + f, bytes);
  }
  progress("code", `${Object.keys(bundle.files).length} Python modules, ${bundle.data.length} data files`, 0.7);

  py.FS.mkdirTree("/nexus");
  try {
    py.FS.mount(py.FS.filesystems.IDBFS, {}, "/nexus");
    await syncfs(true);
    persistent = true;
  } catch (e) {
    console.warn("IndexedDB unavailable, keeping data in memory", e);
  }
  progress("storage", persistent ? "Your data: IndexedDB in this browser" : "Storage unavailable here: this session only", 0.78);

  py.globals.set("EDITION", cfg.edition);
  py.globals.set("CAPS", py.toPy(cfg.capabilities || []));
  py.globals.set("HOST_CALL", hostCall);
  await py.runPythonAsync(`
import sys
sys.path.insert(0, "/lib/py")
from nexus.browser import Bridge
bridge = Bridge(EDITION, "/nexus", list(CAPS), HOST_CALL)
`);
  bridge = py.globals.get("bridge");
  if (pendingCaps) bridge.set_capabilities(py.toPy(pendingCaps));
  const summary = (await bridge.start()).toJs({ dict_converter: Object.fromEntries });
  dirty = true; await save();
  setInterval(save, 1200);
  progress("ready", "NEXUS backend running in this tab", 0.85);
  post({ t: "ready", summary: { ...summary, persistent, ms: Math.round(performance.now() - t0) } });
}

async function http(m) {
  try {
    const r = await bridge.http(m.method, m.url, JSON.stringify(m.headers || []), m.body ? new Uint8Array(m.body) : null);
    const o = r.toJs({ dict_converter: Object.fromEntries });
    r.destroy();
    const body = o.body instanceof Uint8Array ? o.body : new Uint8Array(o.body || []);
    post({ t: "http", id: m.id, status: o.status, headers: JSON.parse(o.headers), body: body.buffer }, [body.buffer]);
    if (m.method !== "GET") dirty = true;
  } catch (e) {
    post({ t: "http", id: m.id, status: 500, headers: [["content-type", "application/json"]], error: String(e && e.message || e) });
  }
}

// Before the backend is up, any uncaught failure ends the boot with its message instead of leaving it waiting.
const bootFail = (msg) => { if (!bridge) post({ t: "fatal", message: String(msg).slice(0, 300) }); };
self.addEventListener("error", (e) => bootFail(e.message || "the worker stopped"));
self.addEventListener("unhandledrejection", (e) => bootFail((e.reason && (e.reason.message || e.reason)) || "a load failed"));

onmessage = async (e) => {
  const m = e.data;
  try {
    if (m.t === "init") await init(m.cfg);
    else if (m.t === "http") await http(m);
    else if (m.t === "ws-open") await bridge.ws_open(m.cid, (ev, data) => { if (ev === "message") dirty = true; post({ t: "ws", cid: m.cid, ev, data }); });
    else if (m.t === "ws-send") bridge.ws_send(m.cid, m.text);
    else if (m.t === "ws-close") bridge.ws_close(m.cid);
    else if (m.t === "caps" && !bridge) pendingCaps = m.caps;
    else if (m.t === "caps") { bridge.set_capabilities(py.toPy(m.caps)); const s = await bridge.start(); s.destroy(); dirty = true; }
    else if (m.t === "flush") { dirty = true; await save(); }
    else if (m.t === "host-text") { const p = hostPending.get(m.id); if (p && p.onText) p.onText(m.text); }
    else if (m.t === "host-reply") {
      const p = hostPending.get(m.id); hostPending.delete(m.id);
      if (p) (m.ok ? p.resolve(m.value) : p.reject(new Error(m.error)));
    }
  } catch (err) {
    if (m.t === "init") post({ t: "fatal", message: String(err && err.message || err) });
    else console.error(err);
  }
};

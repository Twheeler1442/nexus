// Small DOM helpers shared by every workspace.
export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "html") el.innerHTML = v;
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => [...r.querySelectorAll(s)];
export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
export function mount(el, ...kids) { clear(el).append(...kids.flat().filter(Boolean)); return el; }

let toastTimer;
export function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false; t.classList.toggle("err", !!err);
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, err ? 6000 : 3200);
}

export function sheet(...content) {
  const s = $("#sheet");
  mount($("#sheet-body"), ...content);
  s.hidden = false;
  const close = () => { s.hidden = true; };
  $("#sheet-x").onclick = close;
  s.onclick = (e) => { if (e.target === s) close(); };
  return close;
}
export function closeSheet() { $("#sheet").hidden = true; }

export async function guard(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; } catch (e) { toast(e.message || String(e), true); throw e; }
}

export const fmt = {
  usd: (v, d = 4) => (v === null || v === undefined ? "n/a" : v === 0 ? "$0" : v < 0.01 ? `$${v.toFixed(d)}` : `$${v.toFixed(2)}`),
  ms: (v) => (v === null || v === undefined ? "n/a" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`),
  n: (v) => (v === null || v === undefined ? "n/a" : Number(v).toLocaleString()),
  bytes: (b) => (b === null || b === undefined ? "n/a" : b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : b > 1e3 ? `${(b / 1e3).toFixed(1)} KB` : `${b} B`),
  ago(ts) {
    const t = typeof ts === "number" ? ts * 1000 : Date.parse(ts);
    if (!t) return "";
    const s = (Date.now() - t) / 1000;
    if (s < 50) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  },
  time: (ts) => new Date(typeof ts === "number" ? ts * 1000 : Date.parse(ts)).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" }),
  val(v) { return Array.isArray(v) ? v.join(", ") : typeof v === "object" && v !== null ? JSON.stringify(v) : String(v); },
};

export function dot(status) { return h("span", { class: `status-dot st-${status}` }); }

// A sortable table from rows; columns are [key, label, render?]
export function table(rows, columns, { onRow, empty = "Nothing here yet.", sortable = true } = {}) {
  if (!rows || !rows.length) return h("div", { class: "empty" }, empty);
  let sortKey = null, asc = true;
  const tbody = h("tbody");
  const draw = () => {
    clear(tbody);
    const data = sortKey ? [...rows].sort((a, b) => {
      const x = a[sortKey], y = b[sortKey];
      return (x > y ? 1 : x < y ? -1 : 0) * (asc ? 1 : -1);
    }) : rows;
    for (const r of data) {
      const tr = h("tr", { class: onRow ? "click" : "" }, columns.map(([k, , render, cls]) => h("td", { class: cls || "" }, render ? render(r) : r[k] ?? "")));
      if (onRow) tr.addEventListener("click", (e) => { if (!e.target.closest("button,input,select,a")) onRow(r); });
      tbody.append(tr);
    }
  };
  const head = h("tr", {}, columns.map(([k, label]) => {
    const th = h("th", { class: sortable && k ? "sort" : "" }, label);
    if (sortable && k) th.onclick = () => { asc = sortKey === k ? !asc : true; sortKey = k; draw(); };
    return th;
  }));
  draw();
  return h("table", { class: "t" }, h("thead", {}, head), tbody);
}

export function tabs(names, active, onPick) {
  const bar = h("div", { class: "ws-tabs", role: "tablist" });
  for (const [key, label] of names) {
    const b = h("button", { class: key === active ? "on" : "", role: "tab" }, label);
    b.onclick = () => { $$("button", bar).forEach((x) => x.classList.remove("on")); b.classList.add("on"); onPick(key); };
    bar.append(b);
  }
  return bar;
}

export function field(label, input) { return h("label", { class: "f" }, label, input); }
export function input(attrs = {}) { return h("input", { class: "in", ...attrs }); }
export function select(options, value, attrs = {}) {
  const s = h("select", { class: "in", ...attrs });
  for (const o of options) {
    const [v, l] = Array.isArray(o) ? o : [o, o];
    s.append(h("option", { value: v, selected: String(v) === String(value) ? "" : null }, l));
  }
  return s;
}
export function confirm2(btn, label, fn) {
  // two-step confirmation for destructive actions: first click arms, second click runs
  let armed = false, timer;
  btn.addEventListener("click", async () => {
    if (!armed) { armed = true; const old = btn.textContent; btn.textContent = label; btn.classList.add("danger"); timer = setTimeout(() => { armed = false; btn.textContent = old; }, 3500); return; }
    clearTimeout(timer); armed = false; await fn();
  });
  return btn;
}

export function download(name, blob) {
  const a = h("a", { href: URL.createObjectURL(blob), download: name });
  document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

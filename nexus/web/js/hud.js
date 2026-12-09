// Heads-up telemetry around the hologram. Every number is measured: the ring's 120 ticks are the last two minutes of
// events, one tick per second, brighter for more events and red for errors; the readouts come from the event stream
// and the server state. Nothing here animates on its own.
import { fmt, h } from "./ui.js";
import { info as rt, EDITION } from "./runtime.js";
import { category, COLORS } from "./palette.js";

const N = 120;
const NS = "http://www.w3.org/2000/svg";
const svg = (tag, attrs) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; };
const SHOW = new Set(["face", "head", "brain", "diagnostic", "exploded"]);

export class HUD {
  constructor(stage, S) {
    this.S = S;
    this.buckets = new Map(); // second -> {n, err, cat}
    this.stream = [];          // [ms, chars]
    this.last = null; this.ctx = null; this.st = null; this.task = null;
    this.root = h("div", { class: "hud", "aria-hidden": "true" });
    this.ring = svg("svg", { class: "hud-ring" });
    this.ticks = [];
    for (let i = 0; i < N; i++) { const l = svg("line", {}); this.ticks.push(l); this.ring.append(l); }
    this.outer = svg("circle", { class: "hud-c" }); this.inner = svg("circle", { class: "hud-c faint" });
    this.cap = h("div", { class: "hud-cap" });
    this.ring.append(this.outer, this.inner);
    this.panel = h("div", { class: "hud-panel" });
    this.root.append(this.ring, this.cap, this.panel);
    stage.append(this.root);
    this.cells = {};
    for (const [k, label] of [["run", "Runtime"], ["call", "Last call"], ["task", "This task"], ["rate", "Stream"], ["ctx", "Context"], ["mind", "Profile"], ["spend", "Today"], ["evm", "Events"]]) {
      const v = h("b"), sub = h("i");
      this.cells[k] = { v, sub };
      this.panel.append(h("div", { class: "hud-cell" }, h("span", {}, label), v, sub));
    }
    setInterval(() => this.draw(), 500);
  }

  onMessage(m) {
    if (m.kind === "hello") { for (const e of m.recent || []) this.count(e); return; }
    if (m.kind === "delta") { this.stream.push([performance.now(), (m.text || "").length]); return; }
    if (m.kind !== "event") return;
    this.count(m);
    if (m.type === "model.response") {
      const x = m.meta || {};
      this.last = { p: m.provider_id, model: m.model_id, ms: m.duration_ms, out: x.tokens_out, cost: x.cost_usd ?? x.cost, fixture: m.fixture };
      // what this task has cost so far, call by call: which models, which tiers, how many tokens
      if (!this.task || this.task.t !== m.trace_id) this.task = { t: m.trace_id, calls: 0, cost: 0, tokens: 0, models: new Map() };
      const tk = this.task;
      tk.calls++; tk.cost += x.cost_usd || 0; tk.tokens += (x.tokens_in || 0) + (x.tokens_out || 0);
      tk.models.set(m.model_id, x.tier || "");
    } else if (m.type === "budget.fallback") { this.fallback = { t: m.trace_id, to: m.model_id };
    } else if (m.type === "context.search") this.ctx = { cand: (m.meta || {}).candidates, held: this.ctx && this.ctx.t === m.trace_id ? this.ctx.held : 0, t: m.trace_id };
    else if (m.type === "context.withheld") { const r = (m.meta || {}).reasons; const n = Array.isArray(r) ? r.length : r && typeof r === "object" ? Object.values(r).reduce((a, b) => a + (Number(b) || 0), 0) : 1; this.ctx = { ...(this.ctx || {}), held: n, t: m.trace_id }; }
  }

  count(e) {
    const s = Math.floor((e.ts || Date.now() / 1000));
    const b = this.buckets.get(s) || { n: 0, err: 0, cat: null };
    b.n++; if (e.status === "error") b.err++;
    b.cat = b.cat || category(e);
    this.buckets.set(s, b);
  }

  setState(st) { this.st = st; }

  draw() {
    const v = this.S.view;
    const on = v && SHOW.has(v.mode) && v.prefs.hud !== false && !document.hidden;
    this.root.hidden = !on;
    const Wst = this.root.clientWidth, Lst = v && v.inset && Wst > 700 ? v.inset : 0;
    const panelOn = on && Wst - Lst >= 820;  // only when it leaves the hologram room
    this.panel.hidden = !panelOn;
    if (v) v.insetR = panelOn ? 226 : 0;
    if (!on) return;
    const st = this.st;
    const W = this.root.clientWidth, H = this.root.clientHeight;
    const L = v.inset && W > 700 ? v.inset : 0, Rr = v.insetR || 0;
    const cx = (W + L - Rr) / 2, cy = H / 2 + 6, R = Math.max(110, Math.min(W - L - Rr, H) * 0.44);
    this.ring.setAttribute("viewBox", `0 0 ${W} ${H}`);
    this.outer.setAttribute("cx", cx); this.outer.setAttribute("cy", cy); this.outer.setAttribute("r", R);
    this.inner.setAttribute("cx", cx); this.inner.setAttribute("cy", cy); this.inner.setAttribute("r", R - 18);
    const now = Math.floor(Date.now() / 1000);
    let total = 0, peak = 1;
    for (let i = 0; i < N; i++) { const b = this.buckets.get(now - i); if (b) { total += b.n; peak = Math.max(peak, b.n); } }
    for (let i = 0; i < N; i++) {
      const b = this.buckets.get(now - i);
      const a = -Math.PI / 2 + (i / N) * Math.PI * 2;
      const k = b ? 0.35 + 0.65 * Math.min(1, b.n / peak) : 0;
      const len = 5 + k * 13;
      const l = this.ticks[i];
      l.setAttribute("x1", cx + Math.cos(a) * (R - 2)); l.setAttribute("y1", cy + Math.sin(a) * (R - 2));
      l.setAttribute("x2", cx + Math.cos(a) * (R - 2 - len)); l.setAttribute("y2", cy + Math.sin(a) * (R - 2 - len));
      l.setAttribute("stroke", b ? (b.err ? COLORS.error : COLORS[b.cat] || "#48e0ff") : "#48e0ff");
      l.setAttribute("stroke-opacity", b ? 0.35 + 0.6 * k : 0.12);
    }
    for (const s of this.buckets.keys()) if (s < now - N - 5) this.buckets.delete(s);
    this.cap.style.left = `${cx}px`; this.cap.style.top = `${Math.min(H - 70, cy + R + 6)}px`;
    const extra = this.panel.hidden && this.last ? ` · last call ${this.last.p} ${fmt.ms(this.last.ms)}` : "";
    this.cap.textContent = `${total} events in the last 2 minutes, one tick per second${extra}`;

    const c = this.cells;
    const ed = { local: "Python server", web: `CPython ${(rt.summary || {}).python || ""} · WebAssembly`, claude: "WebAssembly · claude.ai" }[EDITION];
    c.run.v.textContent = ed; c.run.sub.textContent = EDITION === "local" ? "this computer" : rt.persistent ? "data in this browser" : "session only";
    if (this.last) {
      c.call.v.textContent = `${this.last.p || "?"} / ${this.last.model || "?"}`;
      c.call.sub.textContent = `${fmt.ms(this.last.ms)}${this.last.out ? ` · ${this.last.out} tokens out` : ""}${this.last.fixture ? " · test fixture" : ""}`;
    } else { c.call.v.textContent = "none yet"; c.call.sub.textContent = ""; }
    if (this.task) {
      const tk = this.task;
      c.task.v.textContent = `${fmt.usd(tk.cost, 4)} · ${tk.calls} call${tk.calls === 1 ? "" : "s"}`;
      const names = [...tk.models.entries()].map(([mm, tier]) => `${mm}${tier ? ` (${tier})` : ""}`);
      const fb = this.fallback && this.fallback.t === tk.t ? " · budget hit, switched to free" : "";
      c.task.sub.textContent = `${fmt.n(tk.tokens)} tokens · ${names.slice(0, 2).join(", ")}${names.length > 2 ? ` +${names.length - 2}` : ""}${fb}`;
    } else { c.task.v.textContent = "none yet"; c.task.sub.textContent = "cost per model call, live"; }
    const t = performance.now();
    this.stream = this.stream.filter(([ms]) => t - ms < 3000);
    const chars = this.stream.reduce((a, [, n]) => a + n, 0);
    c.rate.v.textContent = chars ? `≈ ${Math.round(chars / 4 / 3)} tokens/s` : "idle";
    c.rate.sub.textContent = chars ? "estimated from characters, last 3 s" : "no text streaming";
    c.ctx.v.textContent = this.ctx ? `${this.ctx.cand ?? "?"} considered` : "n/a";
    c.ctx.sub.textContent = this.ctx ? `${this.ctx.held || 0} withheld by your rules` : "before the first answer";
    if (st) {
      const k = st.counts || {};
      c.mind.v.textContent = `${fmt.n(k.facts || 0)} facts · ${fmt.n(k.memories || 0)} memories`;
      c.mind.sub.textContent = `${fmt.n(k.documents || 0)} documents · ${st.review} to review`;
      const b = st.budget.daily;
      c.spend.v.textContent = `${fmt.usd(b.spent, 3)} of ${fmt.usd(b.cap)}`;
      c.spend.sub.textContent = b.cap ? `${Math.round((b.spent / b.cap) * 100)}% of the daily budget` : "no daily cap";
    }
    c.evm.v.textContent = `${total} / 2 min`;
    c.evm.sub.textContent = `peak ${peak > 1 || total ? peak : 0} in one second`;
  }
}

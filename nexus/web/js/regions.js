// The Regions tab: every brain region, the NEXUS work mapped to it, how active it is right now (measured from events)
// and what last lit it. Picking one holds it lit in its colour and dims the rest; that is a selection, labelled as
// such, never shown as activity.
import { $, fmt, h, mount } from "./ui.js";
import { REGION_INFO, REGIONS, category, regionsFor } from "./palette.js";

const BRAIN_MODES = new Set(["head", "brain", "split", "diagnostic", "exploded"]);

export class RegionsPane {
  constructor(S) {
    this.S = S;
    this.hits = Object.fromEntries(REGIONS.map((r) => [r, []]));  // timestamps of events that lit each region
    this.last = {};
    this.focused = null;
    this.label = h("div", { class: "region-label", hidden: "" });
    $("#labels").append(this.label);
    this.timer = null;
  }

  onMessage(m) {
    if (m.kind === "hello") { for (const e of m.recent || []) this.count(e); return; }
    if (m.kind === "event") this.count(m);
  }

  count(e) {
    const ts = (e.ts || Date.now() / 1000) * 1000;
    for (const r of regionsFor(e)) { this.hits[r].push(ts); this.last[r] = { type: e.type, ts, cat: category(e) }; }
  }

  focus(name) {
    const v = this.S.view;
    if (!v || !v.brain) return;
    this.focused = this.focused === name ? null : name;
    v.brain.focus(this.focused, this.focused ? REGION_INFO[this.focused].color : null);
    if (this.focused && !BRAIN_MODES.has(v.mode)) { const b = document.querySelector('[data-mode="brain"]'); if (b) b.click(); }
    v.kick && v.kick();
    this.render();
    this.place();
  }

  place() {
    const v = this.S.view;
    if (!this.focused || !v || !v.brain || !v.camera) { this.label.hidden = true; return; }
    const c = v.brain.regionCenters[this.focused];
    if (!c) { this.label.hidden = true; return; }
    const p = v.brain.group.localToWorld(c.clone()).project(v.camera);
    const el = v.canvas;
    this.label.hidden = p.z > 1;
    this.label.style.left = `${((p.x + 1) / 2) * el.clientWidth}px`;
    this.label.style.top = `${((1 - p.y) / 2) * el.clientHeight}px`;
    this.label.textContent = `${REGION_INFO[this.focused].name} (selected)`;
    this.label.style.borderColor = REGION_INFO[this.focused].color;
    cancelAnimationFrame(this.raf);
    this.raf = requestAnimationFrame(() => this.place());
  }

  // built once; the timer only updates bars, counts and the last event, so a click never lands on a replaced button
  build(pane) {
    this.rows = {};
    const items = REGIONS.map((r) => {
      const info = REGION_INFO[r];
      const bar = h("em", { style: { background: info.color } }), n = h("span", { class: "region-n" }), last = h("span", { class: "region-last" });
      const btn = h("button", { class: "region", onclick: () => this.focus(r) },
        h("span", { class: "region-top" }, h("i", { style: { background: info.color } }), h("b", {}, info.name), n),
        h("span", { class: "region-bar" }, bar), h("span", { class: "region-tasks" }, info.tasks.join(" · ")), last);
      this.rows[r] = { btn, bar, n, last };
      return btn;
    });
    mount(pane, h("p", { class: "note" }, "Each region lights when NEXUS does the work listed under it; the bar is its activity now. Pick one to hold it lit and dim the rest (a selection, not activity). Pick it again to release it. The mapping is a labelled metaphor for which part of NEXUS is busy, not how a model thinks."), ...items);
  }

  render() {
    const pane = $("#pane-regions");
    if (!pane) return;
    if (!this.rows || !pane.contains(this.rows.prefrontal.btn)) this.build(pane);
    const v = this.S.view;
    const now = Date.now();
    REGIONS.forEach((r, i) => {
      this.hits[r] = this.hits[r].filter((t) => now - t < 120000);
      const row = this.rows[r], last = this.last[r];
      row.bar.style.width = `${Math.round((v && v.brain ? v.brain.act[i] : 0) * 100)}%`;
      row.n.textContent = `${this.hits[r].length} in 2 min`;
      row.last.textContent = last ? `Last lit by ${last.type}, ${fmt.ago(new Date(last.ts).toISOString())}` : "Not lit yet this session";
      row.btn.classList.toggle("on", this.focused === r);
      row.btn.setAttribute("aria-pressed", this.focused === r ? "true" : "false");
    });
    clearTimeout(this.timer);
    if (pane.classList.contains("on")) this.timer = setTimeout(() => this.render(), 700);
  }
}

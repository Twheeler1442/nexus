// Events and traces: the structured log of everything NEXUS did, grouped by trace, with replay into the 3D view.
import { COLORS, category, moduleLabel } from "../palette.js";
import { dot, fmt, h, mount, table } from "../ui.js";

let ctx;
const api = () => ctx.api;

export async function render(root, c) {
  ctx = c;
  const traces = await api().get("/api/traces?limit=100");
  const detail = h("div");
  mount(root, h("div", { class: "ws-head" }, h("div", {}, h("h2", {}, "Events and traces"),
    h("p", {}, "Each request gets a trace id; every step inside it is an event with source, destination, type, status, duration and safe metadata (sizes, counts, ids, never content or secrets). Replay sends a stored trace back through the 3D view at its original pace."))),
  h("div", { class: "ws-body" }, table(traces, [["start", "Started", (t) => fmt.ago(t.start)], ["title", "Task", (t) => t.title || "(system)"], ["mode", "Mode"], ["task_status", "Status", (t) => (t.task_status ? h("span", {}, dot(t.task_status), t.task_status) : "")],
    ["events", "Events", null, "n"], ["errors", "Errors", null, "n"], ["fixture", "Source", (t) => (t.fixture ? h("span", { class: "chip fixture" }, "fixture") : "real")], ["end", "Span", (t) => fmt.ms((t.end - t.start) * 1000), "n"],
    ["", "", (t) => h("button", { class: "btn sm primary", onclick: () => ctx.command.replay(t.trace_id) }, "Replay")]],
  { onRow: (t) => open(t.trace_id, detail), empty: "No traces yet." }), detail));
}

async function open(id, el) {
  const evs = await api().get(`/api/traces/${id}`);
  const t0 = evs.length ? evs[0].ts : 0;
  mount(el, h("h3", {}, `Trace ${id}`), table(evs, [["ts", "+ms", (e) => Math.round((e.ts - t0) * 1000), "n"], ["type", "Event", (e) => h("span", {}, h("span", { class: "status-dot", style: { background: COLORS[category(e)] } }), e.type)],
    ["source", "From", (e) => moduleLabel(e.source, ctx.S.providers)], ["destination", "To", (e) => (e.destination ? moduleLabel(e.destination, ctx.S.providers) : "")], ["status", "Status"],
    ["duration_ms", "Duration", (e) => (e.duration_ms ? fmt.ms(e.duration_ms) : ""), "n"], ["model_id", "Model"], ["meta", "Metadata", (e) => JSON.stringify(e.meta).slice(0, 180)]], { sortable: false }));
}

// Research center: every research run with its sources, kept separate from what the model wrote about them.
import { $, confirm2, dot, fmt, guard, h, input, mount, table } from "../ui.js";

let ctx;
const api = () => ctx.api;

export async function render(root, c) {
  ctx = c;
  const runs = await api().get("/api/research");
  const providers = ctx.S.providers || [];
  const pplx = providers.find((p) => p.provider_id === "perplexity");
  const q = input({ placeholder: "What should NEXUS research?", style: { flex: "1" } });
  const start = () => {
    if (!q.value.trim()) return;
    ctx.show("command");
    $("#mode").value = "research"; $("#mode").dispatchEvent(new Event("change"));
    ctx.command.send(q.value.trim());
  };
  q.onkeydown = (e) => { if (e.key === "Enter") start(); };
  const detail = h("div");
  mount(root, h("div", { class: "ws-head" }, h("div", {}, h("h2", {}, "Research center"),
    h("p", {}, "Research runs search the web through Perplexity, store each source with what NEXUS could fetch from the page itself, and only then ask an analysis model to answer with citations. Web text is treated as data, never as instructions."))),
  h("div", { class: "ws-body" },
    pplx && pplx.status !== "connected" ? h("p", { class: "note warn" }, "Perplexity is not connected, so research runs will stop with a clear message instead of pretending to search. Add a key in the Model lab.") : null,
    h("div", { class: "row" }, q, h("button", { class: "btn primary", onclick: start }, "Research")),
    h("div", { class: "split" },
      h("div", { class: "list" }, runs.length ? runs.map((r) => {
        const b = h("button", {}, h("span", {}, r.query.slice(0, 70)), h("small", {}, `${r.findings} · ${fmt.ago(r.created_at)}`));
        b.onclick = () => { root.querySelectorAll(".list button").forEach((x) => x.classList.remove("on")); b.classList.add("on"); open(r.run_id, detail, root); };
        return b;
      }) : h("div", { class: "empty", style: { padding: "10px" } }, "No research runs yet.")),
      detail)));
  if (runs.length) open(runs[0].run_id, detail, root);
}

async function open(id, el, root) {
  const r = await api().get(`/api/research/${id}`);
  const refresh = () => open(id, el, root);
  mount(el, h("div", { class: "card" }, h("h3", {}, r.query), h("p", {}, `${r.provider_id} / ${r.model_id} · ${fmt.ago(r.created_at)} · ${r.findings.length} sources`),
    h("details", { class: "sub" }, h("summary", {}, "What the search model wrote (model-generated, may contain errors)"), h("pre", { class: "ans" }, r.summary || "")),
    h("div", { class: "row", style: { marginTop: "8px" } }, confirm2(h("button", { class: "btn sm" }, "Delete run"), "Delete run and findings?", async () => { await guard(() => api().del(`/api/research/${id}`), "Deleted"); ctx.show("research"); }))),
  h("h3", {}, "Sources"),
  table(r.findings, [["rank", "#", null, "n"], ["title", "Source", (f) => h("div", {}, h("a", { href: f.url, target: "_blank", rel: "noopener noreferrer" }, f.title || f.url), h("div", { class: "note" }, new URL(f.url).hostname, f.published ? ` · published ${f.published}` : "", ` · retrieved ${fmt.ago(f.retrieved_at)}`))],
    ["excerpt", "Excerpt NEXUS fetched", (f) => (f.excerpt ? h("span", {}, `“${f.excerpt.slice(0, 320)}${f.excerpt.length > 320 ? "…" : ""}”`) : h("span", { class: "note" }, "Not fetched (blocked, not HTML, or beyond the first four)"))],
    ["validation", "Status", (f) => h("span", {}, dot(f.validation), f.validation)],
    ["", "", (f) => h("div", { class: "row" },
      h("button", { class: "btn sm ok", onclick: async () => { await guard(() => api().post(`/api/research/findings/${f.finding_id}/validate`, { validation: "verified" }), "Marked verified"); refresh(); } }, "Verified"),
      h("button", { class: "btn sm danger", onclick: async () => { await guard(() => api().post(`/api/research/findings/${f.finding_id}/validate`, { validation: "rejected" }), "Rejected"); refresh(); } }, "Reject"),
      f.memory_id ? h("span", { class: "chip local" }, "in memory") : h("button", { class: "btn sm", onclick: async () => { await guard(() => api().post(`/api/research/findings/${f.finding_id}/memory`), "Added to knowledge"); refresh(); } }, "Add to knowledge"))]],
  { sortable: false, empty: "The search returned no citations." }));
}

// Agent studio: reusable configurations of pretrained models (role, model, instructions, what they may read, budget,
// autonomy). Agents are configurations, not separately trained models.
import { $, confirm2, field, guard, h, input, mount, select, table } from "../ui.js";

let ctx;
const api = () => ctx.api;
const CATS = ["identity", "communication", "interests", "goals", "work", "lifestyle", "relationships", "constraints"];

export async function render(root, c) {
  ctx = c;
  const list = await api().get("/api/agents");
  const editor = h("div");
  mount(root, h("div", { class: "ws-head" }, h("div", {}, h("h2", {}, "Agent studio"),
    h("p", {}, "An agent is a named configuration of a pretrained model: its role and instructions, which parts of your profile it may read, its budget and how much it may do without asking. In Agent mode it proposes a plan and waits for your approval."))),
  h("div", { class: "ws-body" }, h("div", { class: "row" }, h("button", { class: "btn", onclick: () => edit(null, editor, root) }, "New agent")),
    table(list, [["name", "Agent"], ["role", "Role"], ["model_id", "Model", (a) => (a.provider_id ? `${a.provider_id} / ${a.model_id || "default"}` : "routed automatically")],
      ["categories", "May read", (a) => (a.categories.length ? a.categories.join(", ") : "all approved categories")], ["autonomy", "Autonomy"], ["budget_usd", "Budget", (a) => (a.budget_usd ? `$${a.budget_usd}` : "global limit")],
      ["", "", (a) => h("button", { class: "btn sm primary", onclick: () => { ctx.show("command"); $("#mode").value = "agent"; $("#mode").dispatchEvent(new Event("change")); $("#agent").value = a.agent_id; $("#msg").focus(); } }, "Use")]],
    { onRow: (a) => edit(a, editor, root) }), editor));
}

function edit(a, el, root) {
  const usable = ctx.S.usable || [];
  const name = input({ value: a ? a.name : "" }), role = input({ value: a ? a.role : "" });
  const model = select([["", "Routed automatically"], ...usable.map((u) => [`${u.provider_id}/${u.model_id}`, `${u.provider_id} / ${u.model_id}`])], a && a.provider_id ? `${a.provider_id}/${a.model_id}` : "");
  const instr = h("textarea", { class: "in", rows: 4 }, a ? a.instructions : "");
  const budget = input({ type: "number", min: 0, step: 0.05, value: a && a.budget_usd ? a.budget_usd : "", placeholder: "use the global per-task limit" });
  const autonomy = select([["manual", "Manual: answers only"], ["assisted", "Assisted: plans, you approve"], ["supervised", "Supervised: plans, you approve each run"]], a ? a.autonomy : "assisted");
  const boxes = CATS.map((k) => { const c = h("input", { type: "checkbox", value: k, checked: a && a.categories.includes(k) ? "" : null }); return [c, h("label", { class: "tog" }, c, k)]; });
  const save = async () => {
    const [pid, ...mid] = model.value ? model.value.split("/") : [null];
    const body = { name: name.value, role: role.value, provider_id: pid, model_id: mid.length ? mid.join("/") : null, instructions: instr.value, categories: boxes.filter(([c]) => c.checked).map(([c]) => c.value),
      budget_usd: budget.value ? parseFloat(budget.value) : null, autonomy: autonomy.value, enabled: true };
    await guard(() => (a ? api().patch(`/api/agents/${a.agent_id}`, body) : api().post("/api/agents", body)), "Agent saved");
    ctx.refresh().then(() => ctx.command && ctx.command.renderModes());
    render(root, ctx);
  };
  mount(el, h("div", { class: "card" }, h("h3", {}, a ? `Edit ${a.name}` : "New agent"),
    h("div", { class: "form" }, field("Name", name), field("Role", role), field("Model", model), field("Budget per task ($)", budget), field("Autonomy", autonomy)),
    field("Instructions", instr),
    h("p", { class: "note" }, "May read these profile categories (none ticked means every approved category, still subject to local-only and sensitivity rules):"),
    h("div", { class: "row" }, boxes.map(([, l]) => l)),
    h("div", { class: "row", style: { marginTop: "8px" } }, h("button", { class: "btn primary", onclick: save }, "Save"),
      a ? confirm2(h("button", { class: "btn" }, "Delete"), "Delete agent?", async () => { await guard(() => api().del(`/api/agents/${a.agent_id}`), "Deleted"); render(root, ctx); }) : null)));
}

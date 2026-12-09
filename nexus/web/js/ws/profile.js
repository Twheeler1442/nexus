// Personal profile and personal knowledge: characteristics with source, status, sensitivity and permitted use; a
// review queue; people and places; goals and projects; a graph; the change timeline; capture and permission settings.
import { $, confirm2, dot, field, fmt, guard, h, input, mount, select, sheet, closeSheet, table, tabs, toast } from "../ui.js";

let ctx, root, tab = "overview", cats = [], filter = { category: "", status: "", q: "" };
const api = () => ctx.api;
const STATUS = [["", "Confirmed and proposed"], ["confirmed", "Confirmed"], ["proposed", "Proposed"], ["archived", "Archived"], ["rejected", "Rejected"]];
const SENS = [["normal", "Normal"], ["personal", "Personal"], ["sensitive", "Sensitive"]];

export async function render(r, c) {
  ctx = c; root = r;
  cats = await api().get("/api/profile/categories");
  if (!render.bound) {
    window.addEventListener("nexus:review", () => { tab = "review"; render(root, ctx); });
    window.addEventListener("nexus:attr", (e) => openAttr(e.detail));
    render.bound = true;
  }
  const sum = await api().get("/api/profile/summary");
  const names = [["overview", "Overview"], ["attributes", "Characteristics"], ["review", `Review${sum.review ? ` (${sum.review})` : ""}`], ["entities", "People and places"],
    ["goals", "Goals and projects"], ["graph", "Graph"], ["timeline", "Change timeline"], ["capture", "Capture and permissions"]];
  const body = h("div", { class: "ws-body" });
  mount(root, h("div", { class: "ws-head" }, h("div", {}, h("h2", {}, "Personal profile"),
    h("p", {}, "What NEXUS knows about you, in real tables you control. Nothing said in chat becomes a fact until you confirm it. Each item shows where it came from, who may see it, and whether it ever leaves this computer."))),
  tabs(names, tab, (k) => { tab = k; draw(body, sum); }), body);
  draw(body, sum);
}

function catName(id) { const c = cats.find((x) => x.category_id === id); return c ? c.name : id; }
function chips(a) {
  return [a.local_only ? h("span", { class: "chip local", title: "Never sent to a remote model" }, "local-only") : null,
    a.sensitivity === "sensitive" ? h("span", { class: "chip sens", title: "Only sent where you allowed it" }, "sensitive") : a.sensitivity === "personal" ? h("span", { class: "chip" }, "personal") : null];
}

async function draw(body, sum) {
  if (tab === "overview") return overview(body, sum);
  if (tab === "attributes") return attributes(body);
  if (tab === "review") return review(body);
  if (tab === "entities") return entities(body);
  if (tab === "goals") return goals(body);
  if (tab === "graph") return graph(body);
  if (tab === "timeline") return timeline(body);
  if (tab === "capture") return capture(body);
}

// ----------------------------------------------------------------------------------------------- overview
function overview(body, sum) {
  const c = sum.counts;
  mount(body,
    h("div", { class: "cards" },
      h("div", { class: "card" }, h("div", { class: "big" }, c.confirmed), h("p", {}, "confirmed characteristics")),
      h("div", { class: "card click", onclick: () => { tab = "review"; render(root, ctx); } }, h("div", { class: "big", style: { color: c.proposed ? "var(--amber)" : "" } }, sum.review), h("p", {}, "waiting for your review")),
      h("div", { class: "card" }, h("div", { class: "big" }, sum.entities), h("p", {}, "people, pets, places and organizations")),
      h("div", { class: "card" }, h("div", { class: "big" }, `${sum.goals} / ${sum.projects}`), h("p", {}, "active goals / projects")),
      h("div", { class: "card" }, h("div", { class: "big", style: { color: "var(--green)" } }, c.local_only), h("p", {}, "local-only items (never sent to a remote model)")),
      h("div", { class: "card" }, h("div", { class: "big", style: { color: "var(--pink)" } }, c.sensitive), h("p", {}, "sensitive items (sent only where you allowed)"))),
    h("h3", {}, "By category"),
    h("div", { class: "cards" }, sum.categories.map((k) => h("div", { class: "card click", onclick: () => { filter = { category: k.category_id, status: "", q: "" }; tab = "attributes"; render(root, ctx); } },
      h("div", { class: "row" }, h("b", { class: "grow" }, k.name), k.default_sensitivity !== "normal" ? h("span", { class: `chip${k.default_sensitivity === "sensitive" ? " sens" : ""}` }, k.default_sensitivity) : null),
      h("p", {}, k.description), h("p", {}, `${k.confirmed || 0} confirmed${k.proposed ? ` · ${k.proposed} to review` : ""}`)))),
    addForm());
}

function addForm() {
  const cat = select(cats.map((c) => [c.category_id, c.name]), "interests");
  const key = input({ placeholder: "for example: prefers, likes, role, timezone" });
  const val = input({ placeholder: "value" });
  const type = select([["text", "Text"], ["number", "Number"], ["boolean", "Yes or no"], ["date", "Date"], ["list", "List (comma separated)"]], "text");
  const unit = input({ placeholder: "unit (optional)" });
  const sens = select([["", "Automatic"], ...SENS], "");
  const local = h("input", { type: "checkbox" });
  return h("div", { class: "card" }, h("h3", {}, "Add a characteristic"), h("p", {}, "Entered by you, so it is confirmed straight away. Sensitive wording (health, money, legal) is classified sensitive and kept local unless you say otherwise."),
    h("div", { class: "form" }, field("Category", cat), field("Key", key), field("Value", val), field("Type", type), field("Unit", unit), field("Sensitivity", sens),
      h("label", { class: "tog" }, local, "Local-only"),
      h("button", { class: "btn primary", onclick: async () => {
        await guard(() => api().post("/api/profile/attributes", { category_id: cat.value, attribute_key: key.value, value: val.value, value_type: type.value, unit: unit.value || null,
          sensitivity: sens.value || null, local_only: local.checked ? true : null }), "Added");
        render(root, ctx); ctx.refresh();
      } }, "Add")));
}

// --------------------------------------------------------------------------------------------- attributes
async function attributes(body) {
  const rows = await api().get(`/api/profile/attributes?${new URLSearchParams({ ...(filter.status && { status: filter.status }), ...(filter.category && { category: filter.category }), ...(filter.q && { q: filter.q }) })}`);
  const catSel = select([["", "All categories"], ...cats.map((c) => [c.category_id, c.name])], filter.category);
  const stSel = select(STATUS, filter.status);
  const q = input({ placeholder: "Search keys and values", value: filter.q });
  const apply = () => { filter = { category: catSel.value, status: stSel.value, q: q.value }; attributes(body); };
  catSel.onchange = apply; stSel.onchange = apply; q.onkeydown = (e) => { if (e.key === "Enter") apply(); };
  mount(body, h("div", { class: "row" }, catSel, stSel, q, h("button", { class: "btn", onclick: apply }, "Filter"), h("span", { class: "grow" }), h("span", { class: "note" }, `${rows.length} shown`)),
    h("div", { class: "scroll" }, table(rows, [
      ["category", "Category"], ["attribute_key", "Key"], ["value", "Value", (a) => h("span", {}, fmt.val(a.value), a.unit ? ` ${a.unit}` : "")],
      ["status", "Status", (a) => h("span", {}, dot(a.status), a.status)], ["sensitivity", "Use", (a) => h("span", { class: "row" }, chips(a))],
      ["source_type", "Source", (a) => a.source_type || "n/a"], ["updated_at", "Updated", (a) => fmt.ago(a.updated_at)],
    ], { onRow: (a) => openAttr(a.attribute_id), empty: "No characteristics match. Add one on the Overview tab, or confirm some in Review." })));
}

export async function openAttr(id) {
  const a = await api().get(`/api/profile/attributes/${id}`);
  const val = input({ value: fmt.val(a.value) });
  const key = input({ value: a.attribute_key });
  const cat = select(cats.map((c) => [c.category_id, c.name]), a.category_id);
  const sens = select(SENS, a.sensitivity);
  const local = h("input", { type: "checkbox", checked: a.local_only ? "" : null });
  const from = input({ type: "date", value: (a.valid_from || "").slice(0, 10) });
  const to = input({ type: "date", value: (a.valid_to || "").slice(0, 10) });
  const reason = input({ placeholder: "why (kept in the version history)" });
  const providers = (ctx.S.providers || []).filter((p) => p.chat);
  const grantee = select([["*", "Every provider"], ...providers.map((p) => [p.provider_id, p.label])], "*");
  const effect = select([["allow", "Allow"], ["deny", "Deny"]], "allow");
  const save = async () => {
    await guard(() => api().patch(`/api/profile/attributes/${id}`, { value: a.value_type === "list" ? val.value.split(",").map((s) => s.trim()) : val.value, attribute_key: key.value,
      category_id: cat.value, sensitivity: sens.value, local_only: local.checked, valid_from: from.value || null, valid_to: to.value || null, reason: reason.value || "edited" }), "Saved");
    openAttr(id); ctx.refresh();
  };
  const status = async (s) => { await guard(() => api().post(`/api/profile/attributes/${id}/status`, { status: s, reason: reason.value }), `Marked ${s}`); openAttr(id); ctx.refresh(); };
  const del = confirm2(h("button", { class: "btn" }, "Delete"), "Delete forever?", async () => {
    await guard(() => api().del(`/api/profile/attributes/${id}`), "Deleted, with its history and index entries"); closeSheet(); ctx.refresh(); if (root) render(root, ctx);
  });
  sheet(h("h2", {}, `${a.attribute_key}: ${fmt.val(a.value)}`),
    h("p", { class: "note" }, `${a.category} · ${a.status} · ${a.origin.replace("_", " ")}${a.confidence !== null ? ` · extractor confidence ${a.confidence}` : ""}`),
    a.conflict ? h("p", { class: "note warn" }, `Conflicts with the confirmed "${a.conflict.attribute_key}: ${fmt.val(a.conflict.value)}". Confirming this archives that one; nothing changes until you decide.`) : null,
    h("div", { class: "row", style: { margin: "8px 0" } },
      a.status !== "confirmed" ? h("button", { class: "btn ok", onclick: () => status("confirmed") }, "Confirm") : null,
      a.status === "proposed" ? h("button", { class: "btn danger", onclick: () => status("rejected") }, "Reject") : null,
      a.status === "confirmed" ? h("button", { class: "btn", onclick: () => status("archived") }, "Archive") : null, del),
    h("div", { class: "form" }, field("Key", key), field("Value", val), field("Category", cat), field("Sensitivity", sens), field("Valid from", from), field("Valid to", to),
      h("label", { class: "tog" }, local, "Local-only (never sent to a remote model)"), field("Reason", reason), h("button", { class: "btn primary", onclick: save }, "Save changes")),
    h("h3", { style: { marginTop: "16px" } }, "Source and evidence"),
    h("dl", { class: "kv" }, h("dt", {}, "Type"), h("dd", {}, a.source_type || "n/a"), h("dt", {}, "Where"), h("dd", {}, a.locator || "n/a"), h("dt", {}, "Captured"), h("dd", {}, a.captured_at ? fmt.ago(a.captured_at) : "n/a"),
      h("dt", {}, "Evidence"), h("dd", {}, a.excerpt ? `“${a.excerpt}”` : "n/a")),
    h("h3", { style: { marginTop: "16px" } }, "Who may receive it"),
    h("p", { class: "note" }, a.local_only ? "Local-only: only models running on this computer can receive it." : a.sensitivity === "sensitive" ? "Sensitive: withheld from every provider unless an allow rule below names it." : "Normal: sent to any provider when relevant, unless a deny rule below says otherwise."),
    a.permissions.length ? table(a.permissions, [["grantee", "Provider"], ["effect", "Rule"], ["purpose", "Purpose"], ["attribute_id", "Applies to", (p) => (p.attribute_id ? "this item" : `category ${catName(p.category_id)}`)],
      ["", "", (p) => h("button", { class: "btn sm", onclick: async () => { await guard(() => api().del(`/api/profile/permissions/${p.permission_id}`), "Rule removed"); openAttr(id); } }, "Remove")]], { sortable: false }) : h("p", { class: "empty" }, "No rules."),
    h("div", { class: "row" }, effect, grantee, h("button", { class: "btn", onclick: async () => { await guard(() => api().post("/api/profile/permissions", { grantee: grantee.value, effect: effect.value, attribute_id: id }), "Rule added"); openAttr(id); } }, "Add rule")),
    h("h3", { style: { marginTop: "16px" } }, "Linked to"),
    a.links.length ? h("ul", {}, a.links.map((l) => h("li", {}, `${l.relationship_type} → ${l.goal_id || l.project_id || l.memory_id || l.document_id || l.target_entity_id}`,
      h("button", { class: "btn sm", style: { marginLeft: "8px" }, onclick: async () => { await guard(() => api().del(`/api/profile/context-links/${l.context_link_id}`)); openAttr(id); } }, "Unlink")))) : h("p", { class: "empty" }, "Not linked yet."),
    await linker({ attribute_id: id }, () => openAttr(id)),
    h("h3", { style: { marginTop: "16px" } }, "Used in answers"),
    a.used.length ? table(a.used, [["created_at", "When", (u) => fmt.ago(u.created_at)], ["provider_id", "Provider"], ["transmitted", "Sent", (u) => (u.transmitted ? "yes" : "no")], ["reason", "Why"]], { sortable: false })
      : h("p", { class: "empty" }, "Not used yet."),
    h("h3", { style: { marginTop: "16px" } }, "Version history"),
    table(a.versions, [["changed_at", "When", (v) => fmt.ago(v.changed_at)], ["actor", "By"], ["change_reason", "Why"], ["prior_value", "Before", (v) => v.prior_value ? fmt.val(JSON.parse(v.prior_value)) : ""],
      ["new_value", "After", (v) => v.new_value ? fmt.val(JSON.parse(v.new_value)) : ""], ["new_status", "Status"]], { sortable: false }));
}

async function linker(subject, done) {
  const [goals, projects, ents] = await Promise.all([api().get("/api/profile/goals"), api().get("/api/profile/projects"), api().get("/api/profile/entities")]);
  const target = select([["", "Choose a goal, project or entity"], ...goals.map((g) => [`goal_id:${g.goal_id}`, `Goal: ${g.title}`]), ...projects.map((p) => [`project_id:${p.project_id}`, `Project: ${p.title}`]),
    ...ents.filter((e) => e.entity_id !== subject.entity_id).map((e) => [`target_entity_id:${e.entity_id}`, `${e.kind}: ${e.name}`])], "");
  const rel = input({ placeholder: "relationship, for example: relevant to", value: "relevant to" });
  return h("div", { class: "row" }, target, rel, h("button", { class: "btn", onclick: async () => {
    if (!target.value) return toast("Pick something to link to", true);
    const [k, v] = target.value.split(":");
    await guard(() => api().post("/api/profile/context-links", { relationship: rel.value, ...subject, [k]: v }), "Linked");
    done();
  } }, "Link"));
}

// ------------------------------------------------------------------------------------------------- review
async function review(body) {
  const q = await api().get("/api/profile/review");
  const act = async (fn, msg) => { await guard(fn, msg); review(body); ctx.refresh(); };
  const items = [
    ...q.attributes.map((a) => h("div", { class: "card" },
      h("div", { class: "row" }, h("b", { class: "grow" }, `${a.attribute_key}: ${fmt.val(a.value)}`), h("span", { class: "chip" }, a.category), chips(a)),
      a.excerpt ? h("p", {}, `“${a.excerpt}”`, h("span", { class: "note" }, ` · ${a.source_type}${a.message_id ? " #" + a.message_id : ""}`)) : null,
      a.conflict ? h("p", { class: "note warn" }, `Conflicts with your confirmed “${a.conflict.attribute_key}: ${fmt.val(a.conflict.value)}”. Confirming replaces it (kept in history).`) : null,
      h("div", { class: "row" }, h("button", { class: "btn ok", onclick: () => act(() => api().post(`/api/profile/attributes/${a.attribute_id}/status`, { status: "confirmed", reason: "confirmed in review" }), "Confirmed") }, "Confirm"),
        h("button", { class: "btn danger", onclick: () => act(() => api().post(`/api/profile/attributes/${a.attribute_id}/status`, { status: "rejected", reason: "rejected in review" }), "Rejected") }, "Reject"),
        h("button", { class: "btn", onclick: () => openAttr(a.attribute_id) }, "Edit first")))),
    ...q.entities.map((e) => h("div", { class: "card" }, h("div", { class: "row" }, h("b", { class: "grow" }, `${e.kind}: ${e.name}`), h("span", { class: "chip" }, "entity")),
      e.excerpt ? h("p", {}, `“${e.excerpt}”`) : null,
      h("div", { class: "row" }, h("button", { class: "btn ok", onclick: () => act(() => api().patch(`/api/profile/entities/${e.entity_id}`, { status: "confirmed" }), "Confirmed") }, "Confirm"),
        h("button", { class: "btn danger", onclick: () => act(() => api().patch(`/api/profile/entities/${e.entity_id}`, { status: "rejected" }), "Rejected") }, "Reject")))),
    ...q.goals.map((g) => h("div", { class: "card" }, h("div", { class: "row" }, h("b", { class: "grow" }, g.title), h("span", { class: "chip" }, "goal")), g.excerpt ? h("p", {}, `“${g.excerpt}”`) : null,
      h("div", { class: "row" }, h("button", { class: "btn ok", onclick: () => act(() => api().patch(`/api/profile/goals/${g.goal_id}`, { status: "active" }), "Goal added") }, "Confirm"),
        h("button", { class: "btn danger", onclick: () => act(() => api().patch(`/api/profile/goals/${g.goal_id}`, { status: "dropped" }), "Dismissed") }, "Reject")))),
  ];
  mount(body, h("p", { class: "note" }, "Candidates NEXUS noticed in your messages, documents or imports. Proposed items are never sent to a model as facts. Capture settings are on the last tab."),
    items.length ? h("div", { class: "cards" }, items) : h("p", { class: "empty" }, "Nothing to review."));
}

// ----------------------------------------------------------------------------------------------- entities
async function entities(body) {
  const rows = await api().get("/api/profile/entities");
  const kind = select(["person", "pet", "organization", "place", "skill", "tool", "interest", "topic", "other"], "person");
  const name = input({ placeholder: "name" }), rel = input({ placeholder: "relationship to you (sister, employer...)" }), desc = input({ placeholder: "context (optional)" });
  const local = h("input", { type: "checkbox" });
  mount(body, h("div", { class: "card" }, h("h3", {}, "Add someone or something"), h("div", { class: "form" }, field("Kind", kind), field("Name", name), field("Relationship", rel), field("Context", desc),
    h("label", { class: "tog" }, local, "Local-only"),
    h("button", { class: "btn primary", onclick: async () => { await guard(() => api().post("/api/profile/entities", { kind: kind.value, name: name.value, relationship: rel.value || null, description: desc.value, local_only: local.checked }), "Added"); entities(body); } }, "Add"))),
  h("div", { class: "scroll" }, table(rows, [["kind", "Kind"], ["name", "Name"], ["relationship", "Relationship"], ["description", "Context"], ["status", "Status", (e) => h("span", {}, dot(e.status), e.status)],
    ["local_only", "Use", (e) => (e.local_only ? h("span", { class: "chip local" }, "local-only") : "")],
    ["", "", (e) => h("div", { class: "row" }, h("button", { class: "btn sm", onclick: async () => { const box = h("div"); sheet(h("h2", {}, `Link ${e.name}`), box); box.append(await linker({ entity_id: e.entity_id }, () => { closeSheet(); entities(body); })); } }, "Link"),
      confirm2(h("button", { class: "btn sm" }, "Delete"), "Sure?", async () => { await guard(() => api().del(`/api/profile/entities/${e.entity_id}`), "Deleted"); entities(body); }))]], { empty: "No people or places yet." })));
}

// -------------------------------------------------------------------------------------------------- goals
async function goals(body) {
  const [gs, ps] = await Promise.all([api().get("/api/profile/goals"), api().get("/api/profile/projects")]);
  const gt = input({ placeholder: "goal" }), gh = select([["short", "Short term"], ["long", "Long term"]], "short"), gp = select([["", "No project"], ...ps.map((p) => [p.project_id, p.title])], ""), gd = input({ type: "date" });
  const pt = input({ placeholder: "project" }), pd = input({ placeholder: "objective" }), pl = h("input", { type: "checkbox" });
  const statusSel = (row, table_, opts) => { const s = select(opts, row.status); s.onchange = () => guard(() => api().patch(`/api/profile/${table_}/${row.goal_id || row.project_id}`, { status: s.value }), "Updated"); return s; };
  mount(body,
    h("div", { class: "cards" },
      h("div", { class: "card" }, h("h3", {}, "New goal"), h("div", { class: "form" }, field("Goal", gt), field("Horizon", gh), field("Project", gp), field("Deadline", gd),
        h("button", { class: "btn primary", onclick: async () => { await guard(() => api().post("/api/profile/goals", { title: gt.value, horizon: gh.value, project_id: gp.value || null, deadline: gd.value || null }), "Goal added"); goals(body); } }, "Add"))),
      h("div", { class: "card" }, h("h3", {}, "New project"), h("div", { class: "form" }, field("Project", pt), field("Objective", pd), h("label", { class: "tog" }, pl, "Local-only"),
        h("button", { class: "btn primary", onclick: async () => { await guard(() => api().post("/api/profile/projects", { title: pt.value, description: pd.value, local_only: pl.checked }), "Project added"); goals(body); } }, "Add")))),
    h("h3", {}, "Goals"),
    table(gs, [["title", "Goal"], ["horizon", "Horizon"], ["project", "Project"], ["deadline", "Deadline"], ["status", "Status", (g) => statusSel(g, "goals", ["proposed", "active", "paused", "done", "dropped"])],
      ["", "", (g) => confirm2(h("button", { class: "btn sm" }, "Delete"), "Sure?", async () => { await guard(() => api().del(`/api/profile/goals/${g.goal_id}`), "Deleted"); goals(body); })]], { empty: "No goals yet." }),
    h("h3", {}, "Projects"),
    table(ps, [["title", "Project"], ["description", "Objective"], ["status", "Status", (p) => statusSel(p, "projects", ["active", "paused", "done", "dropped"])], ["local_only", "Use", (p) => (p.local_only ? h("span", { class: "chip local" }, "local-only") : "")],
      ["", "", (p) => confirm2(h("button", { class: "btn sm" }, "Delete"), "Sure?", async () => { await guard(() => api().del(`/api/profile/projects/${p.project_id}`), "Deleted"); goals(body); })]], { empty: "No projects yet." }));
}

// -------------------------------------------------------------------------------------------------- graph
async function graph(body) {
  const data = await api().get("/api/profile/graph");
  const canvas = h("canvas", { class: "graph2d" });
  const info = h("div", { class: "note" }, "Drag to pan, scroll to zoom, click a node to open its record. Amber rings are proposed and not yet facts.");
  mount(body, h("div", { class: "row" }, info, h("span", { class: "grow" }), h("button", { class: "btn", onclick: () => { ctx.show("command"); ctx.view && ctx.view.setMode("graph"); } }, "Open in the 3D view")), canvas);
  const COL = { self: "#f4f8ff", category: "#a27bff", attribute: "#48e0ff", person: "#ff6fb5", pet: "#ff6fb5", goal: "#f2c14e", project: "#4f8dff", memory: "#45e39a", document: "#ff8f3d" };
  const nodes = data.nodes.map((n) => ({ ...n, x: (Math.random() - 0.5) * 400, y: (Math.random() - 0.5) * 300, vx: 0, vy: 0 }));
  const by = new Map(nodes.map((n) => [n.id, n]));
  const edges = data.edges.filter((e) => by.has(e.a) && by.has(e.b)).map((e) => ({ ...e, A: by.get(e.a), B: by.get(e.b) }));
  const self = by.get("ent_self"); if (self) { self.x = 0; self.y = 0; }
  for (let it = 0; it < 300; it++) {
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i], b = nodes[j]; let dx = a.x - b.x, dy = a.y - b.y; const d2 = Math.max(dx * dx + dy * dy, 25); const f = 1800 / d2;
      a.vx += dx * f / 50; a.vy += dy * f / 50; b.vx -= dx * f / 50; b.vy -= dy * f / 50;
    }
    for (const e of edges) { const dx = e.B.x - e.A.x, dy = e.B.y - e.A.y; const d = Math.hypot(dx, dy) || 1; const f = (d - (e.A.type === "self" ? 120 : 80)) * 0.02; e.A.vx += dx / d * f; e.A.vy += dy / d * f; e.B.vx -= dx / d * f; e.B.vy -= dy / d * f; }
    for (const n of nodes) { if (n === self) continue; n.vx *= 0.82; n.vy *= 0.82; n.x += Math.max(-8, Math.min(8, n.vx)); n.y += Math.max(-8, Math.min(8, n.vy)); }
  }
  let ox = 0, oy = 0, z = 1, drag = null;
  const draw2 = () => {
    const dpr = devicePixelRatio || 1, w = canvas.clientWidth, hh = canvas.clientHeight;
    canvas.width = w * dpr; canvas.height = hh * dpr;
    const g = canvas.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, hh);
    const X = (n) => w / 2 + (n.x + ox) * z, Y = (n) => hh / 2 + (n.y + oy) * z;
    g.lineWidth = 1;
    for (const e of edges) { g.strokeStyle = "rgba(95,185,230,.22)"; g.beginPath(); g.moveTo(X(e.A), Y(e.A)); g.lineTo(X(e.B), Y(e.B)); g.stroke(); }
    g.font = "500 12px 'Barlow SC', sans-serif"; g.textAlign = "center";
    for (const n of nodes) {
      const r = n.type === "self" ? 9 : n.type === "category" ? 6 : 4.5;
      g.beginPath(); g.arc(X(n), Y(n), r, 0, 7);
      if (n.status === "proposed") { g.strokeStyle = "#ffb02e"; g.lineWidth = 1.6; g.stroke(); } else { g.fillStyle = COL[n.type] || "#8697aa"; g.fill(); }
      if (n.type === "self" || n.type === "category" || z > 1.2 || nodes.length < 50) { g.fillStyle = "#b9c7d6"; g.fillText(n.label.length > 30 ? n.label.slice(0, 29) + "…" : n.label, X(n), Y(n) + r + 12); }
    }
    canvas._hit = (cx, cy) => nodes.find((n) => Math.hypot(X(n) - cx, Y(n) - cy) < 9);
  };
  canvas.onwheel = (e) => { e.preventDefault(); z = Math.max(0.3, Math.min(4, z * (e.deltaY < 0 ? 1.12 : 0.89))); draw2(); };
  canvas.onpointerdown = (e) => { drag = { x: e.clientX, y: e.clientY, ox, oy, moved: false }; };
  canvas.onpointermove = (e) => { if (!drag) return; const dx = e.clientX - drag.x, dy = e.clientY - drag.y; if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true; ox = drag.ox + dx / z; oy = drag.oy + dy / z; draw2(); };
  canvas.onpointerup = (e) => {
    const wasDrag = drag && drag.moved; drag = null; if (wasDrag) return;
    const r = canvas.getBoundingClientRect(); const n = canvas._hit(e.clientX - r.left, e.clientY - r.top);
    if (n && n.record && n.record.table === "profile_attributes") openAttr(n.record.id);
    else if (n) toast(`${n.type}: ${n.label}`);
  };
  requestAnimationFrame(draw2);
}

// ----------------------------------------------------------------------------------------------- timeline
async function timeline(body) {
  const rows = await api().get("/api/profile/timeline");
  mount(body, h("p", { class: "note" }, "Every change to a characteristic, newest first. Deleted items disappear from here with their history."),
    h("div", { class: "scroll" }, table(rows, [["changed_at", "When", (v) => fmt.ago(v.changed_at)], ["attribute_key", "Key"], ["actor", "By"], ["change_reason", "Why"],
      ["prior_value", "Before", (v) => (v.prior_value ? fmt.val(JSON.parse(v.prior_value)) : "")], ["new_value", "After", (v) => (v.new_value ? fmt.val(JSON.parse(v.new_value)) : "")], ["new_status", "Status"]],
    { onRow: (v) => openAttr(v.attribute_id), empty: "No changes yet." })));
}

// ------------------------------------------------------------------------------------------------ capture
async function capture(body) {
  const s = await api().get("/api/settings");
  const perms = await api().get("/api/profile/permissions");
  const mode = select([["review", "Propose everything for review (recommended)"], ["auto_stated", "Confirm plain statements automatically; review the rest"], ["off", "Off: capture nothing"]], s["capture.mode"]);
  const sensitive = h("input", { type: "checkbox", checked: s["capture.sensitive"] ? "" : null });
  const memory = h("input", { type: "checkbox", checked: s["memory.enabled"] ? "" : null });
  const topics = h("textarea", { class: "in", rows: 3, placeholder: "one topic per line" }, (s["capture.excluded_topics"] || []).join("\n"));
  const providers = (ctx.S.providers || []).filter((p) => p.chat);
  const grantee = select([["*", "Every provider"], ...providers.map((p) => [p.provider_id, p.label])], "*");
  const effect = select([["allow", "Allow"], ["deny", "Deny"]], "allow");
  const cat = select(cats.map((c) => [c.category_id, c.name]), "health");
  // Learn about me: ask a connection what it knows; its reply becomes proposed facts
  const usable = ctx.S.usable || [];
  const label = (u) => { const p = providers.find((x) => x.provider_id === u.provider_id); return `${p ? p.label : u.provider_id} · ${u.model_id}`; };
  const conn = select(usable.map((u) => [`${u.provider_id}/${u.model_id}`, label(u)]), (usable.find((u) => u.kind === "relay") || usable[0] || {}).provider_id ? `${(usable.find((u) => u.kind === "relay") || usable[0]).provider_id}/${(usable.find((u) => u.kind === "relay") || usable[0]).model_id}` : "");
  const ask = h("textarea", { class: "in", rows: 3, placeholder: "Optional: your own question. Empty sends the standard one, which asks for one fact per line." });
  const learn = h("div", { class: "card" }, h("h3", {}, "Learn about me from a connection"),
    h("p", {}, "Ask a chatbot what it already knows about you, and NEXUS turns its answer into facts for you to confirm in Review. Your chat subscriptions (ChatGPT, Claude, Gemini with memory) know you best; an API model only knows what you send it. Only the question is sent, nothing from your profile."),
    usable.length ? h("div", { class: "form" }, h("label", { class: "f" }, "Connection", conn), h("label", { class: "f" }, "Question", ask)) : h("p", { class: "note" }, "Connect a model or enable a chat subscription in the Model lab first."),
    usable.length ? h("button", { class: "btn primary", onclick: async () => {
      const [pid, ...mid] = conn.value.split("/");
      const r = await guard(() => api().post("/api/chat", { text: ask.value, mode: "learn", provider_id: pid, model_id: mid.join("/") }), "Asked: follow it in the Command view");
      if (r) ctx.show("command");
    } }, "Ask what it knows about me") : null);
  mount(body, learn,
    h("div", { class: "card" }, h("h3", {}, "Capture"),
      h("div", { class: "form" }, field("From your messages", mode), h("label", { class: "tog" }, sensitive, "Capture sensitive topics (health, money, legal, beliefs); they stay local-only"),
        h("label", { class: "tog" }, memory, "Use profile and memory as context (memory-off mode when unchecked)"), field("Never capture or send these topics", topics),
        h("button", { class: "btn primary", onclick: async () => {
          await guard(() => api().patch("/api/settings", { "capture.mode": mode.value, "capture.sensitive": sensitive.checked, "memory.enabled": memory.checked,
            "capture.excluded_topics": topics.value.split("\n").map((t) => t.trim()).filter(Boolean) }), "Saved");
          ctx.refresh();
        } }, "Save"))),
    h("div", { class: "card" }, h("h3", {}, "Permission rules"),
      h("p", {}, "Rules decide which provider may receive which category. Sensitive categories need an allow rule; a deny rule always wins. Local-only items never leave this computer, whatever the rules say."),
      table(perms, [["grantee", "Provider"], ["effect", "Rule"], ["category_id", "Applies to", (p) => (p.category_id ? catName(p.category_id) : `item ${p.attribute_id}`)], ["created_at", "Added", (p) => fmt.ago(p.created_at)],
        ["", "", (p) => h("button", { class: "btn sm", onclick: async () => { await guard(() => api().del(`/api/profile/permissions/${p.permission_id}`), "Removed"); capture(body); } }, "Remove")]], { empty: "No rules: sensitive items are withheld everywhere.", sortable: false }),
      h("div", { class: "row", style: { marginTop: "8px" } }, effect, cat, h("span", {}, "for"), grantee,
        h("button", { class: "btn", onclick: async () => { await guard(() => api().post("/api/profile/permissions", { grantee: grantee.value, effect: effect.value, category_id: cat.value }), "Rule added"); capture(body); } }, "Add rule"))),
    h("div", { class: "card" }, h("h3", {}, "Import from MNEMO"), h("p", {}, "Bring a MNEMO bot's beliefs (mnemo.db or a brain .json export) into the review queue. Nothing is confirmed automatically."),
      (() => { const f = h("input", { type: "file", accept: ".db,.json" }); f.onchange = async () => { const fd = new FormData(); fd.append("file", f.files[0]); const r = await guard(() => api().upload("/api/migrate/mnemo", fd)); toast(`Imported for review: ${r.attributes} characteristics, ${r.entities} people or pets, ${r.goals} goals`); ctx.refresh(); }; return f; })()));
}

// Database studio: every table, its schema, keys and indexes; a browser with sort, filter and paging; a read-only SQL
// console with history; natural-language questions turned into SQL by a model that sees table names only.
import { download, fmt, guard, h, input, mount, select, table, tabs, toast } from "../ui.js";

let ctx, current = null, tab = "browse", root;
const api = () => ctx.api;

export async function render(r, c) {
  ctx = c; root = r;
  if (!render.bound) { window.addEventListener("nexus:table", (e) => { current = e.detail; tab = "browse"; render(root, ctx); }); render.bound = true; }
  const schema = await api().get("/api/db/schema");
  current = current && schema.find((t) => t.name === current) ? current : "v_profile_attributes";
  const side = h("div", { class: "list" });
  const main = h("div", { style: { minWidth: 0, display: "grid", gap: "12px", alignContent: "start" } });
  const groups = [["Your data tables", schema.filter((t) => t.dataset)], ["Profile", schema.filter((t) => /^(profile_|users|goals|projects|attribute_versions|v_profile)/.test(t.name))],
    ["Everything else", schema.filter((t) => !t.dataset && !/^(profile_|users|goals|projects|attribute_versions|v_profile)/.test(t.name))]];
  for (const [label, list] of groups) {
    if (!list.length) continue;
    side.append(h("div", { class: "note", style: { padding: "8px 10px 2px" } }, label));
    for (const t of list) {
      const b = h("button", { class: (t.name === current ? "on " : "") + (t.dataset ? "ds" : "") }, t.name, h("small", {}, `${fmt.n(t.rows)}${t.type === "view" ? " · view" : ""}`));
      b.onclick = () => { current = t.name; render(root, ctx); };
      side.append(b);
    }
  }
  mount(root, h("div", { class: "ws-head" }, h("div", {}, h("h2", {}, "Database studio"),
    h("p", {}, "The real SQLite database behind NEXUS, read-only from here: your profile, memories, documents, research, calls, costs and events, plus every spreadsheet and CSV you imported. Edits go through the typed editors so history and permissions stay intact."))),
  tabs([["browse", "Browse"], ["schema", "Schema"], ["sql", "SQL console"]], tab, (k) => { tab = k; draw(main, schema); }),
  h("div", { class: "ws-body" }, h("div", { class: "split" }, side, main)));
  draw(main, schema);
}

function draw(main, schema) { return tab === "browse" ? browse(main) : tab === "schema" ? schemaView(main, schema) : sql(main); }

async function browse(main, state = { page: 0, sort: null, desc: false, q: "" }) {
  const d = await api().get(`/api/db/table/${current}?${new URLSearchParams({ page: state.page, size: 50, ...(state.sort && { sort: state.sort, desc: state.desc }), ...(state.q && { q: state.q }) })}`);
  const q = input({ placeholder: "Filter rows", value: state.q });
  q.onkeydown = (e) => { if (e.key === "Enter") browse(main, { ...state, q: q.value, page: 0 }); };
  const pages = Math.max(1, Math.ceil(d.total / d.size));
  const head = h("tr", {}, d.columns.map((c) => { const th = h("th", { class: "sort" }, c, state.sort === c ? (state.desc ? " ↓" : " ↑") : ""); th.onclick = () => browse(main, { ...state, sort: c, desc: state.sort === c ? !state.desc : false }); return th; }));
  mount(main, h("div", { class: "row" }, h("b", {}, current), h("span", { class: "note" }, `${fmt.n(d.total)} rows`), q, h("span", { class: "grow" }),
    h("button", { class: "btn sm", disabled: state.page ? null : "", onclick: () => browse(main, { ...state, page: state.page - 1 }) }, "Previous"),
    h("span", { class: "note" }, `page ${state.page + 1} of ${pages}`),
    h("button", { class: "btn sm", disabled: state.page + 1 < pages ? null : "", onclick: () => browse(main, { ...state, page: state.page + 1 }) }, "Next")),
  h("div", { class: "scroll" }, h("table", { class: "t" }, h("thead", {}, head), h("tbody", {}, d.rows.map((r) => h("tr", {}, d.columns.map((c) => h("td", { title: String(r[c] ?? "") }, r[c] === null ? h("span", { class: "note" }, "null") : String(r[c]).slice(0, 160)))))))));
}

function schemaView(main, schema) {
  const t = schema.find((x) => x.name === current);
  mount(main, h("div", { class: "card" }, h("h3", {}, `${t.name} (${t.type})`), h("p", {}, `${fmt.n(t.rows)} rows`),
    table(t.columns, [["name", "Column", (c) => h("span", {}, c.name, c.pk ? h("span", { class: "chip", style: { marginLeft: "6px" } }, "primary key") : null)], ["type", "Type"], ["notnull", "Required", (c) => (c.notnull ? "yes" : "")]], { sortable: false }),
    t.foreign_keys.length ? [h("h3", { style: { marginTop: "12px" } }, "Foreign keys"), table(t.foreign_keys, [["from", "Column"], ["table", "References", (f) => `${f.table}(${f.to})`], ["on_delete", "On delete"]], { sortable: false })] : null,
    t.indexes.length ? h("p", { class: "note" }, `Indexes: ${t.indexes.join(", ")}`) : null,
    h("details", { class: "sub" }, h("summary", {}, "Definition"), h("pre", { class: "code", style: { whiteSpace: "pre-wrap" } }, t.sql || ""))));
}

async function sql(main) {
  const ed = h("textarea", { class: "in code", rows: 6, spellcheck: "false" }, sql.last || `SELECT category, attribute_key, typed_value, status, source_type\nFROM v_profile_attributes\nORDER BY category\nLIMIT 100`);
  const nl = input({ placeholder: "Ask in plain English, for example: which providers cost the most this month?", style: { flex: "1" } });
  const out = h("div"), hist = h("div");
  const run = async () => {
    sql.last = ed.value;
    try {
      const r = await api().post("/api/db/query", { sql: ed.value });
      const rows = r.rows.map((row) => Object.fromEntries(r.columns.map((c, i) => [c, row[i]])));
      mount(out, h("div", { class: "row" }, h("span", { class: "note" }, `${r.rows.length} rows${r.truncated ? " (first 1,000)" : ""} in ${fmt.ms(r.ms)}`), h("span", { class: "grow" }),
        h("button", { class: "btn sm", onclick: () => download("query.csv", new Blob([[r.columns.join(","), ...r.rows.map((row) => row.map((v) => (v === null ? "" : `"${String(v).replace(/"/g, '""')}"`)).join(","))].join("\n")], { type: "text/csv" })) }, "Export CSV"),
        h("button", { class: "btn sm", onclick: () => download("query.json", new Blob([JSON.stringify(rows, null, 1)], { type: "application/json" })) }, "Export JSON")),
      h("div", { class: "scroll" }, table(rows, r.columns.map((c) => [c, c, (x) => (x[c] === null ? h("span", { class: "note" }, "null") : String(x[c]).slice(0, 200))]), { empty: "No rows." })));
      loadHist();
    } catch (e) { mount(out, h("p", { class: "note warn" }, e.message)); loadHist(); }
  };
  const ask = async () => {
    if (!nl.value.trim()) return;
    const r = await guard(() => api().post("/api/db/nl", { question: nl.value }));
    ed.value = r.sql;
    toast(r.fixture ? "The test fixture cannot write SQL; connect a model for this." : `Written by ${r.provider_id}/${r.model_id} from table names only. Review, then run.`, r.fixture);
  };
  const loadHist = async () => {
    const rows = await api().get("/api/db/history");
    mount(hist, h("h3", {}, "History"), table(rows.slice(0, 30), [["created_at", "When", (x) => fmt.ago(x.created_at)], ["sql", "Query", (x) => x.sql.slice(0, 120)], ["ok", "Result", (x) => (x.ok ? `${x.row_count} rows` : x.error)]],
      { onRow: (x) => { ed.value = x.sql; }, sortable: false, empty: "No queries yet." }));
  };
  ed.onkeydown = (e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") run(); };
  mount(main, h("div", { class: "card" }, h("div", { class: "row" }, nl, h("button", { class: "btn", onclick: ask }, "Write SQL")),
    h("p", { class: "note" }, "Natural-language queries send only table and column names to a model, never your data."), ed,
    h("div", { class: "row", style: { marginTop: "8px" } }, h("button", { class: "btn primary", onclick: run }, "Run (Ctrl+Enter)"), h("span", { class: "note" }, "Read-only: writes, ATTACH and multiple statements are refused by the database itself."))), out, hist);
  loadHist();
}

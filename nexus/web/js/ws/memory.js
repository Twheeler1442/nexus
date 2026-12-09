// Memory and documents: long-term memories you control, the document library (originals kept, extracted parts with
// locators, honest parse notes, tables you can query) and hybrid search across everything NEXUS may use as context.
import { confirm2, dot, field, fmt, guard, h, input, mount, select, sheet, table, tabs, toast } from "../ui.js";

let ctx, tab = "memories";
const api = () => ctx.api;

export async function render(root, c) {
  ctx = c;
  const body = h("div", { class: "ws-body" });
  mount(root, h("div", { class: "ws-head" }, h("div", {}, h("h2", {}, "Memory and documents"),
    h("p", {}, "Memories are written only when you ask (\"remember that…\", Save to memory, a verified research finding). Documents are parsed into located parts, so answers can cite the page, sheet range or section."))),
  tabs([["memories", "Memories"], ["documents", "Documents"], ["search", "Search everything"]], tab, (k) => { tab = k; draw(body); }), body);
  draw(body);
}

function draw(body) { return tab === "memories" ? memories(body) : tab === "documents" ? documents(body) : search(body); }

async function memories(body) {
  const q = input({ placeholder: "Search memories" });
  const rows = await api().get("/api/memories");
  const content = h("textarea", { class: "in", rows: 2, placeholder: "Something NEXUS should keep in mind" });
  const kind = select(["semantic", "episodic", "procedural", "project", "shared"], "semantic");
  const imp = input({ type: "number", min: 0, max: 1, step: 0.1, value: 0.6 });
  const local = h("input", { type: "checkbox" });
  const list = h("div", { class: "scroll" });
  const fill = (rs) => mount(list, table(rs, [["kind", "Kind"], ["content", "Memory"], ["importance", "Importance", null, "n"], ["status", "Status", (m) => h("span", {}, dot(m.status), m.status)],
    ["local_only", "Use", (m) => (m.local_only ? h("span", { class: "chip local" }, "local-only") : "")], ["last_used_at", "Last used", (m) => (m.last_used_at ? fmt.ago(m.last_used_at) : "never")],
    ["", "", (m) => h("div", { class: "row" },
      h("button", { class: "btn sm", onclick: async () => { await guard(() => api().patch(`/api/memories/${m.memory_id}`, { status: m.status === "active" ? "archived" : "active" })); memories(body); } }, m.status === "active" ? "Archive" : "Restore"),
      h("button", { class: "btn sm", onclick: async () => { await guard(() => api().patch(`/api/memories/${m.memory_id}`, { local_only: !m.local_only }), m.local_only ? "Shareable again" : "Now local-only"); memories(body); } }, m.local_only ? "Allow remote" : "Local-only"),
      confirm2(h("button", { class: "btn sm" }, "Delete"), "Sure?", async () => { await guard(() => api().del(`/api/memories/${m.memory_id}`), "Deleted with its index entries"); memories(body); }))]],
  { empty: "No memories yet. Say \"remember that…\" in a chat or add one above." }));
  q.oninput = async () => fill(await api().get(`/api/memories?q=${encodeURIComponent(q.value)}`));
  mount(body, h("div", { class: "card" }, h("h3", {}, "Add a memory"), h("div", { class: "form" }, field("Memory", content), field("Kind", kind), field("Importance", imp), h("label", { class: "tog" }, local, "Local-only"),
    h("button", { class: "btn primary", onclick: async () => { await guard(() => api().post("/api/memories", { content: content.value, kind: kind.value, importance: parseFloat(imp.value), local_only: local.checked }), "Remembered"); memories(body); } }, "Save"))),
  q, list);
  fill(rows);
}

async function documents(body) {
  const rows = await api().get("/api/documents");
  const file = h("input", { type: "file", multiple: true, hidden: true });
  const local = h("input", { type: "checkbox" });
  const drop = h("div", { class: "drop" }, "Drop files here or ", h("button", { class: "btn sm", onclick: () => file.click() }, "choose files"),
    h("p", { class: "note" }, "PDF (text layer), Word, Excel (every sheet), CSV or TSV, JSON, HTML, Markdown, text, SQL and code. Spreadsheets and CSVs also become SQL tables. Scanned pages are reported unread: OCR is not configured."),
    h("label", { class: "tog", style: { justifyContent: "center" } }, local, "Mark as local-only (never sent to a remote model)"));
  const up = async (files) => {
    for (const f of files) {
      const fd = new FormData();
      fd.append("file", f); fd.append("local_only", local.checked ? "true" : "false");
      try {
        const d = await api().upload("/api/documents", fd);
        toast(d.duplicate ? `${f.name} is already in the library` : `${f.name}: ${d.chunks} parts${d.dataset_table ? `, table ${d.dataset_table}` : ""}${d.status !== "parsed" ? ` (${d.status})` : ""}`, d.status === "failed");
      } catch (e) { toast(`${f.name}: ${e.message}`, true); }
    }
    documents(body);
  };
  file.onchange = () => up(file.files);
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); up(e.dataTransfer.files); };
  mount(body, drop, file, h("div", { class: "scroll" }, table(rows, [["name", "File"], ["status", "Parse", (d) => h("span", { title: d.parse_notes }, dot(d.status === "parsed" ? "ok" : d.status === "partial" ? "partial" : "failed"), d.status)],
    ["chunks", "Parts", null, "n"], ["size_bytes", "Size", (d) => fmt.bytes(d.size_bytes), "n"], ["dataset_table", "Tables", (d) => d.dataset_table || ""],
    ["local_only", "Use", (d) => (d.local_only ? h("span", { class: "chip local" }, "local-only") : "")], ["created_at", "Added", (d) => fmt.ago(d.created_at)]],
  { onRow: (d) => openDoc(d.document_id, body), empty: "No documents yet." })));
}

async function openDoc(id, body) {
  const d = await api().get(`/api/documents/${id}`);
  const q = input({ placeholder: "Find in this document" });
  const parts = h("div");
  const fill = (list) => mount(parts, list.length ? list.slice(0, 200).map((c) => h("div", { class: "card", style: { marginBottom: "6px" } }, h("b", {}, c.locator), h("span", { class: "note" }, ` · ${c.method}`),
    h("pre", { class: "ans" }, c.text.slice(0, 1500)))) : h("p", { class: "empty" }, "No matching parts."));
  q.onkeydown = async (e) => { if (e.key === "Enter") fill((await api().get(`/api/documents/${id}?q=${encodeURIComponent(q.value)}`)).chunk_list); };
  const close = sheet(h("h2", {}, d.name), h("p", { class: "note" }, `${d.status} · ${d.chunks} parts · ${fmt.bytes(d.size_bytes)} · sha256 ${d.sha256.slice(0, 12)}…`),
    d.parse_notes ? h("div", { class: "card" }, h("h3", {}, "Parse notes"), d.parse_notes.split("\n").map((l) => h("p", {}, l))) : null,
    h("div", { class: "row", style: { margin: "8px 0" } },
      h("button", { class: "btn", onclick: async () => { await guard(() => api().patch(`/api/documents/${id}`, { local_only: !d.local_only }), d.local_only ? "Shareable" : "Local-only"); close(); documents(body); } }, d.local_only ? "Allow remote use" : "Make local-only"),
      d.dataset_table ? h("button", { class: "btn", onclick: () => { close(); ctx.show("database"); setTimeout(() => window.dispatchEvent(new CustomEvent("nexus:table", { detail: d.dataset_table.split(",")[0] })), 80); } }, "Query its table") : null,
      h("button", { class: "btn", onclick: () => { close(); ctx.show("command"); ctx.command.attachments.push(d); document.querySelector("#attachments").append(h("span", { class: "chip" }, `${d.name} (attached)`)); } }, "Ask about it"),
      confirm2(h("button", { class: "btn" }, "Delete"), "Delete original, parts and tables?", async () => { await guard(() => api().del(`/api/documents/${id}`), "Deleted"); close(); documents(body); })),
    q, parts);
  fill(d.chunk_list);
}

async function search(body) {
  const q = input({ placeholder: "Search profile, memories, documents and research findings", style: { width: "100%" } });
  const out = h("div");
  const go = async () => {
    const hits = await api().get(`/api/search?q=${encodeURIComponent(q.value)}`);
    mount(out, hits.length ? table(hits, [["item_type", "Type"], ["text", "Content", (x) => (x.label ? h("span", {}, h("b", {}, x.label), " ", (x.text || "").slice(0, 220)) : (x.text || "(not usable as context)").slice(0, 260))],
      ["via", "Found by", (x) => x.via.join(" + ")], ["score", "Score", (x) => x.score.toFixed(3), "n"]], { sortable: false }) : h("p", { class: "empty" }, "No matches."));
  };
  q.onkeydown = (e) => { if (e.key === "Enter") go(); };
  mount(body, h("p", { class: "note" }, "Hybrid retrieval, the same NEXUS uses to build context: keyword match (SQLite FTS5, BM25) fused with a local embedding that runs on this computer. Unconfirmed and archived items are found but never used as context."), q, out);
  q.focus();
}

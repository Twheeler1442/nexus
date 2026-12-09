// Privacy and data: what is stored here, what left this computer and where it went, what was withheld and why,
// where keys live, network exposure, export, encrypted backups with restore tests, and full deletion.
import { confirm2, download, field, fmt, guard, h, input, mount, table, toast } from "../ui.js";
import { transferCard } from "../editions.js";

let ctx;
const api = () => ctx.api;

export async function render(root, c) {
  ctx = c;
  const p = await api().get("/api/privacy");
  const backups = await api().get("/api/backups");
  const memory = h("input", { type: "checkbox", checked: p.settings["memory.enabled"] ? "" : null });
  memory.onchange = () => guard(() => api().patch("/api/settings", { "memory.enabled": memory.checked }), memory.checked ? "Memory on" : "Memory off: no profile or memories go to any model");
  const encrypt = h("input", { type: "checkbox", checked: "" });
  const confirmBox = input({ placeholder: 'type DELETE MY DATA' });
  const reasons = { excluded_local_only: "local-only", excluded_sensitive: "sensitive without permission", excluded_topic: "excluded topic", excluded_by_user: "you excluded it",
    excluded_by_permission: "denied by a rule", excluded_agent_scope: "outside an agent's scope", context_limit: "over the context limit" };
  mount(root, h("div", { class: "ws-head" }, h("div", {}, h("h2", {}, "Privacy and data"),
    h("p", {}, "Everything below is computed from the database, not described from memory. Authorization is enforced in code before each model call; the model is never asked to keep a secret."))),
  h("div", { class: "ws-body" },
    h("div", { class: "cards" },
      h("div", { class: "card" }, h("h3", {}, "Stored on this computer"), h("dl", { class: "kv" }, Object.entries(p.stored_locally).flatMap(([k, v]) => [h("dt", {}, k.replace(/_/g, " ")), h("dd", { class: "num" }, fmt.n(v))])),
        h("p", { class: "note" }, `Database file: ${p.database_file}`)),
      h("div", { class: "card" }, h("h3", {}, "Kept local"), h("dl", { class: "kv" }, Object.entries(p.local_only).flatMap(([k, v]) => [h("dt", {}, `local-only ${k}`), h("dd", { class: "num" }, v)]),
        h("dt", {}, "sensitive characteristics"), h("dd", { class: "num" }, p.sensitive_attributes)),
        h("label", { class: "tog", style: { marginTop: "8px" } }, memory, "Use profile and memory as context")),
      h("div", { class: "card" }, h("h3", {}, "Keys and network"), h("dl", { class: "kv" }, h("dt", {}, "Keys stored in"), h("dd", {}, p.secret_store.label),
        h("dt", {}, "Server bound to"), h("dd", {}, p.network.bound_to, p.network.exposed ? h("span", { class: "chip warn", style: { marginLeft: "6px" } }, "reachable from other machines") : h("span", { class: "chip local", style: { marginLeft: "6px" } }, "this computer only")),
        h("dt", {}, "API token"), h("dd", {}, "required on every request")),
        h("p", { class: "note" }, "Keys are write-only: the interface can set or remove one, never read it back. They are never exported or logged."))),
    h("h3", {}, "Where data went"),
    table(p.destinations, [["provider_id", "Destination"], ["calls", "Calls", null, "n"], ["bytes", "Bytes sent", (d) => fmt.bytes(d.bytes), "n"], ["last", "Last", (d) => fmt.ago(d.last)]], { empty: "Nothing has been sent anywhere yet." }),
    h("h3", {}, "Recent transfers"),
    h("div", { class: "scroll" }, table(p.recent_transfers, [["started_at", "When", (t) => fmt.ago(t.started_at)], ["provider_id", "To", (t) => h("span", {}, t.provider_id, t.is_fixture ? h("span", { class: "chip fixture", style: { marginLeft: "6px" } }, "local fixture") : null)],
      ["model_id", "Model"], ["purpose", "Purpose"], ["request_bytes", "Size", (t) => fmt.bytes(t.request_bytes), "n"], ["items_sent", "Your items sent", (t) => t.items_sent || 0, "n"], ["items_withheld", "Withheld", (t) => t.items_withheld || 0, "n"], ["status", "Status"]],
    { empty: "No model calls yet." })),
    h("h3", {}, "Withheld from models, by reason"),
    table(p.withheld, [["reason", "Reason", (w) => reasons[w.reason] || w.reason], ["n", "Times", null, "n"]], { empty: "Nothing withheld yet." }),
    h("div", { class: "cards" },
      h("div", { class: "card" }, h("h3", {}, "Export"), h("p", {}, "A zip with every table as JSON, your characteristics as CSV and Markdown, and your imported datasets as CSV. No keys."),
        h("button", { class: "btn primary", onclick: async () => { const r = await guard(() => api().raw("/api/export")); download("nexus-export.zip", await r.blob()); } }, "Download export")),
      h("div", { class: "card" }, h("h3", {}, "Backups"), h("label", { class: "tog" }, encrypt, "Encrypt (key kept in your secret store)"),
        h("button", { class: "btn primary", onclick: async () => { await guard(() => api().post("/api/backups", { encrypt: encrypt.checked }), "Backup written"); render(root, ctx); } }, "Back up now"),
        table(backups.slice(0, 8), [["name", "File"], ["bytes", "Size", (b) => fmt.bytes(b.bytes), "n"], ["created_at", "When", (b) => fmt.ago(b.created_at)],
          ["", "", (b) => h("div", { class: "row" },
            h("button", { class: "btn sm", onclick: async () => { const r = await guard(() => api().raw(`/api/backups/${b.name}/file`)); if (r) download(b.name, await r.blob()); } }, "Download"),
            h("button", { class: "btn sm", onclick: async () => { const r = await guard(() => api().post(`/api/backups/${b.name}/verify`)); toast(r.ok ? `Restore test passed: integrity ${r.integrity}, ${r.counts.profile_attributes} characteristics, ${r.counts.messages} messages` : "Restore test failed", !r.ok); } }, "Test restore"),
            confirm2(h("button", { class: "btn sm", title: "Replaces the current database; a safety backup of the current state is written first" }, "Restore"), "Replace current data?", async () => { await guard(() => api().post(`/api/backups/${b.name}/restore`), "Restored"); location.reload(); }))]],
        { empty: "No backups yet.", sortable: false })),
      transferCard(api(), () => render(root, ctx)),
      h("div", { class: "card" }, h("h3", {}, "Delete everything personal"), h("p", {}, "Removes your profile, memories, conversations, documents (and their files and tables), research, calls and events. Keys, providers, agents and settings stay."),
        field("Confirmation", confirmBox), h("button", { class: "btn danger", onclick: async () => { await guard(() => api().post("/api/privacy/delete-all", { confirm: confirmBox.value }), "All personal data deleted"); ctx.refresh(); render(root, ctx); } }, "Delete")))));
}

// The command center around the 3D view: conversation, composer, and the right-hand panels (task, inspector, events,
// jobs, approvals, budget). Every number shown comes from an event or an API record.
import { api } from "./api.js";
import { CATEGORY_LABEL, COLORS, REGION_LABEL, category, moduleLabel } from "./palette.js";
import { $, $$, clear, dot, fmt, guard, h, mount, sheet, toast } from "./ui.js";

const MODE_LABEL = { instant: "Instant", auto: "Intelligent routing", manual: "Manual", collaborate: "Collaborative", council: "Council", debate: "Debate", research: "Deep research", agent: "Agent", learn: "Learn about me" };
const MODE_HINT = {
  learn: "Ask the connection you pick what it knows about you. Only the question is sent; its answer becomes facts for you to confirm in Profile, Review. Your chat subscriptions with memory know you best. Leave the box empty for the standard question.",
  instant: "One fast, low-cost model answers directly.", auto: "NEXUS picks the best connected model for this request.", manual: "You pick the model.",
  collaborate: "A planner splits the work across models; a synthesizer combines it (up to 6 calls).",
  council: "Two or three models answer independently, critique each other once, then one synthesis keeps the disagreements (up to 7 calls).",
  debate: "Two or three models answer, critique each other, then revise or defend their answers; the synthesis says who changed their mind (7 calls with two models).",
  research: "Perplexity searches; NEXUS stores sources and excerpts; an analysis model answers with citations.", agent: "An agent proposes a plan; nothing runs until you approve it.",
};

function evText(e, providers) {
  const m = e.meta || {};
  const who = `${moduleLabel(e.source, providers)}${e.destination ? " → " + moduleLabel(e.destination, providers) : ""}`;
  const bits = [];
  if (e.model_id) bits.push(e.model_id);
  if (m.purpose) bits.push(m.purpose);
  if (m.tokens_out !== undefined) bits.push(`${m.tokens_in}→${m.tokens_out} tok`);
  if (m.cost_usd !== undefined) bits.push(fmt.usd(m.cost_usd) + (m.cost_source && m.cost_source !== "provider" ? " est." : ""));
  if (m.items !== undefined) bits.push(`${m.items} items`);
  if (m.reasons) bits.push("withheld: " + Object.entries(m.reasons).map(([k, v]) => `${v} ${k.replace("excluded_", "").replace("_", " ")}`).join(", "));
  if (m.reason && e.type !== "route.selected") bits.push(m.reason);
  if (m.kind && e.type === "route.selected") bits.push(`${m.kind}: ${m.reason || ""}`);
  return { who, detail: bits.join(" · ") };
}

export class Command {
  constructor(ctx) {
    this.ctx = ctx;
    this.S = ctx.S;
    this.view = ctx.S.view;
    this.conv = null;
    this.tasks = new Map(); // task_id -> {el, body, subs, text, status, events[], calls{}, ...}
    this.current = null;
    this.events = [];
    this.exclusions = new Set();
    this.attachments = [];
    this.picked = null;
    this.evFilter = "all";
    this.bindComposer();
    this.renderModes();
    this.renderPane("task");
    $("#conv-new").onclick = () => this.newConversation();
    $("#conv-list-btn").onclick = () => this.toggleConversations();
    $("#transcript-toggle").onclick = () => this.toggleTranscript(false);
    $("#transcript-show").onclick = () => this.toggleTranscript(true);
    this.renderFilters();
    this.renderLegend();
    this.syncInset();
    new ResizeObserver(() => this.syncInset()).observe($("#transcript"));
  }

  // The head speaks: bring the face into view if the current view has none, then speak with lip sync.
  sayAloud(m) {
    const v = this.ctx.view;
    if (v && !["face", "head", "split"].includes(v.mode)) { const b = document.querySelector('[data-mode="head"]'); if (b) b.click(); }
    this.ctx.voice.speak(m.text, { taskId: m.task_id, traceId: m.trace_id });
  }

  // ------------------------------------------------------------------------------------------- composer
  renderModes() {
    const ra = $("#read-aloud");
    try { ra.checked = localStorage.getItem("nexus-read-aloud") === "1"; } catch { /* fine */ }
    ra.onchange = () => { try { localStorage.setItem("nexus-read-aloud", ra.checked ? "1" : "0"); } catch { /* fine */ } };
    const sel = $("#mode");
    sel.replaceChildren(...Object.entries(MODE_LABEL).map(([k, v]) => h("option", { value: k }, v)));
    try { sel.value = localStorage.getItem("nexus-chat-mode") || "auto"; } catch { sel.value = "auto"; }
    const models = $("#model");
    // the active connections, beside the mode: Automatic lets routing choose (your primary and secondary first)
    const label = (u) => { const p = (this.S.providers || []).find((x) => x.provider_id === u.provider_id); return `${p ? p.label : u.provider_id} · ${u.model_id}`; };
    const pins = (this.S.settings["routing.pins"] || {}).all || {};
    const tag = (id) => (pins.primary === id ? "  (primary)" : pins.secondary === id ? "  (secondary)" : "");
    const keep = models.value;
    models.replaceChildren(h("option", { value: "" }, "Automatic: best connected model"),
      ...this.S.usable.map((u) => { const id = `${u.provider_id}/${u.model_id}`; return h("option", { value: id }, `${label(u)}${u.provider_id === "fixture" ? " (test fixture)" : ""}${tag(id)}`); }));
    if ([...models.options].some((o) => o.value === keep)) models.value = keep;
    const agents = $("#agent");
    agents.replaceChildren(...this.S.agents.map((a) => h("option", { value: a.agent_id }, a.name)));
    const council = $("#council");
    const provs = [...new Set(this.S.usable.map((u) => u.provider_id))];
    council.replaceChildren(...provs.map((p) => h("option", { value: p }, p)));
    council.size = Math.min(3, Math.max(1, provs.length));
    const sync = () => {
      const m = sel.value;
      $("#model-wrap").hidden = !["auto", "instant", "manual", "learn"].includes(m);
      $("#msg").placeholder = m === "learn" ? "Optional: your own question. Empty sends the standard one (what do you know about me?)" : "Ask, plan, research or tell NEXUS something to remember";
      $("#agent-wrap").hidden = m !== "agent";
      $("#council-wrap").hidden = !["council", "debate"].includes(m);
      sel.title = MODE_HINT[m];
      try { localStorage.setItem("nexus-chat-mode", m); } catch { /* fine */ }
    };
    sel.onchange = sync;
    sync();
  }

  bindComposer() {
    const ta = $("#msg");
    const grow = () => { ta.style.height = "auto"; ta.style.height = `${Math.min(180, ta.scrollHeight)}px`; };
    ta.addEventListener("input", grow);
    ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); this.send(); } });
    $("#composer").addEventListener("submit", (e) => { e.preventDefault(); this.send(); });
    $("#stop-btn").onclick = () => this.stop();
    $("#attach-btn").onclick = () => $("#file").click();
    $("#file").onchange = (e) => { for (const f of e.target.files) this.attach(f); e.target.value = ""; };
    const stage = $("#ws-command");
    stage.addEventListener("dragover", (e) => { e.preventDefault(); });
    stage.addEventListener("drop", (e) => { e.preventDefault(); for (const f of e.dataTransfer.files) this.attach(f); });
  }

  async attach(file) {
    const chip = h("span", { class: "chip" }, `Reading ${file.name}…`);
    $("#attachments").append(chip);
    const fd = new FormData();
    fd.append("file", file);
    try {
      const d = await api.upload("/api/documents", fd);
      this.attachments.push(d);
      chip.replaceChildren(`${d.name} · ${d.chunks} parts${d.status !== "parsed" ? " · " + d.status : ""}`, h("button", { class: "ghost", title: "Remove", onclick: () => {
        this.attachments = this.attachments.filter((x) => x.document_id !== d.document_id); chip.remove();
      } }, "×"));
      if (d.parse_notes) chip.title = d.parse_notes;
      if (d.status !== "parsed") toast(d.parse_notes.split("\n")[0], d.status === "failed");
    } catch (e) { chip.remove(); toast(`${file.name}: ${e.message}`, true); }
  }

  async send(textOverride) {
    const ta = $("#msg");
    const text = (textOverride ?? ta.value).trim();
    const mode = $("#mode").value;
    if (!text && mode !== "learn") return;
    const body = { text, mode, conversation_id: this.conv, private: $("#private").checked, memory: $("#use-memory").checked,
      exclude_ids: [...this.exclusions], doc_ids: this.attachments.map((d) => d.document_id) };
    const picked = $("#model").value;
    if (picked && ["auto", "instant", "manual", "learn"].includes(mode)) { const [p, ...m] = picked.split("/"); body.mode = mode === "learn" ? "learn" : "manual"; body.provider_id = p; body.model_id = m.join("/"); }
    else if (mode === "manual") body.mode = "auto";  // Manual with Automatic picked: let routing choose
    if (mode === "agent") body.agent_id = $("#agent").value;
    if (mode === "council" || mode === "debate") body.council = $$("#council option").filter((o) => o.selected).map((o) => o.value);
    if (body.private) body.history = this.privateHistory || [];
    ta.value = ""; ta.style.height = "auto";
    this.addUser(text || "Learn about me: what do you know about me?", body);
    try {
      const r = await api.post("/api/chat", body);
      if (r.conversation_id) { this.conv = r.conversation_id; if (!this.convTitle) { this.convTitle = text.slice(0, 60); $("#conv-title").textContent = this.convTitle; } }
      this.attachments = []; $("#attachments").replaceChildren();
      this.startTask(r, mode, body);
      if (body.private) (this.privateHistory ||= []).push({ role: "user", content: text });
    } catch (e) {
      this.addError(e.message);
    }
  }

  stop() { if (this.current) api.post(`/api/tasks/${this.current}/cancel`).catch((e) => toast(e.message, true)); }

  addUser(text, body) {
    const tags = [];
    if (body.private) tags.push(h("span", { class: "chip" }, "private"));
    if (!body.memory) tags.push(h("span", { class: "chip" }, "memory off"));
    if (body.doc_ids.length) tags.push(h("span", { class: "chip" }, `${body.doc_ids.length} document${body.doc_ids.length > 1 ? "s" : ""}`));
    if (body.exclude_ids.length) tags.push(h("span", { class: "chip" }, `${body.exclude_ids.length} excluded`));
    $("#log").append(h("div", { class: "msg user" }, h("div", { class: "who" }, "You", ...tags), h("div", { class: "body" }, text)));
    this.scroll();
  }
  addError(msg) { $("#log").append(h("div", { class: "msg bot failed" }, h("div", { class: "who" }, "Not sent"), h("div", { class: "body" }, msg))); this.scroll(); }
  scroll() { const l = $("#log"); l.scrollTop = l.scrollHeight; }

  startTask(r, mode, body) {
    const body_el = h("div", { class: "body" });
    const subs = h("div", { class: "subs" });
    const meta = h("div", { class: "meta" }, h("span", {}, `${MODE_LABEL[mode]} · working`));
    const el = h("div", { class: "msg bot streaming" }, h("div", { class: "who" }, this.S.state.assistant["assistant.name"] || "NEXUS"), subs, body_el, meta);
    $("#log").append(el);
    const t = { id: r.task_id, trace: r.trace_id, mode, el, body: body_el, subs, meta, text: "", subTexts: new Map(), events: [], calls: {}, status: "running", t0: Date.now(), private: body.private };
    this.tasks.set(r.task_id, t);
    this.current = r.task_id;
    $("#send-btn").hidden = true; $("#stop-btn").hidden = false;
    this.view && this.view.face.setState("working");
    this.ctx.voice && this.ctx.voice.setState("waiting");
    this.renderPane("task");
    this.scroll();
    const held = this.held && this.held.get(r.task_id);
    if (held) { this.held.delete(r.task_id); for (const m of held) { if (m.kind === "event") this.onEvent(m); else this.onMessage(m); } }
  }

  // ---------------------------------------------------------------------------------------- live stream
  onMessage(m) {
    // a task can start streaming before the POST that created it returns: hold its messages until it is registered
    if (["delta", "done", "failed"].includes(m.kind) && m.task_id && !this.tasks.has(m.task_id)) { this.hold(m); return; }
    if (m.kind === "hello") { this.events = m.recent || []; this.renderPane(this.activePane()); return; }
    if (m.kind === "event") return this.onEvent(m);
    if (m.kind === "delta") return this.onDelta(m);
    if (m.kind === "flow") { this.view && this.view.onFlow(m); return; }
    if (m.kind === "done") return this.onDone(m);
    if (m.kind === "failed") return this.onFailed(m);
    if (m.kind === "approval") { this.ctx.refresh(); this.renderPane("approvals"); toast(`${m.agent} proposed a plan. Review it in Approvals.`); this.ctx.openTab("approvals"); }
  }

  hold(m) {
    this.held ||= new Map();
    const list = this.held.get(m.task_id) || [];
    list.push(m);
    this.held.set(m.task_id, list);
    setTimeout(() => this.held.delete(m.task_id), 30000);
  }

  onEvent(ev) {
    if (ev.task_id && !this.tasks.has(ev.task_id) && !ev._held) { this.view && !this.replaying && this.view.onEvent(ev); this.hold({ ...ev, _held: true }); this.events.push(ev); return; }
    if (!ev._held) this.events.push(ev);
    if (this.events.length > 600) this.events.splice(0, this.events.length - 600);
    if (!this.replaying && !ev._held) this.view && this.view.onEvent(ev);
    const t = ev.task_id && this.tasks.get(ev.task_id);
    if (t) {
      t.events.push(ev);
      if (ev.type === "model.request") t.calls[ev.event_id] = ev;
    }
    if (ev.type.startsWith("task.") || ev.type.startsWith("approval") || ev.type === "documents.parse") this.ctx.refresh().catch(() => {});
    const pane = this.activePane();
    if (pane === "task" || pane === "events" || (pane === "node" && this.picked) || pane === "jobs") this.throttledPane(pane);
  }

  throttledPane(p) {
    if (this.paneTimer) return;
    this.paneTimer = setTimeout(() => { this.paneTimer = 0; this.renderPane(p); }, 180);
  }

  onDelta(m) {
    const t = this.tasks.get(m.task_id);
    if (!t) return;
    if (["answer", "synthesis", "council.synthesis", "research.synthesis"].includes(m.purpose)) {
      t.text += m.text;
      t.body.textContent = t.text;
    } else {
      let s = t.subTexts.get(m.call_id);
      if (!s) {
        const pre = h("div", { class: "body" });
        const det = h("details", { class: "sub", open: ["council", "debate"].includes(t.mode) && m.purpose === "council.answer" ? "" : null }, h("summary", {}, `${m.label || m.purpose} · ${m.provider_id}/${m.model_id}`), pre);
        t.subs.append(det);
        s = { pre, text: "" };
        t.subTexts.set(m.call_id, s);
      }
      s.text += m.text;
      s.pre.textContent = s.text;
    }
    this.scrollIfNear();
  }
  scrollIfNear() { const l = $("#log"); if (l.scrollHeight - l.scrollTop - l.clientHeight < 140) l.scrollTop = l.scrollHeight; }

  async onDone(m) {
    const t = this.tasks.get(m.task_id);
    this.finishUi(m.task_id);
    if (!t) return;
    t.status = "completed";
    t.text = m.text;
    t.body.textContent = m.text;
    t.el.classList.remove("streaming");
    let task = null;
    try { task = await api.get(`/api/tasks/${m.task_id}`); } catch { /* the meta row stays minimal */ }
    const chips = [];
    if (m.fixture) chips.push(h("span", { class: "chip fixture", title: "Answered by the labelled test fixture, not a language model" }, "test fixture"));
    if (m.provider_id) chips.push(h("span", { class: "chip" }, `${m.provider_id} / ${m.model_id}`));
    if (task) {
      const est = task.calls.some((c) => c.cost_source && c.cost_source !== "provider");
      chips.push(h("span", { class: "chip", title: est ? "Estimated from token counts and list prices" : "Reported by the provider" }, `${fmt.usd(task.cost_usd)}${est ? " est." : ""}`));
      chips.push(h("span", { class: "chip" }, `${task.calls.length} call${task.calls.length === 1 ? "" : "s"} · ${fmt.ms(t.events.length ? (t.events[t.events.length - 1].ts - t.events[0].ts) * 1000 : Date.now() - t.t0)}`));
    }
    const used = h("button", { class: "chip", onclick: () => this.showContext(m.task_id) }, "What was used?");
    const replay = h("button", { class: "chip", onclick: () => this.replay(m.trace_id) }, "Replay trace");
    const save = h("button", { class: "chip", onclick: () => guard(() => api.post("/api/memories", { content: m.text.slice(0, 3900), kind: "semantic" }), "Saved to memory") }, "Save to memory");
    const speak = h("button", { class: "chip", onclick: () => this.sayAloud(m) }, "Speak");
    mount(t.meta, ...chips, used, speak, save, replay);
    if (m.citations && m.citations.length) {
      t.el.append(h("div", { class: "cites" }, m.citations.map((c) => c.url ? h("a", { href: c.url, target: "_blank", rel: "noopener noreferrer" }, `[${c.ref}] ${c.label}`)
        : h("span", {}, `[${c.ref}] ${c.label}`))));
    }
    if (m.extra && m.extra.compare) t.el.append(h("div", { class: "note" }, "Side-by-side results are in the Model lab."));
    if (t.private) (this.privateHistory ||= []).push({ role: "assistant", content: m.text });
    if (this.S.settings["voice.auto_speak"] || $("#read-aloud").checked) this.sayAloud(m);
    if (this.view && this.view.mode === "graph") this.flashGraph(m.task_id);
    this.renderPane("task");
  }

  onFailed(m) {
    const t = this.tasks.get(m.task_id);
    this.finishUi(m.task_id);
    if (!t) return;
    t.status = m.status;
    t.el.classList.remove("streaming");
    t.el.classList.add("failed");
    const label = { cancelled: "Stopped", blocked: "Blocked by a limit", failed: "Failed" }[m.status] || "Failed";
    if (!t.text) t.body.textContent = m.error;
    else t.el.append(h("div", { class: "note warn" }, m.error));
    mount(t.meta, h("span", { class: "chip warn" }, label), h("button", { class: "chip", onclick: () => this.replay(m.trace_id) }, "Replay trace"),
      m.status === "blocked" ? h("button", { class: "chip", onclick: () => this.ctx.openTab("budget") }, "Budget") : null,
      /Model Lab|provider|key/i.test(m.error) ? h("button", { class: "chip", onclick: () => this.ctx.show("lab") }, "Open Model lab") : null);
    this.renderPane("task");
  }

  finishUi(taskId) {
    if (this.current === taskId) { this.current = null; $("#send-btn").hidden = false; $("#stop-btn").hidden = true; }
    if (this.view && this.view.face.state === "working") this.view.face.setState("idle");
    if (this.ctx.voice && this.ctx.voice.state === "waiting") this.ctx.voice.setState("idle");
  }

  // ------------------------------------------------------------------------------------- conversations
  newConversation() {
    this.conv = null; this.convTitle = null; this.privateHistory = [];
    $("#conv-title").textContent = "New conversation";
    clear($("#log"));
    this.exclusions.clear();
    $("#msg").focus();
  }

  async toggleConversations() {
    const el = $("#conv-list");
    if (!el.hidden) { el.hidden = true; return; }
    const rows = await api.get("/api/conversations");
    mount(el, rows.length ? rows.map((c) => h("button", { onclick: () => { el.hidden = true; this.openConversation(c.conversation_id); } }, c.title || "Untitled",
      h("small", {}, `${c.messages} messages · ${fmt.ago(c.updated_at)}`))) : h("div", { class: "empty", style: { padding: "8px 12px" } }, "No saved conversations yet."));
    el.hidden = false;
  }

  async openConversation(id) {
    const c = await api.get(`/api/conversations/${id}`);
    this.conv = id; this.convTitle = c.title;
    $("#conv-title").textContent = c.title || "Conversation";
    const log = clear($("#log"));
    for (const m of c.messages) {
      if (m.role === "user") log.append(h("div", { class: "msg user" }, h("div", { class: "who" }, "You"), h("div", { class: "body" }, m.content)));
      else log.append(h("div", { class: "msg bot" }, h("div", { class: "who" }, this.S.state.assistant["assistant.name"] || "NEXUS"), h("div", { class: "body" }, m.content),
        h("div", { class: "meta" }, m.provider_id ? h("span", { class: "chip" }, `${m.provider_id} / ${m.model_id}`) : null, m.cost_usd !== null ? h("span", { class: "chip" }, fmt.usd(m.cost_usd)) : null,
          h("button", { class: "chip", onclick: () => this.showContext(m.task_id) }, "What was used?"), m.trace_id ? h("button", { class: "chip", onclick: () => this.replay(m.trace_id) }, "Replay trace") : null)));
    }
    this.scroll();
  }

  toggleTranscript(show) {
    $("#transcript").hidden = !show;
    $("#transcript-show").hidden = show;
    $("#stage").classList.toggle("no-transcript", !show);
    this.syncInset();
  }
  syncInset() {
    const tr = $("#transcript");
    if (this.view) this.view.setInset(tr.hidden || innerWidth <= 820 ? 0 : tr.offsetWidth + 10);
  }

  // ------------------------------------------------------------------------------------ context panel
  async showContext(taskId) {
    const rows = await api.get(`/api/tasks/${taskId}/context`);
    const sent = rows.filter((r) => r.transmitted), held = rows.filter((r) => !r.transmitted);
    const reason = (r) => ({ sent: "sent", excluded_local_only: "local-only", excluded_sensitive: "sensitive, no permission", excluded_topic: "excluded topic",
      excluded_by_user: "you excluded it", excluded_by_permission: "denied by a rule", excluded_agent_scope: "outside the agent's scope", context_limit: "over the context limit" }[r.reason] || r.reason);
    const row = (r) => {
      const ex = h("input", { type: "checkbox", checked: this.exclusions.has(r.item_id) ? "" : null, title: "Exclude from my next messages in this conversation" });
      ex.onchange = () => { if (ex.checked) this.exclusions.add(r.item_id); else this.exclusions.delete(r.item_id); };
      return h("tr", {}, h("td", {}, r.item_type), h("td", {}, r.exists ? r.text : h("em", { class: "note" }, "deleted since")), h("td", {}, r.provider_id),
        h("td", {}, reason(r)), h("td", {}, r.exists && r.item_type !== "chunk" && r.item_type !== "finding" ? h("label", { class: "tog" }, ex, "exclude") : ""));
    };
    sheet(h("h2", {}, "What was used for this answer"),
      h("p", { class: "note" }, "Every item NEXUS considered, which model it went to, and why anything was held back. The policy runs in code before each call; the model never sees withheld items."),
      h("h3", {}, `Sent (${sent.length})`),
      sent.length ? h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["Type", "Content", "To", "Why", ""].map((x) => h("th", {}, x)))), h("tbody", {}, sent.map(row))) : h("p", { class: "empty" }, "Nothing from your profile, memory or documents was sent."),
      h("h3", { style: { marginTop: "14px" } }, `Withheld (${held.length})`),
      held.length ? h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["Type", "Content", "From", "Why", ""].map((x) => h("th", {}, x)))), h("tbody", {}, held.map(row))) : h("p", { class: "empty" }, "Nothing was withheld."),
      h("p", { class: "note" }, "Exclusions apply to your next messages in this conversation. To correct a fact, open it in Profile."));
  }

  // ------------------------------------------------------------------------------------------- panes
  activePane() { const b = $("#side-tabs button.on"); return b ? b.dataset.tab : "task"; }

  renderPane(tab) {
    const el = $(`#pane-${tab}`);
    if (!el) return;
    if (tab === "task") return this.paneTask(el);
    if (tab === "node") return this.paneNode(el);
    if (tab === "events") return this.paneEvents(el);
    if (tab === "jobs") return this.paneJobs(el);
    if (tab === "approvals") return this.paneApprovals(el);
    if (tab === "budget") return this.paneBudget(el);
  }

  paneTask(el) {
    const t = this.current ? this.tasks.get(this.current) : [...this.tasks.values()].pop();
    if (!t) {
      mount(el, h("h3", {}, "Current task"), h("p", { class: "empty" }, "Send a message to see each step here as it happens: routing, the context packet, the model call, tokens, latency and cost."),
        h("h4", {}, "Modes"), h("dl", { class: "kv" }, Object.entries(MODE_HINT).flatMap(([k, v]) => [h("dt", {}, MODE_LABEL[k]), h("dd", {}, v)])));
      return;
    }
    const ev = t.events;
    const resp = ev.filter((e) => e.type === "model.response");
    const tin = resp.reduce((s, e) => s + (e.meta.tokens_in || 0), 0), tout = resp.reduce((s, e) => s + (e.meta.tokens_out || 0), 0);
    const cost = resp.reduce((s, e) => s + (e.meta.cost_usd || 0), 0);
    const lat = resp.length ? Math.max(...resp.map((e) => e.duration_ms || 0)) : null;
    const est = resp.some((e) => e.meta.cost_source !== "provider");
    const route = ev.find((e) => e.type === "route.selected");
    const fixture = ev.some((e) => e.fixture);
    mount(el,
      h("h3", {}, "Current task"),
      h("dl", { class: "kv" },
        h("dt", {}, "Mode"), h("dd", {}, MODE_LABEL[t.mode] || t.mode),
        h("dt", {}, "Status"), h("dd", {}, dot(t.status === "running" ? "running" : t.status), t.status),
        route ? [h("dt", {}, "Routed to"), h("dd", {}, `${route.provider_id} / ${route.model_id}`, route.meta.kind ? h("div", { class: "note" }, `${route.meta.kind}: ${route.meta.reason || ""}`) : null)] : null,
        h("dt", {}, "Trace"), h("dd", {}, h("button", { class: "chip", onclick: () => this.replay(t.trace) }, t.trace.slice(0, 18) + "…"))),
      fixture ? h("p", { class: "note warn" }, "This task used the labelled test fixture. Its steps are real; its answer is not from a model.") : null,
      h("div", { class: "stat-grid" },
        h("div", { class: "stat" }, h("span", {}, "Tokens in"), h("b", {}, fmt.n(tin))),
        h("div", { class: "stat" }, h("span", {}, "Tokens out"), h("b", {}, fmt.n(tout))),
        h("div", { class: "stat" }, h("span", {}, "Cost"), h("b", {}, fmt.usd(cost)), est && resp.length ? h("em", {}, " estimated") : null),
        h("div", { class: "stat" }, h("span", {}, "Model calls"), h("b", {}, ev.filter((e) => e.type === "model.request").length)),
        h("div", { class: "stat" }, h("span", {}, "Slowest call"), h("b", {}, fmt.ms(lat))),
        h("div", { class: "stat" }, h("span", {}, "Elapsed"), h("b", {}, ev.length ? fmt.ms((ev[ev.length - 1].ts - ev[0].ts) * 1000) : "n/a"))),
      resp.length ? [h("h4", {}, "Cost by call"), h("div", { class: "calls-list" }, resp.map((e) => h("div", {},
        h("span", {}, h("b", {}, e.meta.label || e.meta.purpose || "call"), ` · ${e.model_id}${e.meta.tier ? ` · ${e.meta.tier}` : ""}`),
        h("span", {}, `${fmt.n((e.meta.tokens_in || 0) + (e.meta.tokens_out || 0))} tok`), h("b", {}, fmt.usd(e.meta.cost_usd || 0)))))] : null,
      ev.some((e) => e.type === "budget.fallback") ? h("p", { class: "note warn" }, "A budget limit was reached during this task, so NEXUS switched to a free or local model instead of stopping.") : null,
      h("h4", {}, "Execution stages"),
      h("div", { class: "stages" }, ev.map((e) => {
        const c = category(e);
        const { who, detail } = evText(e, this.S.providers);
        return h("div", { class: `stage-row${c === "error" ? " err" : ""}${e.fixture ? " fixture" : ""}`, title: detail },
          h("i", { style: { background: COLORS[c] } }), h("span", {}, `${e.type} · ${who}${detail ? " · " + detail : ""}`), h("b", {}, e.duration_ms ? fmt.ms(e.duration_ms) : fmt.time(e.ts)));
      })));
  }

  paneEvents(el) {
    const filters = [["all", "All"], ["model", "Models"], ["memory", "Memory"], ["profile", "Profile"], ["research", "Research"], ["db", "Database"], ["speech", "Voice"], ["error", "Errors"]];
    const pass = (e) => this.evFilter === "all" ? true : this.evFilter === "error" ? e.status === "error" : this.evFilter === "model" ? e.type.startsWith("model") || e.type.startsWith("route")
      : this.evFilter === "memory" ? e.type.startsWith("memory") || e.type === "context.search" : e.type.startsWith(this.evFilter);
    const list = this.events.filter(pass).slice(-150).reverse();
    mount(el,
      h("div", { class: "row" }, filters.map(([k, l]) => h("button", { class: `chip${this.evFilter === k ? " on" : ""}`, style: this.evFilter === k ? { color: "var(--white)", borderColor: "var(--cyan)" } : null,
        onclick: () => { this.evFilter = k; this.paneEvents(el); } }, l))),
      h("p", { class: "note" }, "Live from the event bus. Hollow dots are the test fixture. Click one to inspect it."),
      list.length ? h("div", { class: "evlist" }, list.map((e) => {
        const c = category(e);
        const { who, detail } = evText(e, this.S.providers);
        return h("div", { class: `ev${c === "error" ? " err" : ""}`, onclick: () => this.inspect({ kind: "event", event: e }) },
          h("i", { class: e.fixture ? "hollow" : "", style: { background: COLORS[c], color: COLORS[c] } }), h("span", {}, h("b", {}, e.type), ` ${who}${detail ? " · " + detail : ""}`), h("em", {}, fmt.time(e.ts)));
      })) : h("p", { class: "empty" }, "No events yet."));
  }

  async paneJobs(el) {
    let tasks = [];
    try { tasks = await api.get("/api/tasks?limit=25"); } catch { /* shown empty */ }
    const running = tasks.filter((t) => ["running", "queued", "waiting_approval"].includes(t.status));
    $("#jobs-badge").textContent = running.length || "";
    mount(el, h("h3", {}, "Active jobs"), running.length ? running.map((t) => h("div", { class: "card", style: { marginBottom: "6px" } }, h("div", { class: "row" }, dot(t.status), h("b", { class: "grow" }, t.title),
      h("button", { class: "btn sm danger", onclick: () => guard(() => api.post(`/api/tasks/${t.task_id}/cancel`), "Cancelling") }, "Cancel")), h("p", {}, `${MODE_LABEL[t.mode] || t.mode} · ${t.status} · ${fmt.ago(t.created_at)}`)))
      : h("p", { class: "empty" }, "Nothing is running."),
    h("h4", {}, "Recent"),
    h("div", { class: "evlist" }, tasks.filter((t) => !running.includes(t)).map((t) => h("div", { class: "ev", onclick: () => this.replay(t.trace_id) }, h("i", { class: `st-${t.status}` }),
      h("span", {}, h("b", {}, t.title || t.mode), ` · ${t.mode} · ${t.status}${t.cost_usd ? " · " + fmt.usd(t.cost_usd) : ""}`), h("em", {}, fmt.ago(t.created_at))))));
  }

  async paneApprovals(el) {
    let rows = [];
    try { rows = await api.get("/api/approvals?status=pending"); } catch { /* empty */ }
    $("#appr-badge").textContent = rows.length || "";
    if (this.view) this.view.network.pendingApprovals = rows.length > 0;
    mount(el, h("h3", {}, "Waiting for your approval"), h("p", { class: "note" }, "Agents and consequential steps stop here. Nothing in a plan runs until you approve it."),
      rows.length ? rows.map((a) => {
        const plan = a.plan ? JSON.parse(a.plan) : null;
        return h("div", { class: "card", style: { marginBottom: "8px" } }, h("b", {}, a.summary), h("p", {}, a.title),
          plan ? h("ol", { style: { margin: "6px 0", paddingLeft: "18px", color: "var(--dim)" } }, plan.steps.map((s) => h("li", {}, h("b", { style: { color: "var(--text)" } }, s.title), ": ", s.instruction))) : null,
          h("div", { class: "row" }, h("button", { class: "btn ok", onclick: async () => { await guard(() => api.post(`/api/approvals/${a.approval_id}`, { approve: true }), "Approved: running the plan"); this.paneApprovals(el); this.ctx.refresh(); } }, "Approve and run"),
            h("button", { class: "btn danger", onclick: async () => { await guard(() => api.post(`/api/approvals/${a.approval_id}`, { approve: false }), "Declined"); this.paneApprovals(el); this.ctx.refresh(); } }, "Decline")));
      }) : h("p", { class: "empty" }, "No approvals pending."));
  }

  async paneBudget(el) {
    const b = await api.get("/api/budget").catch(() => null);
    if (!b) return;
    const bar = (spent, cap) => h("div", { class: "bar-h" }, h("i", { style: { width: `${Math.min(100, cap ? (spent / cap) * 100 : 0)}%`, background: spent > cap ? "var(--red)" : spent > cap * 0.8 ? "var(--amber)" : "var(--cyan)" } }));
    mount(el, h("h3", {}, "Cost and limits"),
      h("p", { class: "note" }, b.note),
      h("dl", { class: "kv" }, h("dt", {}, "Today"), h("dd", {}, `${fmt.usd(b.daily.spent)} of ${fmt.usd(b.daily.cap)}`, bar(b.daily.spent, b.daily.cap)),
        h("dt", {}, "This month"), h("dd", {}, `${fmt.usd(b.monthly.spent)} of ${fmt.usd(b.monthly.cap)}`, bar(b.monthly.spent, b.monthly.cap)),
        h("dt", {}, "Per task"), h("dd", {}, fmt.usd(b.per_task)), h("dt", {}, "Calls per task"), h("dd", {}, b.max_calls_per_task),
        h("dt", {}, "Parallel calls"), h("dd", {}, b.max_concurrency),
        h("dt", {}, "Unknown prices"), h("dd", {}, `assumed $${b.assumed_prices.in} in / $${b.assumed_prices.out} out per million tokens`)),
      h("h4", {}, "How this month's costs were measured"),
      b.cost_sources.length ? h("dl", { class: "kv" }, b.cost_sources.flatMap((c) => [h("dt", {}, { provider: "Reported by provider", catalog: "List price × tokens", user: "Your price × tokens", assumed: "Assumed price × tokens", none: "No charge (local)" }[c.cost_source] || c.cost_source || "not priced"), h("dd", {}, `${c.n} calls · ${fmt.usd(c.usd)}`)])) : h("p", { class: "empty" }, "No model calls yet this month."),
      h("button", { class: "btn", style: { marginTop: "10px" }, onclick: () => this.ctx.show("settings") }, "Change limits"));
  }

  // ------------------------------------------------------------------------------------------ inspector
  inspect(p) { this.picked = p; this.paneNode($("#pane-node")); }

  paneNode(el) {
    const p = this.picked;
    if (!p) { mount(el, h("h3", {}, "Inspector"), h("p", { class: "empty" }, "Click a cluster, a brain region, a knowledge-graph node or an event to see what it is and what it has done.")); return; }
    if (p.kind === "event") {
      const e = p.event;
      mount(el, h("h3", {}, e.type), h("dl", { class: "kv" }, [["Status", e.status], ["From", moduleLabel(e.source, this.S.providers)], ["To", e.destination ? moduleLabel(e.destination, this.S.providers) : "n/a"],
        ["Provider", e.provider_id || "n/a"], ["Model", e.model_id || "n/a"], ["Duration", e.duration_ms ? fmt.ms(e.duration_ms) : "n/a"], ["Time", fmt.time(e.ts)], ["Trace", e.trace_id], ["Task", e.task_id || "n/a"],
        ["Category", CATEGORY_LABEL[category(e)]], ["Source", e.fixture ? "test fixture" : "real"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("h4", {}, "Safe metadata"), h("pre", { class: "code", style: { whiteSpace: "pre-wrap", fontSize: "12px", color: "var(--dim)" } }, JSON.stringify(e.meta, null, 1)),
      h("button", { class: "btn", onclick: () => this.replay(e.trace_id) }, "Replay this trace"));
      return;
    }
    if (p.kind === "cluster") {
      const c = p.cluster;
      const hist = this.events.filter((e) => e.source === c.id || e.destination === c.id).slice(-60);
      const resp = hist.filter((e) => e.type === "model.response");
      const prov = c.provider;
      mount(el, h("h3", {}, c.label),
        h("dl", { class: "kv" }, h("dt", {}, "Module"), h("dd", {}, c.id), h("dt", {}, "State"), h("dd", {}, c.idle ? "not connected" : c.act > 0.08 ? "active" : "idle"),
          prov ? [h("dt", {}, "Role"), h("dd", {}, prov.role), h("dt", {}, "Default model"), h("dd", {}, prov.default_model || "n/a"), h("dt", {}, "Key"), h("dd", {}, prov.needs_key ? (prov.has_key ? "set" : "not set") : "not needed")] : null,
          h("dt", {}, "Events seen"), h("dd", {}, hist.length),
          resp.length ? [h("dt", {}, "Tokens"), h("dd", {}, `${resp.reduce((s, e) => s + (e.meta.tokens_in || 0), 0)} in, ${resp.reduce((s, e) => s + (e.meta.tokens_out || 0), 0)} out`),
            h("dt", {}, "Avg latency"), h("dd", {}, fmt.ms(resp.reduce((s, e) => s + (e.duration_ms || 0), 0) / resp.length)), h("dt", {}, "Cost"), h("dd", {}, fmt.usd(resp.reduce((s, e) => s + (e.meta.cost_usd || 0), 0)))] : null),
        prov && c.idle ? h("button", { class: "btn primary", onclick: () => this.ctx.show("lab") }, "Connect in Model lab") : null,
        h("h4", {}, "Recent events"), this.evList(hist.slice().reverse().slice(0, 30)));
      return;
    }
    if (p.kind === "region") {
      mount(el, h("h3", {}, (p.region || "region").replace("_", " ")), h("p", { class: "note" }, REGION_LABEL[p.region] || ""),
        h("p", { class: "note" }, "Region mapping is a visual metaphor for which part of NEXUS is working, not a claim about how models compute."),
        h("h4", {}, "Recent events that lit it"), this.evList(p.history || []));
      return;
    }
    if (p.kind === "graph") return this.inspectGraph(el, p.node);
  }

  evList(list) {
    if (!list.length) return h("p", { class: "empty" }, "None yet.");
    return h("div", { class: "evlist" }, list.map((e) => {
      const c = category(e);
      const { who, detail } = evText(e, this.S.providers);
      return h("div", { class: "ev", onclick: () => this.inspect({ kind: "event", event: e }) }, h("i", { class: e.fixture ? "hollow" : "", style: { background: COLORS[c], color: COLORS[c] } }),
        h("span", {}, h("b", {}, e.type), ` ${who}${detail ? " · " + detail : ""}`), h("em", {}, fmt.time(e.ts)));
    }));
  }

  async inspectGraph(el, n) {
    const rec = n.record || {};
    mount(el, h("h3", {}, n.label), h("p", { class: "note" }, `${n.type}${n.status ? " · " + n.status : ""}${n.local_only ? " · local-only" : ""}`));
    if (rec.table === "profile_attributes") {
      const a = await api.get(`/api/profile/attributes/${rec.id}`);
      el.append(h("dl", { class: "kv" }, [["Category", a.category], ["Value", fmt.val(a.value)], ["Status", a.status], ["Origin", a.origin], ["Sensitivity", a.sensitivity], ["Local-only", a.local_only ? "yes" : "no"],
        ["Source", a.source_type ? `${a.source_type}${a.locator ? " · " + a.locator : ""}` : "n/a"], ["Evidence", a.excerpt || "n/a"], ["Updated", fmt.ago(a.updated_at)]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
        h("h4", {}, "Used in answers"), a.used.length ? h("div", { class: "evlist" }, a.used.slice(0, 12).map((u) => h("div", { class: "ev" }, h("i", { class: `st-${u.transmitted ? "sent" : "blocked"}` }),
          h("span", {}, `${u.transmitted ? "sent to" : "withheld from"} ${u.provider_id} · ${u.reason}`), h("em", {}, fmt.ago(u.created_at))))) : h("p", { class: "empty" }, "Not used yet."),
        h("button", { class: "btn", onclick: () => { this.ctx.show("profile"); setTimeout(() => window.dispatchEvent(new CustomEvent("nexus:attr", { detail: rec.id })), 60); } }, "Open in Profile"));
    } else if (rec.table) {
      el.append(h("p", { class: "note" }, `Record ${rec.table} / ${rec.id}`), h("button", { class: "btn", onclick: () => this.ctx.show("profile") }, "Open Profile"));
    }
  }

  async loadGraph() {
    try { this.view.graph.set(await api.get("/api/profile/graph")); } catch (e) { toast(e.message, true); }
  }
  async flashGraph(taskId) {
    try { this.view.graph.showUsage(await api.get(`/api/tasks/${taskId}/context`)); } catch { /* nothing to show */ }
  }

  // -------------------------------------------------------------------------------------------- replay
  async replay(traceId) {
    if (!traceId || !this.view) return;
    const evs = await api.get(`/api/traces/${traceId}`);
    if (!evs.length) { toast("That trace has no stored events (they may have expired)."); return; }
    this.ctx.show("command");
    const banner = $("#replay-banner");
    const t0 = evs[0].ts, span = Math.max(0.5, evs[evs.length - 1].ts - t0);
    const range = h("input", { type: "range", min: 0, max: 1000, value: 0 });
    const speedSel = h("select", { class: "in", style: { padding: "1px 4px" } }, ["0.5", "1", "2", "4"].map((s) => h("option", { value: s, selected: s === "1" ? "" : null }, `${s}×`)));
    const playBtn = h("button", { class: "btn sm" }, "Pause");
    const close = h("button", { class: "btn sm" }, "End replay");
    mount(banner, h("span", {}, `Replay of a stored trace · ${evs.length} events · ${span.toFixed(1)} s`), playBtn, range, speedSel, close);
    banner.hidden = false;
    this.replaying = true;
    let pos = 0, idx = 0, playing = true, last = performance.now();
    const seek = (p) => { pos = p; idx = evs.findIndex((e) => e.ts - t0 >= pos); if (idx < 0) idx = evs.length; };
    range.oninput = () => seek((range.value / 1000) * span);
    playBtn.onclick = () => { playing = !playing; playBtn.textContent = playing ? "Pause" : "Play"; last = performance.now(); };
    const stop = () => { this.replaying = false; banner.hidden = true; cancelAnimationFrame(this.replayRaf); };
    close.onclick = stop;
    const tick = (now) => {
      const dt = (now - last) / 1000; last = now;
      if (playing) {
        pos += dt * parseFloat(speedSel.value);
        while (idx < evs.length && evs[idx].ts - t0 <= pos) { this.view.onEvent(evs[idx], { replay: true }); idx++; }
        range.value = Math.min(1000, (pos / span) * 1000);
        if (pos > span + 1.5) { playing = false; playBtn.textContent = "Play"; seek(0); }
      }
      if (this.replaying) this.replayRaf = requestAnimationFrame(tick);
    };
    this.replayRaf = requestAnimationFrame(tick);
  }

  // ------------------------------------------------------------------------------------- filters, legend
  renderFilters() {
    const el = $("#filters");
    const cats = [["provider", "Providers", ["language", "synthesis"]], ["memory", "Memory", ["memory"]], ["analysis", "Database", ["analysis"]], ["search", "Research", ["search"]],
      ["voice", "Voice", ["voice"]], ["planning", "Agents and routing", ["planning", "approval"]], ["error", "Errors", ["error"]]];
    const on = new Set();
    const apply = () => {
      const n = this.view && this.view.network;
      if (!n) return;
      n.filter = on.size ? new Set([...on].flatMap((k) => cats.find((c) => c[0] === k)[2])) : null;
    };
    for (const [k, label] of cats) {
      const b = h("button", {}, label);
      b.onclick = () => { if (on.has(k)) on.delete(k); else on.add(k); b.classList.toggle("on", on.has(k)); apply(); };
      el.append(b);
    }
    const act = h("button", { title: "Hide clusters with no recent activity" }, "Active only");
    act.onclick = () => { act.classList.toggle("on"); if (this.view) this.view.network.activeOnly = act.classList.contains("on"); };
    el.append(act);
  }

  renderLegend() {
    const el = $("#legend");
    const collapsed = (() => { try { return localStorage.getItem("nexus-legend") !== "open"; } catch { return true; } })();
    el.classList.toggle("collapsed", collapsed);
    const head = h("div", { class: "legend-head" }, h("span", {}, "Legend"), h("span", {}, collapsed ? "Show" : "Hide"));
    head.onclick = () => { el.classList.toggle("collapsed"); head.lastChild.textContent = el.classList.contains("collapsed") ? "Show" : "Hide"; try { localStorage.setItem("nexus-legend", el.classList.contains("collapsed") ? "closed" : "open"); } catch { /* fine */ } };
    mount(el, head, ...Object.entries(CATEGORY_LABEL).map(([k, v]) => h("div", { class: "row" }, h("i", { style: { background: COLORS[k] } }), v)),
      h("div", { class: "row" }, h("i", { class: "hollow" }), "Test fixture (not a model)"),
      h("p", {}, "Dots move only when an event reports a transfer, in its direction. More dots mean a larger payload (log scale: 2 under 1 KB, 10 at 256 KB or more). Speed is a display setting. Dim clusters are idle or not connected. The slow camera drift is decoration and can be turned off in Settings."));
  }
}

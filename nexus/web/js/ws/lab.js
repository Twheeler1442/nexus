// Model laboratory: providers and keys, model catalogue and prices, parameter profiles, routing weights with a live
// preview, and side-by-side comparison. Parameters and routing personalise behaviour; they never change model weights.
import { confirm2, dot, field, fmt, guard, h, input, mount, select, table, tabs, toast } from "../ui.js";
import { vaultCard } from "../editions.js";
import { openRouterStart } from "../relay.js";
import { EDITION } from "../runtime.js";

let ctx, tab = "providers", root;
const api = () => ctx.api;

export async function render(r, c) {
  ctx = c; root = r;
  const body = h("div", { class: "ws-body" });
  mount(root, h("div", { class: "ws-head" }, h("div", {}, h("h2", {}, "Model laboratory"),
    h("p", {}, `Connect pretrained models with your own keys, test them for real, set prices and parameters, tune routing and compare models on the same prompt. ${EDITION === "local" ? "Keys go to the operating system keychain or an encrypted file, never to the database or the browser." : "Keys stay in this browser, in a vault encrypted with your passphrase, never in the database or a backup."}`))),
  tabs([["providers", "Providers"], ["models", "Models and prices"], ["costs", "Costs"], ["params", "Parameter profiles"], ["routing", "Routing"], ["compare", "Compare"]], tab, (k) => { tab = k; draw(body); }), body);
  draw(body);
}

function draw(body) { return { providers, models, costs, params, routing, compare }[tab](body); }

// the four intelligence tiers, from where a model runs and its list price per million output tokens
const TIER_NAME = { local: "Local", light: "Light", advanced: "Advanced", frontier: "Frontier", chat: "Your chat" };
const TIER_COLOR = { local: "var(--green)", light: "var(--cyan)", advanced: "#7aa2ff", frontier: "var(--amber)", chat: "#b48cff" };
export function tierOf(p, m) {
  // same rule as the server (routing.tier_of): place first, then a fast/cheap label, then the output price
  if (p.is_local || ["ollama", "fixture"].includes(p.kind)) return "local";
  if (["relay", "claude_page"].includes(p.kind)) return "chat";
  const caps = m.capabilities || [], out = m.output_per_mtok;
  if (caps.includes("fast") || caps.includes("cheap")) return out !== null && out !== undefined && out > 15 ? "advanced" : "light";
  if (out === null || out === undefined) return "frontier";
  if (!caps.length && out <= 4) return "light";
  return out <= 15 ? "advanced" : "frontier";
}
const tierChip = (t) => h("span", { class: "chip", style: { borderColor: TIER_COLOR[t], color: TIER_COLOR[t] } }, TIER_NAME[t] || t);

// every way an AI can take part, side by side: an API key, the chat you already pay for, a sign-in through OpenRouter,
// or a model on this computer
function connections(list, body) {
  const by = Object.fromEntries(list.map((p) => [p.provider_id, p]));
  const fams = [["ChatGPT", "openai", "chatgpt_web"], ["Claude", "anthropic", "claude_web"], ["Gemini", "gemini", "gemini_web"], ["Perplexity", "perplexity", "perplexity_web"],
    ["Grok", "xai", "grok_web"], ["DeepSeek", "deepseek", "deepseek_web"], ["Mistral", "mistral", null]];
  const jump = (pid) => () => { const el = document.getElementById(`prov-${pid}`); if (el) { el.scrollIntoView({ behavior: "smooth", block: "center" }); el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 1600); } };
  const na = () => h("span", { class: "note" }, "n/a");
  const apiCell = (p) => !p ? na() : h("span", {}, dot(p.status === "connected" && p.enabled ? "connected" : p.has_key ? "untested" : "not_configured"),
    h("button", { class: "linkish", onclick: jump(p.provider_id) }, p.status === "connected" && p.enabled ? "connected" : p.has_key ? "key set, test it" : "add key"));
  const chatCell = (p) => {
    if (!p) return na();
    const c = h("input", { type: "checkbox", checked: p.enabled ? "" : null });
    c.onchange = async () => { await guard(() => api().patch(`/api/providers/${p.provider_id}`, { enabled: c.checked }), c.checked ? `${p.label} on` : `${p.label} off`); await ctx.refresh(); ctx.command && ctx.command.renderModes(); };
    return h("label", { class: "tog" }, c, p.enabled ? "on, no key" : "off");
  };
  const or = by.openrouter;
  const orOn = or && or.has_key;
  const orCell = () => h("span", {}, dot(orOn ? (or.status === "connected" ? "connected" : "untested") : "not_configured"), h("button", { class: "linkish", onclick: jump("openrouter") }, orOn ? "signed in" : "sign in"));
  const ol = by.ollama;
  const localCell = () => h("span", {}, dot(ol && ol.status === "connected" && ol.enabled ? "connected" : "untested"), h("button", { class: "linkish", onclick: jump("ollama") }, ol && ol.status === "connected" ? "Ollama connected" : "set up Ollama"));
  const data = [...fams.map(([name, apiId, chatId]) => ({ name, api: by[apiId], chat: chatId && by[chatId], local: false })), { name: "Open models", api: null, chat: null, local: true }];
  const grid = table(data, [["name", "AI", (r) => h("b", {}, r.name)], ["api", "API key", (r) => apiCell(r.api)], ["chat", "Your chat", (r) => chatCell(r.chat)],
    ["or", "OpenRouter", () => orCell()], ["local", "Local", (r) => (r.local ? localCell() : na())]], { sortable: false });
  grid.classList && grid.classList.add("conn-grid");
  const S = ctx.S.settings || {};
  const free = h("input", { type: "checkbox", checked: S["routing.prefer_free"] ? "" : null });
  free.onchange = async () => { await guard(() => api().patch("/api/settings", { "routing.prefer_free": free.checked }), free.checked ? "Free and local models go first when they can do the job" : "Scores decide as usual"); ctx.refresh(); };
  const ded = h("input", { type: "checkbox", checked: S["relay.dedicated_windows"] ? "" : null });
  ded.onchange = async () => { await guard(() => api().patch("/api/settings", { "relay.dedicated_windows": ded.checked }), ded.checked ? "Each chat opens in its own window that keeps its sign-in" : "Chats open with your browser's sign-ins"); ctx.refresh(); };
  return h("div", { class: "card wide" }, h("h3", {}, "How each AI connects"),
    h("p", {}, "Pick a way per AI, or several. An API key gives full automatic use and is billed per token. Your chat uses the subscription you already have: no key and no per-token cost, but you paste each reply back. OpenRouter is one sign-in for many models. Local models run on this computer for free."),
    grid,
    h("div", { class: "row", style: { marginTop: "8px" } }, h("label", { class: "tog" }, free, "Prefer free and local models when they can do the job"),
      EDITION === "local" ? h("label", { class: "tog" }, ded, "Open each chat in its own window that keeps its sign-in") : null));
}

function orConnect() {
  // OpenRouter's sign-in sends you back here with a one-time code, which the backend exchanges for a key
  const go = async () => { const { url } = await openRouterStart(); location.href = url; };
  return h("div", { class: "card-sub" }, h("p", { class: "note" }, "Or connect without copying a key: sign in to OpenRouter and approve NEXUS. OpenRouter also lists free models."),
    h("div", { class: "row" }, h("button", { class: "btn primary", onclick: go }, "Connect with OpenRouter")));
}

async function providers(body) {
  const list = await api().get("/api/providers");
  const vault = await vaultCard(api(), () => { providers(body); ctx.refresh(); });
  const cards = list.map((p) => {
    const key = input({ type: "password", placeholder: p.key_locked ? "Key saved (vault locked)" : p.has_key ? `Key set (${p.key_hint})` : "Paste API key", autocomplete: "off", style: { flex: "1" } });
    const out = h("div", { class: "note" });
    const base = input({ value: p.base_url || "", placeholder: "https://…/v1", style: { flex: "1" } });
    const models = p.models.filter((m) => m.enabled || m.model_id === p.default_model);
    const def = select(models.map((m) => [m.model_id, m.model_id]), p.default_model || "");
    def.onchange = () => guard(() => api().patch(`/api/providers/${p.provider_id}`, { default_model: def.value }), "Default model set");
    const enabled = h("input", { type: "checkbox", checked: p.enabled ? "" : null });
    enabled.onchange = async () => { await guard(() => api().patch(`/api/providers/${p.provider_id}`, { enabled: enabled.checked })); ctx.refresh().then(() => ctx.command && ctx.command.renderModes()); };
    const test = async () => {
      out.textContent = "Testing…";
      const r = p.provider_id === "elevenlabs" ? await api().get("/api/voice/voices").then((v) => ({ ok: true, models: v.length, method: "listed voices" })).catch((e) => ({ ok: false, error: e.message }))
        : await api().post(`/api/providers/${p.provider_id}/test`);
      out.textContent = r.ok ? `Connected: ${r.models} ${p.provider_id === "elevenlabs" ? "voices" : "models"} found (${r.method}).` : `Failed: ${r.error}`;
      out.style.color = r.ok ? "var(--green)" : "var(--red)";
      await ctx.refresh();
      ctx.view && ctx.view.setProviders(ctx.S.providers);
      ctx.command && ctx.command.renderModes();
      if (r.ok) setTimeout(() => providers(body), 1200);
    };
    const state = p.status === "connected" ? "connected" : p.status === "error" ? "error" : p.needs_key && !p.has_key ? "not_configured" : "untested";
    return h("div", { class: "card", id: `prov-${p.provider_id}` },
      h("div", { class: "row" }, dot(state), h("b", { class: "grow" }, p.label), p.chat || p.provider_id === "elevenlabs" ? h("label", { class: "tog" }, enabled, "Enabled") : null),
      h("p", {}, p.role),
      p.provider_id === "fixture" ? h("p", { class: "note warn" }, "Not a model. It answers \"[Test fixture, not a model]\" so you can try routing, retrieval, budgets and the visuals without a key. Its events are drawn hollow.") : null,
      p.kind === "relay" ? h("p", { class: "note" }, "No key. NEXUS prepares each message with your context, you paste it into this chat where you are signed in and paste the reply back. Pick it in Manual or Council mode; automatic routing uses it only when nothing else is connected. ", h("a", { href: p.base_url, target: "_blank", rel: "noopener" }, "Open the chat")) : null,
      p.provider_id === "openrouter" && EDITION !== "claude" && !p.has_key ? orConnect() : null,
      p.needs_key ? h("div", { class: "row" }, key, h("button", { class: "btn", onclick: async () => { if (!key.value) return; await guard(() => api().put(`/api/providers/${p.provider_id}/key`, { key: key.value }), "Key saved securely"); key.value = ""; providers(body); ctx.refresh(); } }, "Save key"),
        p.has_key ? confirm2(h("button", { class: "btn" }, "Remove"), "Remove key?", async () => { await guard(() => api().del(`/api/providers/${p.provider_id}/key`), "Key removed"); providers(body); ctx.refresh(); }) : null) : null,
      ["custom", "ollama", "openrouter"].includes(p.kind) ? h("div", { class: "row" }, base, h("button", { class: "btn", onclick: () => guard(() => api().patch(`/api/providers/${p.provider_id}`, { base_url: base.value }), "Saved") }, "Set URL")) : null,
      p.chat && models.length ? h("div", { class: "row" }, h("span", { class: "note" }, "Default model"), def) : null,
      h("div", { class: "row" }, h("button", { class: "btn primary", onclick: test, disabled: p.needs_key && !p.has_key ? "" : null }, "Test connection"),
        p.recent && p.recent.n ? h("span", { class: "note" }, `${p.recent.n} recent calls · ${Math.round((p.recent.ok || 0) * 100)}% ok · ${fmt.ms(p.recent.lat)}`) : null),
      p.last_error ? h("p", { class: "note warn" }, p.last_error) : null, out);
  });
  const relays = list.filter((p) => p.kind === "relay");
  const sessions = h("div", { class: "card wide" }, h("h3", {}, "Your chat subscriptions, no API keys"),
    h("p", {}, "ChatGPT, Claude, Gemini, Perplexity, Grok and DeepSeek can take part through the chats you are already signed into. Tick Enabled on the ones you use, then choose them in Manual or Council mode. NEXUS builds each message, including only the context your privacy rules allow, and waits while you paste it in and paste the reply back. It never types into or scrapes those sites: their terms forbid scripted use and accounts that do it get flagged."),
    EDITION === "local" ? h("button", { class: "btn", onclick: async () => { const ids = relays.filter((p) => p.enabled).map((p) => p.provider_id); if (!ids.length) return toast("Enable a chat first", true); const r = await guard(() => api().post("/api/sessions/open", { provider_ids: ids, dedicated: !!(ctx.S.settings || {})["relay.dedicated_windows"] })); if (r) toast(`Opened ${r.opened.join(", ")} beside NEXUS`); } }, "Open my enabled chats beside NEXUS")
      : h("p", { class: "note" }, "Each waiting request has a button that copies the message and opens that chat in a new tab."));
  mount(body, connections(list, body), vault, sessions, h("p", { class: "note" }, "A test lists the provider's models (free) where the provider has a model list; Perplexity has none, so its test is a one-token search billed at a fraction of a cent. Status comes only from real tests: nothing is shown as connected until it answered."),
    h("div", { class: "cards" }, cards));
}

async function models(body) {
  const list = (await api().get("/api/providers")).filter((p) => p.chat);
  const pick = select(list.map((p) => [p.provider_id, p.label]), models.last || list[0].provider_id);
  const out = h("div");
  const fill = () => {
    models.last = pick.value;
    const p = list.find((x) => x.provider_id === pick.value);
    mount(out, table(p.models, [["model_id", "Model", (m) => h("span", {}, m.model_id, m.model_id === p.default_model ? h("span", { class: "chip", style: { marginLeft: "6px" } }, "default") : null)],
      ["enabled", "Use", (m) => { const c = h("input", { type: "checkbox", checked: m.enabled ? "" : null }); c.onchange = () => guard(() => api().patch(`/api/models/${p.provider_id}/${m.model_id}`, { enabled: c.checked }), "Saved"); return c; }],
      ["capabilities", "Capabilities", (m) => { const i = input({ value: m.capabilities.join(", "), style: { width: "220px" } }); i.onchange = () => guard(() => api().patch(`/api/models/${p.provider_id}/${m.model_id}`, { capabilities: i.value.split(",").map((s) => s.trim()).filter(Boolean) }), "Saved"); return i; }],
      ["input_per_mtok", "$ in / M", (m) => { const i = input({ type: "number", step: "0.01", min: 0, value: m.input_per_mtok ?? "", style: { width: "80px" } }); i.onchange = () => guard(() => api().patch(`/api/models/${p.provider_id}/${m.model_id}`, { input_per_mtok: parseFloat(i.value) }), "Price saved"); return i; }],
      ["output_per_mtok", "$ out / M", (m) => { const i = input({ type: "number", step: "0.01", min: 0, value: m.output_per_mtok ?? "", style: { width: "80px" } }); i.onchange = () => guard(() => api().patch(`/api/models/${p.provider_id}/${m.model_id}`, { output_per_mtok: parseFloat(i.value) }), "Price saved"); return i; }],
      ["price_source", "Price from", (m) => ({ catalog: "list price (verify)", user: "you", unknown: "unknown: budget assumes high" }[m.price_source])],
      ["tier", "Tier", (m) => tierChip(tierOf(p, m))],
      ["benchmark", "Your score", (m) => { const i = input({ type: "number", min: 0, max: 100, value: m.benchmark ?? "", style: { width: "70px" } }); i.onchange = () => guard(() => api().patch(`/api/models/${p.provider_id}/${m.model_id}`, { benchmark: parseFloat(i.value) }), "Saved"); return i; }]],
    { empty: "No models yet. Test the connection to discover them." }));
  };
  pick.onchange = fill;
  mount(body, h("p", { class: "note" }, "Capabilities drive routing (code, review, web, vision, long_context, reasoning, writing, fast, cheap, planning, documents). Prices are per million tokens; costs shown elsewhere are estimates from them unless a provider reports its own cost. List prices were checked on 9 December 2026."),
    h("p", { class: "note" }, "Tier: models marked fast or cheap are Light; the rest are Advanced up to $15 per million output tokens and Frontier above that or when the price is unknown (a model with no capabilities set counts as Light up to $4). Local models and your chats cost nothing per call. Edit capabilities or prices to move a model."),
    h("div", { class: "row" }, pick), out);
  fill();
}

// where the money goes, and what a month would cost: the same price table the budget uses
async function costs(body) {
  const r = await api().get("/api/costs?days=30");
  const S = ctx.S.settings || {};
  const pace = r.pace;
  const over = pace.monthly_at_this_pace > pace.monthly_cap;
  const tiers = r.tiers.filter((t) => t.calls);
  const maxUsd = Math.max(0.000001, ...r.models.map((m) => m.usd));
  const head = h("div", { class: "stat-grid wide" },
    h("div", { class: "stat" }, h("span", {}, "This month"), h("b", {}, fmt.usd(pace.this_month)), h("em", {}, ` of ${fmt.usd(pace.monthly_cap)}`)),
    h("div", { class: "stat" }, h("span", {}, "Last 7 days"), h("b", {}, fmt.usd(pace.last_7_days))),
    h("div", { class: "stat" }, h("span", {}, "A month at this pace"), h("b", { style: { color: over ? "var(--amber)" : "" } }, fmt.usd(pace.monthly_at_this_pace))),
    h("div", { class: "stat" }, h("span", {}, "Model calls, 30 days"), h("b", {}, fmt.n(r.models.reduce((s2, m) => s2 + m.calls, 0)))));
  const tierBar = h("div", { class: "tierbar" }, tiers.map((t) => h("i", { title: `${TIER_NAME[t.tier]}: ${t.calls} calls, ${fmt.usd(t.usd)}`, style: { flex: `${Math.max(t.share, 0.02)}`, background: TIER_COLOR[t.tier] } })));
  const tierRows = h("div", { class: "tierlegend" }, r.tiers.map((t) => h("div", {}, h("i", { style: { background: TIER_COLOR[t.tier] } }), h("b", {}, TIER_NAME[t.tier]), h("span", {}, `${Math.round(t.share * 100)}% of calls · ${fmt.usd(t.usd)}`), h("small", { class: "note" }, t.label.split(": ")[1] || ""))));
  const byModel = table(r.models, [["model", "Model", (m) => h("span", {}, `${m.provider_id} / ${m.model_id}`, m.fixture ? h("span", { class: "chip", style: { marginLeft: "6px" } }, "test fixture") : null)],
    ["tier", "Tier", (m) => tierChip(m.tier)], ["calls", "Calls", (m) => fmt.n(m.calls), "n"], ["tokens", "Tokens in / out", (m) => `${fmt.n(m.tokens_in)} / ${fmt.n(m.tokens_out)}`, "n"],
    ["usd", "Cost", (m) => h("span", { class: "costcell" }, h("i", { style: { width: `${(m.usd / maxUsd) * 60}px` } }), fmt.usd(m.usd)), "n"]], { empty: "No model calls in the last 30 days." });
  const byTask = table(r.tasks, [["title", "Task", (t) => t.title || t.mode], ["mode", "Mode"], ["calls", "Calls", (t) => t.calls, "n"],
    ["tokens", "Tokens", (t) => fmt.n((t.tokens_in || 0) + (t.tokens_out || 0)), "n"], ["cost_usd", "Cost", (t) => fmt.usd(t.cost_usd), "n"]], { empty: "No tasks yet." });

  // the calculator
  const num = (v, max) => input({ type: "number", min: 0, max, value: v, style: { width: "100px" } });
  const f = { prompts_per_day: num(200, 100000), input_tokens: num(2000, 2000000), output_tokens: num(1000, 500000), calls_per_prompt: num(1, 40) };
  const out = h("div");
  const calc = async () => {
    const body2 = Object.fromEntries(Object.entries(f).map(([k, i]) => [k, Math.max(k === "calls_per_prompt" ? 1 : 0, parseInt(i.value || "0"))]));
    const e = await api().post("/api/costs/estimate", body2);
    const top = Math.max(0.01, ...e.models.map((m) => m.monthly));
    mount(out, h("p", { class: "note" }, `${fmt.n(e.calls_per_month)} calls and ${fmt.n(e.tokens_per_month)} tokens a month. ${e.note}`),
      table(e.models, [["model", "Model", (m) => h("span", {}, `${m.label} · ${m.model_id}`, m.connected ? h("span", { class: "chip", style: { marginLeft: "6px", color: "var(--green)" } }, "connected") : null)],
        ["tier", "Tier", (m) => tierChip(m.tier)], ["price", "$ in / out per M", (m) => m.price_source === "none" ? "free" : `${m.input_per_mtok} / ${m.output_per_mtok}`, "n"],
        ["per_call", "Per call", (m) => (m.per_call ? `$${m.per_call.toFixed(5)}` : "$0"), "n"],
        ["monthly", "Per month", (m) => h("span", { class: "costcell" }, h("i", { style: { width: `${(m.monthly / top) * 80}px`, background: m.monthly > (S["budget.monthly_usd"] || 20) ? "var(--amber)" : "" } }), m.monthly ? `$${m.monthly.toFixed(2)}` : "$0"), "n"]]));
  };
  Object.values(f).forEach((i) => { i.onchange = calc; });
  mount(body,
    h("div", { class: "card wide" }, h("h3", {}, "Spending, last 30 days"), h("p", { class: "note" }, r.note), head,
      h("h4", {}, "Calls by tier"), tiers.length ? tierBar : h("p", { class: "empty" }, "No calls yet."), tierRows,
      h("h4", {}, "By model"), byModel, h("h4", {}, "Recent tasks"), byTask,
      h("div", { class: "row", style: { marginTop: "8px" } }, h("button", { class: "btn", onclick: () => ctx.show("settings") }, "Change limits"),
        h("span", { class: "note" }, `When a limit would be crossed, NEXUS switches to your free and local models instead of stopping${S["routing.prefer_free"] ? ", and it already tries them first" : ""}.`))),
    h("div", { class: "card wide" }, h("h3", {}, "Monthly cost calculator"),
      h("p", {}, "Describe how you would use it; every priced model is costed on the same price table the budget uses. Multi-model modes make several calls per prompt: Council makes 7, Debate 7 with two models, Collaborative up to 6."),
      h("div", { class: "form" }, field("Prompts per day", f.prompts_per_day), field("Input tokens per call", f.input_tokens), field("Output tokens per call", f.output_tokens), field("Calls per prompt", f.calls_per_prompt)),
      h("button", { class: "btn primary", onclick: calc }, "Estimate"), out));
  calc();
}

async function params(body) {
  const list = await api().get("/api/param-profiles");
  const editor = h("div");
  const edit = (p) => {
    const v = p ? p.params : {};
    const name = input({ value: p ? p.name : "New profile" });
    const num = (k, step, min, max) => input({ type: "number", step, min, max, value: v[k] ?? "", placeholder: "provider default" });
    const f = { temperature: num("temperature", 0.05, 0, 2), top_p: num("top_p", 0.05, 0, 1), top_k: num("top_k", 1, 1, 500), max_tokens: num("max_tokens", 50, 16, 64000), seed: num("seed", 1, 0, 2 ** 31),
      frequency_penalty: num("frequency_penalty", 0.1, -2, 2), presence_penalty: num("presence_penalty", 0.1, -2, 2) };
    const effort = select([["", "Provider default"], ["low", "Low"], ["medium", "Medium"], ["high", "High"]], v.reasoning_effort || "");
    const isDef = h("input", { type: "checkbox", checked: p && p.is_default ? "" : null });
    const collect = () => {
      const out = {};
      for (const [k, i] of Object.entries(f)) if (i.value !== "") out[k] = k === "max_tokens" || k === "seed" || k === "top_k" ? parseInt(i.value) : parseFloat(i.value);
      if (effort.value) out.reasoning_effort = effort.value;
      return { name: name.value, params: out, routing: p ? p.routing : {}, is_default: isDef.checked };
    };
    mount(editor, h("div", { class: "card" }, h("h3", {}, p ? `Edit ${p.name}` : "New profile"),
      h("div", { class: "form" }, field("Name", name), ...Object.entries(f).map(([k, i]) => field(k.replace("_", " "), i)), field("Reasoning effort", effort), h("label", { class: "tog" }, isDef, "Use by default")),
      h("p", { class: "note" }, "Only parameters a model supports are sent; if a model rejects one, NEXUS drops it once, retries and records which it dropped."),
      h("div", { class: "row" }, h("button", { class: "btn primary", onclick: async () => {
        await guard(() => (p ? api().patch(`/api/param-profiles/${p.profile_id}`, collect()) : api().post("/api/param-profiles", collect())), "Saved"); params(body);
      } }, "Save"),
      p ? h("button", { class: "btn", onclick: async () => { await guard(() => api().post(`/api/param-profiles/${p.profile_id}/duplicate`), "Duplicated"); params(body); } }, "Duplicate") : null,
      p && !p.is_default ? confirm2(h("button", { class: "btn" }, "Delete"), "Sure?", async () => { await guard(() => api().del(`/api/param-profiles/${p.profile_id}`), "Deleted"); params(body); }) : null)));
  };
  mount(body, h("div", { class: "row" }, h("button", { class: "btn", onclick: () => edit(null) }, "New profile")),
    table(list, [["name", "Profile", (p) => h("span", {}, p.name, p.is_default ? h("span", { class: "chip", style: { marginLeft: "6px" } }, "default") : null)],
      ["params", "Parameters", (p) => Object.entries(p.params).map(([k, v]) => `${k} ${v}`).join(" · ") || "provider defaults"]], { onRow: edit }), editor);
}

async function routing(body) {
  const s = await api().get("/api/settings");
  const w = { tier: 0.6, ...s["routing.weights"] };
  const prefs = { ...(s["routing.preferences"] || {}) };
  const provs = (ctx.S.providers || []).filter((p) => p.chat);
  const sliders = Object.keys(w).map((k) => {
    const r = h("input", { type: "range", min: 0, max: 2, step: 0.1, value: w[k] });
    const v = h("span", { class: "num" }, w[k]);
    r.oninput = () => { w[k] = parseFloat(r.value); v.textContent = r.value; };
    return h("label", { class: "f" }, h("span", {}, k, " ", v), r);
  });
  const kinds = ["general", "code", "review", "web", "documents", "planning", "synthesis", "vision", "long_context"];
  const prefSel = kinds.map((k) => { const sel = select([["", "Specification default"], ...provs.map((p) => [p.provider_id, p.label])], (prefs[k] || [])[0] || ""); sel.onchange = () => { prefs[k] = sel.value ? [sel.value] : undefined; }; return field(k.replace("_", " "), sel); });
  const q = input({ placeholder: "Type a request to see how it would be routed", style: { flex: "1" } });
  const out = h("div");
  const preview = async () => {
    if (!q.value.trim()) return;
    const r = await api().post("/api/route", { question: q.value });
    mount(out, h("p", {}, `Classified as `, h("b", {}, r.kind), ` (${r.reasons.join(", ")}). Wants the `, h("b", {}, TIER_NAME[r.tier.want]), ` tier: ${r.tier.reason}.`),
      table(r.ranking, [["provider_id", "Provider"], ["model_id", "Model"], ["score", "Score", (c) => c.score.toFixed(3), "n"],
        ["model_tier", "Tier", (c) => tierChip(c.parts.model_tier)],
        ...["capability", "reliability", "cost", "latency", "preference", "benchmark", "tier"].map((k) => [k, k === "tier" ? "tier fit" : k, (c) => (c.parts[k] ?? 0).toFixed(2), "n"]), ["est", "Est. cost", (c) => fmt.usd(c.parts.est_usd), "n"]],
      { empty: "No usable models. Connect a provider first." }));
  };
  q.onkeydown = (e) => { if (e.key === "Enter") preview(); };

  // your order on top of the scores: a primary and a secondary for all requests, and per kind if you want
  const usable = ctx.S.usable || [];
  const name = (u) => { const p = provs.find((x) => x.provider_id === u.provider_id); return `${p ? p.label : u.provider_id} · ${u.model_id}`; };
  const opts = (none) => [["", none], ...usable.map((u) => [`${u.provider_id}/${u.model_id}`, name(u)])];
  const pins = JSON.parse(JSON.stringify(s["routing.pins"] || {}));
  const pinRow = (k, label) => {
    const cur = pins[k] || {};
    const pri = select(opts(k === "all" ? "Let the scores decide" : "Same as all requests"), cur.primary || "");
    const sec = select(opts(k === "all" ? "Let the scores decide" : "Same as all requests"), cur.secondary || "");
    const set = () => { pins[k] = { primary: pri.value || undefined, secondary: sec.value || undefined }; if (!pri.value && !sec.value) delete pins[k]; };
    pri.onchange = set; sec.onchange = set;
    return h("div", { class: "pin-row" }, h("span", {}, label), field("Primary", pri), field("Secondary", sec));
  };
  const kindLabel = { general: "General", code: "Code", review: "Review", web: "Web and research", documents: "Documents", planning: "Planning", synthesis: "Synthesis", vision: "Images", long_context: "Long context" };
  const priority = h("div", { class: "card" }, h("h3", {}, "Priority"),
    h("p", {}, "Intelligent routing tries your primary first and your secondary if the primary fails or is out of budget, then the best of the rest by score. Leave both on \"Let the scores decide\" for fully automatic routing."),
    pinRow("all", "All requests"),
    h("details", {}, h("summary", {}, "Different picks for a kind of request"), ...kinds.map((k) => pinRow(k, kindLabel[k] || k))),
    h("button", { class: "btn primary", onclick: async () => { await guard(() => api().patch("/api/settings", { "routing.pins": pins }), "Priority saved"); await ctx.refresh(); ctx.command && ctx.command.renderModes(); preview(); } }, "Save priority"));

  // who does what: the model each agent uses
  const agents = await api().get("/api/agents");
  const who = h("div", { class: "card" }, h("h3", {}, "Who does what"),
    h("p", {}, "The model each agent uses when you run it in Agent mode. Routed automatically follows your priority above."),
    ...agents.map((a) => {
      const sel = select([["", "Routed automatically"], ...usable.map((u) => [`${u.provider_id}/${u.model_id}`, name(u)])], a.provider_id ? `${a.provider_id}/${a.model_id}` : "");
      sel.onchange = async () => { const [pid, ...mid] = sel.value.split("/"); await guard(() => api().put(`/api/agents/${a.agent_id}/model`, { provider_id: pid || null, model_id: mid.length ? mid.join("/") : null }), `${a.name} assigned`); ctx.refresh(); };
      return h("div", { class: "pin-row" }, h("span", {}, h("b", {}, a.name), h("br"), h("small", { class: "note" }, a.role || "")), sel);
    }));
  mount(body, priority, who, h("div", { class: "card" }, h("h3", {}, "Weights"), h("p", {}, "Each usable model is scored on these and the best one answers; the next ones are fallbacks. Reliability and latency are measured from your own recent calls."),
    h("div", { class: "form" }, sliders),
    h("h3", { style: { marginTop: "12px" } }, "Preferred provider per kind of request"), h("div", { class: "form" }, prefSel),
    h("button", { class: "btn primary", onclick: async () => { await guard(() => api().patch("/api/settings", { "routing.weights": w, "routing.preferences": Object.fromEntries(Object.entries(prefs).filter(([, v]) => v)) }), "Routing saved"); preview(); } }, "Save routing")),
  h("div", { class: "card" }, h("h3", {}, "Preview"), h("div", { class: "row" }, q, h("button", { class: "btn", onclick: preview }, "Rank models")), out));
}

async function compare(body) {
  const usable = ctx.S.usable || [];
  const boxes = usable.map((u) => { const c = h("input", { type: "checkbox", value: `${u.provider_id}/${u.model_id}` }); return [c, h("label", { class: "tog" }, c, `${u.provider_id} / ${u.model_id}`)]; });
  const prompt = h("textarea", { class: "in", rows: 4, placeholder: "The same prompt goes to every selected model, with the same permitted context." });
  const grid = h("div", { class: "compare" });
  const run = async () => {
    const targets = boxes.filter(([c]) => c.checked).map(([c]) => c.value);
    if (targets.length < 2) return toast("Pick at least two models", true);
    const cols = new Map(targets.map((t) => { const pre = h("pre", { class: "ans" }); const stats = h("div", { class: "note" }, "waiting"); const card = h("div", { class: "card" }, h("b", {}, t), stats, pre); return [t, { card, pre, stats }]; }));
    mount(grid, [...cols.values()].map((c) => c.card));
    const r = await guard(() => api().post("/api/chat", { text: prompt.value, mode: "compare", council: targets, private: true }));
    const off = ctx.S.live.on((m) => {
      if (m.task_id !== r.task_id) return;
      if (m.kind === "delta") { const c = cols.get(m.label); if (c) { c.pre.textContent += m.text; c.stats.textContent = "streaming"; } }
      if (m.kind === "done" && m.extra && m.extra.compare) {
        for (const x of m.extra.compare) {
          const c = cols.get(`${x.provider_id}/${x.model_id}`);
          if (!c) continue;
          c.stats.textContent = x.ok ? `${fmt.ms(x.latency_ms)} total · first token ${fmt.ms(x.ttft_ms)} · ${x.tokens_in}→${x.tokens_out} tokens (${x.tokens_source}) · ${fmt.usd(x.cost_usd)}${x.json_valid ? " · valid JSON" : ""}` : `Failed: ${x.error}`;
          if (x.ok) c.pre.textContent = x.text;
        }
        off();
      }
      if (m.kind === "failed") { toast(m.error, true); off(); }
    });
  };
  mount(body, h("div", { class: "card" }, h("h3", {}, "Compare models"), usable.length < 2 ? h("p", { class: "note warn" }, "Connect at least two models to compare.") : null,
    h("div", { class: "row" }, boxes.map(([, l]) => l)), prompt, h("div", { class: "row", style: { marginTop: "8px" } }, h("button", { class: "btn primary", onclick: run }, "Run side by side"),
      h("span", { class: "note" }, "Runs in a private task: nothing is stored in conversations or captured. Costs count against your budget."))), grid);
}

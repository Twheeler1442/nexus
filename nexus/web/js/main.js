// Boot, global state, the live event stream and workspace routing.
import { api, Live } from "./api.js";
import { Command } from "./command.js";
import { MODES, PRESETS, View } from "./scene.js";
import { $, $$, fmt, h, toast } from "./ui.js";
import { Voice } from "./voice.js";
import { badge, welcome } from "./editions.js";
import { HUD } from "./hud.js";
import { RegionsPane } from "./regions.js";
import { openRouterFinish, RelayDock } from "./relay.js";
import { EDITION, IN_BROWSER, info as runtimeInfo, onRuntime, start as startRuntime } from "./runtime.js";

const S = { state: null, providers: [], usable: [], agents: [], settings: {}, events: [], prefs: {} };
window.NEXUS = S;
const T0 = performance.now();
// The boot sequence is a real log: every line is a step that just finished, with its time since the page opened.
const blog = (msg) => { const l = $("#boot-log"); if (l && msg) { l.append(h("li", {}, h("span", { class: "t" }, `${((performance.now() - T0) / 1000).toFixed(2)} s`), h("span", {}, msg))); while (l.children.length > 11) l.firstChild.remove(); } };
const boot = (p, msg, log = true) => { if (p !== null) $("#boot-bar").style.width = `${Math.round(p * 100)}%`; if (msg) { $("#boot-msg").textContent = msg; if (log) blog(msg); } };

async function refreshState() {
  const st = await api.get("/api/state");
  S.state = st;
  S.providers = st.providers;
  S.usable = st.usable;
  S.agents = st.agents;
  S.settings = st.settings;
  $("#assistant-name").textContent = st.assistant["assistant.name"] || "NEXUS";
  document.title = st.assistant["assistant.name"] || "NEXUS";
  const b = st.budget.daily;
  $("#budget-val").textContent = fmt.usd(b.spent, 3);
  const pct = b.cap ? Math.min(100, (b.spent / b.cap) * 100) : 0;
  const bar = $("#budget-bar");
  bar.style.width = `${pct}%`;
  bar.className = pct > 100 ? "over" : pct > 80 ? "warn" : "";
  $("#meter-budget").title = `Spent today ${fmt.usd(b.spent)} of ${fmt.usd(b.cap)} (estimated from tokens and list prices unless a provider reported the cost)`;
  $("#models-val").textContent = new Set(st.usable.map((u) => u.provider_id)).size ? `${st.usable.length}` : "0";
  $("#review-val").textContent = st.review;
  if (S.hud) S.hud.setState(st);
  $("#meter-review").classList.toggle("has", st.review > 0);
  $("#nav-review").textContent = st.review || "";
  $("#appr-badge").textContent = st.pending_approvals.length || "";
  if (S.view) S.view.network.pendingApprovals = st.pending_approvals.length > 0;
  renderNavStatus();
  return st;
}
S.refresh = refreshState;

function renderNavStatus() {
  const el = $("#nav-status");
  el.replaceChildren(h("h4", {}, "Connections"),
    ...S.providers.filter((p) => p.chat || p.provider_id === "elevenlabs").map((p) => {
      const state = p.status === "connected" ? "connected" : p.status === "error" ? "error" : p.needs_key && !p.has_key ? "not_configured" : "untested";
      const label = { connected: p.enabled ? "on" : "off", error: "error", not_configured: "no key", untested: p.enabled ? "untested" : "off" }[state];
      return h("div", { class: `pstat ${state}`, title: `${p.label}: ${p.role}` }, h("i"), p.label.replace(" (local)", "").replace(" (not a model)", ""), h("span", { class: "k" }, label));
    }));
}

// ---------------------------------------------------------------------------------------------- workspaces
const WS = {
  command: { title: "Command center" }, profile: { title: "Personal profile", mod: "./ws/profile.js" }, memory: { title: "Memory and documents", mod: "./ws/memory.js" },
  research: { title: "Research center", mod: "./ws/research.js" }, lab: { title: "Model laboratory", mod: "./ws/lab.js" }, agents: { title: "Agent studio", mod: "./ws/agents.js" },
  database: { title: "Database studio", mod: "./ws/database.js" }, events: { title: "Events and traces", mod: "./ws/events.js" },
  privacy: { title: "Privacy and data", mod: "./ws/privacy.js" }, settings: { title: "Settings", mod: "./ws/settings.js" },
};
const loaded = {};
async function show(name) {
  for (const b of $$("#nav button")) b.classList.toggle("on", b.dataset.ws === name);
  for (const s of $$(".ws")) s.classList.toggle("on", s.id === `ws-${name}`);
  $("#top-title").textContent = WS[name].title;
  S.view && S.view.setActive(name === "command");
  if (name !== "command") {
    const root = $(`#ws-${name}`);
    try {
      if (!loaded[name]) loaded[name] = await import(WS[name].mod);
      await loaded[name].render(root, ctx);
    } catch (e) { console.error(e); root.replaceChildren(h("div", { class: "ws-body" }, h("p", { class: "note warn" }, `Could not open this workspace: ${e.message}`))); }
  }
  try { localStorage.setItem("nexus-ws", name); } catch { /* storage unavailable */ }
  if (innerWidth <= 820) $("#side").classList.remove("open");
}

const ctx = { api, S, show, toast, refresh: refreshState, get view() { return S.view; }, get command() { return S.command; }, get voice() { return S.voice; } };

// ------------------------------------------------------------------------------------------------- layout
function resizers() {
  const root = document.documentElement;
  try {
    const saved = JSON.parse(localStorage.getItem("nexus-layout") || "{}");
    if (saved.left) root.style.setProperty("--left", `${saved.left}px`);
    if (saved.right) root.style.setProperty("--right", `${saved.right}px`);
  } catch { /* fine */ }
  for (const r of $$(".resizer")) {
    r.addEventListener("pointerdown", (e) => {
      r.setPointerCapture(e.pointerId);
      const side = r.dataset.side;
      const move = (ev) => {
        const v = side === "left" ? Math.max(64, Math.min(320, ev.clientX)) : Math.max(260, Math.min(620, innerWidth - ev.clientX));
        root.style.setProperty(`--${side}`, `${v}px`);
      };
      const up = () => {
        r.removeEventListener("pointermove", move); r.removeEventListener("pointerup", up);
        const cs = getComputedStyle(root);
        const layout = { left: parseInt(cs.getPropertyValue("--left")), right: parseInt(cs.getPropertyValue("--right")) };
        try { localStorage.setItem("nexus-layout", JSON.stringify(layout)); } catch { /* fine */ }
        S.view && S.view.resize();
      };
      r.addEventListener("pointermove", move); r.addEventListener("pointerup", up);
    });
  }
}

function sideTabs() {
  for (const b of $$("#side-tabs button")) b.onclick = () => openTab(b.dataset.tab);
}
export function openTab(tab) {
  for (const b of $$("#side-tabs button")) b.classList.toggle("on", b.dataset.tab === tab);
  for (const p of $$(".pane")) p.classList.toggle("on", p.id === `pane-${tab}`);
  if (innerWidth <= 820) $("#side").classList.add("open");
  if (tab === "regions") { S.regions && S.regions.render(); return; }
  S.command && S.command.renderPane(tab);
}
ctx.openTab = openTab;

function viewBar() {
  const bar = $("#view-bar");
  for (const [m, label] of MODES) {
    const b = h("button", { "data-mode": m, class: m === S.view.mode ? "on" : "" }, label);
    b.onclick = () => S.view.setMode(m);
    bar.append(b);
  }
  S.view.on("mode", (m) => { for (const b of $$("#view-bar button")) b.classList.toggle("on", b.dataset.mode === m); try { localStorage.setItem("nexus-mode", m); } catch { /* fine */ } });
  $("#cam-reset").onclick = () => S.view.resetCamera();
  $("#cam-full").onclick = () => {
    const app = $("#app");
    const on = !app.classList.contains("immersive");
    app.classList.toggle("immersive", on);
    if (on && document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(() => {});
    if (!on && document.fullscreenElement) document.exitFullscreen().catch(() => {});
    $("#cam-full").textContent = on ? "Exit immersive" : "Immersive";
    setTimeout(() => S.view.resize(), 60);
  };
  document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && $("#app").classList.contains("immersive")) $("#cam-full").click(); });
}

// --------------------------------------------------------------------------------------------------- start
async function start() {
  document.documentElement.classList.add(`ed-${EDITION}`);
  $("#conn").before(badge());
  if (IN_BROWSER) {
    boot(0.02, EDITION === "claude" ? "Starting the NEXUS backend inside this claude.ai page" : "Starting the NEXUS backend in this tab, no server involved");
    const off = onRuntime((ev) => {
      if (ev.t === "progress") boot(ev.stall ? null : 0.02 + ev.frac * 0.55, ev.detail, !ev.stall);
      else if (ev.t === "bytes") boot(null, `${ev.label}: ${fmt.bytes(ev.got)}${ev.total ? ` of ${fmt.bytes(ev.total)}` : " downloaded"}`, false);
    });
    try { await startRuntime(); } catch (e) { boot(0.02, `The in-browser backend could not start: ${e.message}`); return; } finally { off(); }
    const s = runtimeInfo.summary;
    blog(`Database: ${s.tables} tables at migration ${s.migration}, ${fmt.n(s.indexed)} items indexed, ${fmt.n(s.facts)} confirmed facts`);
    if (s.vault === "locked") blog("Key vault: locked until you unlock it in the Model lab");
  } else boot(0.05, "Connecting to the local server");
  let st;
  try { st = await refreshState(); } catch (e) {
    boot(0.05, e.status === 401 ? "This page needs the API token. Run `nexus token` and open /?token=<token>." : `Could not reach NEXUS: ${e.message}`);
    return;
  }
  try { S.prefs = { ...(st.settings["ui.prefs"] || {}), ...JSON.parse(localStorage.getItem("nexus-prefs") || "{}") }; } catch { S.prefs = st.settings["ui.prefs"] || {}; }
  const view = new View($("#gl"), $("#labels"));
  S.view = view;
  if (S.prefs.preset && PRESETS[S.prefs.preset]) Object.assign(view.prefs, PRESETS[S.prefs.preset]);
  Object.assign(view.prefs, S.prefs);
  try { view.mode = localStorage.getItem("nexus-mode") || "head"; } catch { /* fine */ }
  try {
    if (!IN_BROWSER) blog(`Connected: NEXUS ${st.version}, ${st.usable.length} usable model${st.usable.length === 1 ? "" : "s"}`);
    await view.init(S.providers, (p, m) => boot((IN_BROWSER ? 0.6 : 0.1) + p * (IN_BROWSER ? 0.35 : 0.8), m));
    blog(`Hologram ready: ${view.detail === "high" ? "high-detail" : "standard"} brain, ${view.composer ? "bloom on" : "bloom off"}, ${view.qualityLevel()} quality`);
  } catch (e) {
    console.error(e);
    toast(`3D view unavailable (${e.message}). Everything else works; the simplified view is on.`, true);
    $("#stage").classList.add("no-gl");
  }
  S.voice = new Voice(ctx);
  S.command = new Command(ctx);
  viewBar();
  sideTabs();
  resizers();
  for (const b of $$("#nav button")) b.onclick = () => show(b.dataset.ws);
  $("#brand").onclick = () => show("command");
  $("#side-toggle").onclick = () => $("#side").classList.toggle("open");
  $("#meter-review").onclick = () => { show("profile"); setTimeout(() => window.dispatchEvent(new CustomEvent("nexus:review")), 50); };
  $("#meter-budget").onclick = () => { show("command"); openTab("budget"); };
  view.on("pick", (p) => { S.command.inspect(p); openTab("node"); });
  view.on("needGraph", () => S.command.loadGraph());
  view.on("quality", (q) => toast(`Graphics quality lowered to ${q} to keep the interface responsive.`));
  const live = new Live();
  S.live = live;
  live.onstatus = (s) => {
    const c = $("#conn");
    c.className = `conn ${s === "live" ? "live" : s === "down" ? "down" : ""}`;
    c.lastElementChild.textContent = s === "live" ? "Live" : s === "down" ? "Reconnecting" : "Connecting";
    if (s === "down") S.voice.setState("disconnected");
  };
  live.on((m) => S.command.onMessage(m));
  if (S.view && S.view.renderer) { S.hud = new HUD($("#stage"), S); S.hud.setState(st); live.on((m) => S.hud.onMessage(m)); }
  S.relays = new RelayDock(ctx);
  S.regions = new RegionsPane(S);
  live.on((m) => S.regions.onMessage(m));
  live.on((m) => { if (m.kind === "relay" || m.kind === "relay_done") S.relays.onMessage(m); });
  const orCode = new URLSearchParams(location.search).get("code");
  if (orCode) {
    history.replaceState(null, "", location.pathname);
    openRouterFinish(api, orCode).then((r) => { toast(r.ok ? "OpenRouter connected: its models, including the free ones, are now usable" : `OpenRouter: ${r.error}`, !r.ok); refreshState(); }, (e) => toast(`OpenRouter: ${e.message}`, true));
  }
  live.connect();
  setInterval(() => refreshState().catch(() => {}), 20000);
  $("#app").classList.remove("booting");
  let ws = "command";
  try { ws = localStorage.getItem("nexus-ws") || "command"; } catch { /* fine */ }
  show(WS[ws] ? ws : "command");
  const fixtureOn = async () => { await api.patch("/api/providers/fixture", { enabled: true }); await api.post("/api/providers/fixture/test"); await refreshState(); toast("Test fixture on. Its answers are labelled and its dots are hollow."); };
  if (IN_BROWSER) welcome(fixtureOn, () => show("lab"));
  if (!S.usable.length && !IN_BROWSER) toast("No model is connected yet. Open the Model lab to add a key, or enable the labelled test fixture.");
}

start();

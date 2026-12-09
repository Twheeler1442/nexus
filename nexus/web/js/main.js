// Boot, global state, the live event stream and workspace routing.
import { api, Live } from "./api.js";
import { Command } from "./command.js";
import { MODES, PRESETS, View } from "./scene.js";
import { $, $$, fmt, h, toast } from "./ui.js";
import { Voice } from "./voice.js";

const S = { state: null, providers: [], usable: [], agents: [], settings: {}, events: [], prefs: {} };
window.NEXUS = S;
const boot = (p, msg) => { $("#boot-bar").style.width = `${Math.round(p * 100)}%`; if (msg) $("#boot-msg").textContent = msg; };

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
  boot(0.05, "Connecting to the local server");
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
    await view.init(S.providers, (p, m) => boot(0.1 + p * 0.8, m));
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
  live.connect();
  setInterval(() => refreshState().catch(() => {}), 20000);
  $("#app").classList.remove("booting");
  let ws = "command";
  try { ws = localStorage.getItem("nexus-ws") || "command"; } catch { /* fine */ }
  show(WS[ws] ? ws : "command");
  if (!S.usable.length) toast("No model is connected yet. Open the Model lab to add a key, or enable the labelled test fixture.");
}

start();

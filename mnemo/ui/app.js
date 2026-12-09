import { Hologram } from "./face.js";

const $ = (s) => document.querySelector(s);
const STAGES = [
  ["perceive", "Perceive"], ["remember", "Remember"], ["revise", "Revise"], ["learn", "Learn"],
  ["recall", "Recall"], ["anticipate", "Anticipate"], ["verify", "Verify"], ["choose", "Choose"],
];
const GROUPS = [
  ["like", "Things you love", "var(--ice)", ["like", "hobby"]],
  ["dislike", "Things you can't stand", "var(--rose)", ["dislike"]],
  ["pain", "What wears on you", "var(--amber)", ["pain"]],
  ["goal", "Goals", "var(--violet)", ["goal"]],
  ["person", "People and pets", "var(--mint)", ["person"]],
  ["attribute", "About you", "#c9d6ea", ["attribute"]],
];
const LEARNER_NAMES = { preferences: "What you like", habits: "Your rhythm", reply_taste: "How you like replies" };
const LEARNER_NOTES = {
  preferences: "Predicts whether you'll like things you never mentioned. Fast episodic recall plus a growing network.",
  habits: "Predicts what kind of message comes next from the clock and the conversation.",
  reply_taste: "A personal reward model. Ranks candidate replies by how likely you are to approve.",
};
const ATTR = { "lives in": "lives in", works: "works as", "is a": "is a", from: "from", birthday: "birthday" };

const face = new Hologram($("#face"));
let state = null, lastTrace = null, seen = new Set(), busy = false, speakOn = false;

// ---------------------------------------------------------------- orbit of pipeline stages
const orbit = $("#orbit");
const C = 300, R = 262;
const angle = (i) => (-210 + (i * 240) / (STAGES.length - 1)) * (Math.PI / 180);
const pos = (i, r = R) => [C + r * Math.cos(angle(i)), C + r * Math.sin(angle(i))];
function buildOrbit() {
  const a0 = angle(0), a1 = angle(STAGES.length - 1);
  const [x0, y0] = [C + R * Math.cos(a0), C + R * Math.sin(a0)], [x1, y1] = [C + R * Math.cos(a1), C + R * Math.sin(a1)];
  let html = `<circle class="ticks" cx="${C}" cy="${C}" r="${R + 16}"/><path class="track" d="M ${x0} ${y0} A ${R} ${R} 0 1 1 ${x1} ${y1}"/>`;
  STAGES.forEach(([key, label], i) => {
    const [x, y] = pos(i);
    const [tx, ty] = pos(i, R + 30);
    const anchor = Math.abs(tx - C) < 40 ? "middle" : tx < C ? "end" : "start";
    html += `<g class="node" data-stage="${key}" role="button" tabindex="0" aria-label="${label}">
      <circle cx="${x}" cy="${y}" r="7"/><text x="${tx}" y="${ty + 4}" text-anchor="${anchor}">${label}</text></g>`;
  });
  html += `<circle class="spark" r="4" cx="${x0}" cy="${y0}" opacity="0"/>`;
  orbit.innerHTML = html;
  orbit.querySelectorAll(".node").forEach((n) => {
    const open = () => showDetail(n.dataset.stage);
    n.addEventListener("click", open);
    n.addEventListener("keydown", (e) => (e.key === "Enter" || e.key === " ") && open());
  });
}
buildOrbit();

function lightStage(key, done = false) {
  orbit.querySelectorAll(".node").forEach((n) => {
    if (n.dataset.stage === key) { n.classList.add(done ? "done" : "lit"); if (done) n.classList.remove("lit"); }
  });
  const i = STAGES.findIndex(([k]) => k === key);
  if (i >= 0) {
    const [x, y] = pos(i);
    const s = orbit.querySelector(".spark");
    s.setAttribute("cx", x); s.setAttribute("cy", y); s.setAttribute("opacity", 1);
  }
}
function clearOrbit() {
  orbit.querySelectorAll(".node").forEach((n) => n.classList.remove("lit", "done"));
  orbit.querySelector(".spark").setAttribute("opacity", 0);
}

function showDetail(stage) {
  const box = $("#detail");
  if (!lastTrace) return;
  const steps = lastTrace.filter((s) => s.stage === stage);
  if (!steps.length) { box.hidden = true; return; }
  const strip = (o) => Object.fromEntries(Object.entries(o).filter(([k]) => !["stage", "ms"].includes(k)));
  box.hidden = false;
  box.innerHTML = `<pre>${esc(JSON.stringify(steps.map(strip), null, 1).slice(0, 4000))}</pre>`;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function playTrace(trace) {
  lastTrace = trace;
  clearOrbit();
  const quick = matchMedia("(prefers-reduced-motion: reduce)").matches;
  for (const step of trace) {
    lightStage(step.stage);
    $("#caption").innerHTML = `<b>${esc(cap(step.stage))}</b> &nbsp;${esc(step.summary)}`;
    if (step.stage === "learn" && step.growth && step.growth.some((g) => ["spawn", "widen", "new_class"].includes(g.event))) {
      face.flash("growth", 1800); document.body.dataset.state = "growth";
    }
    if (step.stage === "revise" && step.actions && step.actions.some((a) => ["supersede", "retract", "contest"].includes(a.action))) {
      face.flash("correction", 1800); document.body.dataset.state = "correction";
    }
    await sleep(quick ? 60 : 420);
    lightStage(step.stage, true);
  }
}

// ---------------------------------------------------------------- conversation
function addTurn(role, text, replyId) {
  const div = document.createElement("div");
  div.className = `turn ${role}`;
  div.textContent = role === "ai" ? "" : text;
  $("#log").append(div);
  if (role === "ai") {
    const rate = document.createElement("span");
    rate.className = "rate";
    rate.innerHTML = `<button aria-label="Good reply" aria-pressed="false">👍</button><button aria-label="Bad reply" aria-pressed="false">👎</button>`;
    rate.querySelectorAll("button").forEach((b, i) => b.addEventListener("click", () => rateReply(replyId, i === 0 ? 1 : -1, rate, b)));
    typeOut(div, text, () => div.append(rate));
  }
  $("#log").scrollTop = $("#log").scrollHeight;
  return div;
}
function typeOut(el, text, done) {
  const quick = matchMedia("(prefers-reduced-motion: reduce)").matches;
  face.talk(Math.min(8, 0.9 + text.length * 0.045));
  if (speakOn && "speechSynthesis" in window) {
    const u = new SpeechSynthesisUtterance(text);
    u.rate = 1.02; u.pitch = 0.9;
    u.onstart = () => face.talk(Math.min(12, text.length * 0.07));
    speechSynthesis.cancel(); speechSynthesis.speak(u);
  }
  if (quick) { el.textContent = text; done(); return; }
  let i = 0;
  const tick = () => {
    i += 2;
    el.textContent = text.slice(0, i);
    $("#log").scrollTop = $("#log").scrollHeight;
    if (i < text.length) setTimeout(tick, 16); else done();
  };
  tick();
}

async function rateReply(id, value, box, btn) {
  box.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", "false"));
  btn.setAttribute("aria-pressed", "true");
  const r = await api("/api/feedback", { reply_id: id, value });
  if (value > 0) { face.flash("happy", 900); }
  const meta = document.createElement("span");
  meta.className = "meta";
  meta.textContent = `I predicted ${Math.round(r.predicted * 100)}% approval. Learned.`;
  box.parentElement.append(meta);
  render(r.state);
}

async function send(text) {
  if (busy || !text.trim()) return;
  busy = true;
  addTurn("me", text);
  $("#msg").value = ""; $("#ghost").innerHTML = "";
  face.setState("thinking"); document.body.dataset.state = "thinking";
  $("#detail").hidden = true;
  try {
    const r = await api("/api/chat", { text });
    await playTrace(r.trace);
    const sent = r.trace.find((s) => s.stage === "perceive");
    const mood = sent && sent.sentiment > 0.4 ? "happy" : "idle";
    if (document.body.dataset.state === "thinking") document.body.dataset.state = mood;
    face.setState(face.state === "thinking" ? mood : face.state);
    setTimeout(() => { document.body.dataset.state = "idle"; face.setState("idle"); }, 2600);
    addTurn("ai", r.reply, r.reply_id);
    render(r.state);
    const recall = r.trace.find((s) => s.stage === "recall");
    renderRecalled(recall ? recall.memories : []);
  } catch (e) {
    addTurn("ai-error", "I couldn't reach my brain. Is the server still running? " + e.message);
    face.setState("idle"); document.body.dataset.state = "idle";
  }
  busy = false;
}

// with MNEMO_TOKEN set, the server prints a link ending in #token=...; keep it for this tab only
const TOKEN = (() => {
  const m = location.hash.match(/token=([^&]+)/);
  try {
    if (m) { sessionStorage.setItem("mnemo-token", decodeURIComponent(m[1])); history.replaceState(null, "", location.pathname); }
    return sessionStorage.getItem("mnemo-token") || "";
  } catch { return m ? decodeURIComponent(m[1]) : ""; }
})();

async function api(path, body) {
  const headers = TOKEN ? { authorization: `Bearer ${TOKEN}` } : {};
  if (body) headers["content-type"] = "application/json";
  const r = await fetch(path, body ? { method: "POST", headers, body: JSON.stringify(body) } : { headers });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

// ---------------------------------------------------------------- panels
function render(s) {
  state = s;
  count("#v-msgs", s.messages);
  count("#v-beliefs", s.counts.beliefs);
  count("#v-params", s.params);
  $("#v-llm").textContent = s.llm.on ? "this machine + Claude" : "this machine";
  renderProfile(s.profile);
  renderRevisions(s.revisions);
  renderTopics(s.topics);
  renderActivity(s.activity);
  renderFingerprint(s.style);
  renderLearners(s);
  renderGrowth(s.events);
  renderRanker(s.ranker);
}

function count(sel, v) {
  const el = $(sel), from = +el.dataset.v || 0, to = v || 0;
  el.dataset.v = to;
  if (from === to) { el.textContent = to.toLocaleString(); return; }
  const t0 = performance.now();
  const step = (t) => {
    const k = Math.min(1, (t - t0) / 900);
    el.textContent = Math.round(from + (to - from) * (1 - Math.pow(1 - k, 3))).toLocaleString();
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function renderProfile(p) {
  const out = [];
  for (const [key, title, color, kinds] of GROUPS) {
    const items = kinds.flatMap((k) => p[k] || []).slice(0, 14);
    if (!items.length) continue;
    const chips = items.map((f) => {
      const fresh = seen.size && !seen.has(f.id) ? " fresh" : "";
      const label = key === "person" ? `${cap(f.obj)} <small>${esc(f.detail)}</small>`
        : key === "attribute" ? `<small>${esc(ATTR[f.detail] || f.detail)}</small> ${esc(f.obj)}` : esc(f.obj);
      const tip = `${Math.round(f.confidence * 100)}% sure, mentioned ${f.mentions} time${f.mentions > 1 ? "s" : ""}${f.status === "contested" ? ", contested" : ""}`;
      return `<span class="chip${f.status === "contested" ? " contested" : ""}${fresh}" style="--c:${color};--conf:${f.confidence.toFixed(2)}" title="${tip}">${label}${f.status === "contested" ? " <small>?</small>" : ""}</span>`;
    }).join("");
    out.push(`<div class="group"><h4><i style="background:${color}"></i>${title}</h4><div class="chips">${chips}</div></div>`);
  }
  Object.values(p).flat().forEach((f) => seen.add(f.id));
  if (!seen.size) seen.add(-1);
  $("#profile").innerHTML = out.join("") || `<p class="empty">Nothing yet. Tell me what you love, what drives you crazy, who's in your life.</p>`;
}

function renderRevisions(rows) {
  $("#revisions").innerHTML = rows.length ? rows.slice(0, 6).map((r) => {
    const last = r.history[r.history.length - 1] || {};
    return `<li><b>${esc(r.obj)}</b>: no longer ${r.kind === "dislike" ? "disliked" : r.kind === "pain" ? "a pain point" : "liked"}. ${esc(last.why || "")}</li>`;
  }).join("") : `<li class="empty">Nothing corrected yet. Tell me when I get something wrong.</li>`;
}

function renderTopics(topics) {
  const max = Math.max(1, ...topics.map((t) => t.count));
  $("#topics").innerHTML = topics.slice(0, 7).map((t) =>
    `<li><span>${esc(t.label)}</span><span>${t.count}</span><span class="bar-fill" style="width:${(100 * t.count) / max}%"></span></li>`).join("")
    || `<li class="empty">Topics form as we talk.</li>`;
}

function renderActivity(grid) {
  const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const max = Math.max(1, ...grid.flat());
  $("#activity").innerHTML = grid.map((row, d) => `<span>${days[d]}</span>` +
    row.map((v, h) => `<span class="cell" style="--a:${(0.06 + (0.9 * v) / max).toFixed(2)}" title="${days[d]} ${h}:00, ${v} message${v === 1 ? "" : "s"}"></span>`).join("")).join("");
}

function renderFingerprint(style) {
  const f = style && style.fingerprint;
  if (!f || !Object.keys(f).length) { $("#fingerprint").innerHTML = `<p class="empty">I learn your voice from your messages.</p>`; return; }
  const tone = f.formality > 0.03 ? "formal" : f.slang > 0.04 ? "casual, with slang" : "plain";
  $("#fingerprint").innerHTML = `<p>About ${f.avg_words} words a message, ${tone}${f.lowercase > 0.6 ? ", mostly lowercase" : ""}${f.emoji_per_msg > 0.2 ? ", with emoji" : ""}.
    My model of your writing knows ${style.vocab.toLocaleString()} of your words.</p>
    <div class="words">${(f.signature_words || []).map((w) => `<span>${esc(w)}</span>`).join("")}</div>`;
}

function spark(curve, key, w = 300, h = 36, logscale = false) {
  if (!curve || curve.length < 2) return `<text x="0" y="24">learning curve appears after a few examples</text>`;
  const vals = curve.map((c) => (logscale ? Math.log(Math.max(c[key], 1)) : c[key]));
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const pts = vals.map((v, i) => [(i / (vals.length - 1)) * w, 4 + (1 - (v - lo) / span) * (h - 8)]);
  const d = "M" + pts.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" L");
  return `<g class="curve"><path class="area" d="${d} L${w},${h} L0,${h} Z"/><path d="${d}"/></g>`;
}

function expertsSvg(net, w = 300, h = 64) {
  // each expert is a block of its hidden units; links fan in from the input and out to the prediction,
  // brightness is how much of the last input the gate routed to it; a dashed slot is room to grow
  const ex = net.experts, routing = net.routing || [], ROWS = 5;
  const cols = ex.map((e) => Math.ceil(e.width / ROWS));
  const room = w - 64, gap = 12;
  const pitch = Math.min(6, (room - gap * ex.length) / Math.max(1, cols.reduce((a, b) => a + b, 0) + 4));
  const blockW = cols.map((c) => c * pitch), ghostW = 3 * pitch;
  const total = blockW.reduce((a, b) => a + b, 0) + ghostW + gap * ex.length;
  let x = (w - total) / 2;
  const mid = h / 2, top = mid - ((ROWS - 1) * pitch) / 2;
  let links = "", blocks = "";
  ex.forEach((e, i) => {
    const r = Math.min(1, (routing[i] || 0) * 1.1), x0 = x, x1 = x + blockW[i] - pitch;
    links += `<path d="M14 ${mid} C ${(14 + x0) / 2} ${mid}, ${(14 + x0) / 2} ${mid}, ${x0 - 3} ${mid}" style="--r:${r.toFixed(2)}"/>`;
    links += `<path d="M${x1 + 3} ${mid} C ${(x1 + w - 14) / 2} ${mid}, ${(x1 + w - 14) / 2} ${mid}, ${w - 14} ${mid}" style="--r:${r.toFixed(2)}"/>`;
    let dots = "";
    for (let u = 0; u < e.width; u++) {
      const cx = x0 + Math.floor(u / ROWS) * pitch, cy = top + (u % ROWS) * pitch;
      dots += `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${(pitch * 0.32).toFixed(2)}"/>`;
    }
    const young = i > 0 && e.mass < 30;
    blocks += `<g class="expert${young ? " born" : ""}" style="--r:${(0.25 + 0.75 * r).toFixed(2)}"><title>Expert ${i + 1}: ${e.width} hidden units, took ${Math.round((routing[i] || 0) * 100)}% of the last input</title>` +
      `<rect x="${(x0 - pitch * 0.9).toFixed(1)}" y="${(top - pitch * 0.9).toFixed(1)}" width="${(blockW[i] + pitch * 0.8).toFixed(1)}" height="${((ROWS - 1) * pitch + pitch * 1.8).toFixed(1)}" rx="3"/>${dots}</g>`;
    x += blockW[i] + gap;
  });
  const gx = x - pitch * 0.9, gy = top - pitch * 0.9;
  blocks += `<rect class="slot" x="${gx.toFixed(1)}" y="${gy.toFixed(1)}" width="${(ghostW + pitch * 0.8).toFixed(1)}" height="${((ROWS - 1) * pitch + pitch * 1.8).toFixed(1)}" rx="3"><title>Room for a new expert when inputs stop fitting the ones it has</title></rect>`;
  const io = (cx, label) => `<g class="io"><circle cx="${cx}" cy="${mid}" r="4"/><text x="${cx}" y="${mid + 16}">${label}</text></g>`;
  return `<g class="experts">${links}${blocks}${io(10, "in")}${io(w - 10, "out")}</g>`;
}

function renderLearners(s) {
  const blocks = s.learners.map((L) => `
    <div class="learner">
      <header><b>${LEARNER_NAMES[L.name] || L.name}</b><span>${L.params.toLocaleString()} parameters</span></header>
      <p>${LEARNER_NOTES[L.name] || ""} ${L.experts} expert${L.experts > 1 ? "s" : ""} (${L.widths.join(", ")} units), ${L.steps} examples learned.</p>
      <svg class="net" viewBox="0 0 300 64" aria-label="Experts and how the last input was routed">${expertsSvg(L.net)}</svg>
      <svg viewBox="0 0 300 40" aria-label="Error on each new example before learning it, falling as it learns">${spark(L.curve, "loss")}</svg>
    </div>`);
  if (s.style) {
    blocks.push(`<div class="learner"><header><b>Your voice</b><span>${s.style.params.toLocaleString()} parameters</span></header>
      <p>A language model of how you write. Its vocabulary grows with yours (${s.style.vocab.toLocaleString()} words). Surprise at each new message, falling:</p>
      <svg viewBox="0 0 300 40">${spark(s.style.curve, "ppl", 300, 36, true)}</svg></div>`);
  }
  $("#learners").innerHTML = blocks.join("");
}

function renderGrowth(events) {
  const pretty = (e) => {
    const who = LEARNER_NAMES[e.learner] || e.learner || "";
    if (e.event === "spawn") return `<b>New expert</b> in ${who}: inputs unlike anything it had seen (${e.params.toLocaleString()} parameters now).`;
    if (e.event === "widen") return `<b>Widened</b> an expert in ${who} to ${e.width} units after learning stalled.`;
    if (e.event === "drift") return `<b>Drift detected</b> in ${who}: you changed, so it is learning faster for a while.`;
    if (e.event === "new_class") return `<b>New output</b> in ${who}.`;
    return null;
  };
  const rows = events.filter((e) => e.type === "growth" || e.type === "drift").map(pretty).filter(Boolean).slice(0, 8);
  const sleeps = events.filter((e) => e.type === "sleep").length;
  $("#growth").innerHTML = rows.map((r) => `<li>${r}</li>`).join("") || `<li class="empty">Networks grow when you bring something new.</li>`;
  if (sleeps) $("#growth").insertAdjacentHTML("beforeend", `<li>Slept ${sleeps} time${sleeps > 1 ? "s" : ""} recently: rehearsed, consolidated and recalibrated.</li>`);
}

function renderRecalled(mems) {
  $("#recalled").innerHTML = mems && mems.length ? mems.slice(0, 5).map((m) =>
    `<li><span>${esc(m.text)}</span><span>${Math.round(m.score * 100)}%</span></li>`).join("") : `<li class="empty">Nothing yet.</li>`;
}

function renderRanker(r) {
  const names = { similarity: "Meaning", keywords: "Shared words", recency: "Recent", importance: "Emotional weight", reuse: "Recalled before", has_fact: "Holds a fact", same_topic: "Same topic" };
  const max = Math.max(...Object.values(r.weights).map(Math.abs), 1);
  $("#ranker").innerHTML = Object.entries(r.weights).map(([k, v]) =>
    `<span>${names[k] || k}</span><span class="w${v < 0 ? " neg" : ""}" style="width:${(100 * Math.abs(v)) / max}%"></span><span>${v.toFixed(2)}</span>`).join("")
    + `<span></span><span class="empty" style="grid-column: 2 / 4">${r.updates} lessons from your ratings</span>`;
}

// ---------------------------------------------------------------- composer: ghost text in your own voice
let ghostT;
$("#msg").addEventListener("input", () => {
  clearTimeout(ghostT);
  $("#ghost").innerHTML = "";
  const v = $("#msg").value;
  if (v.length < 3 || v.endsWith("  ")) return;
  ghostT = setTimeout(async () => {
    try {
      const r = await api(`/api/complete?prefix=${encodeURIComponent(v)}`);
      if ($("#msg").value === v && r.completion) $("#ghost").innerHTML = `<span class="typed">${esc(v)}</span>${esc(r.completion)}`;
    } catch { /* completion is optional */ }
  }, 260);
});
$("#msg").addEventListener("keydown", (e) => {
  const g = $("#ghost").textContent;
  if (e.key === "Tab" && g.length > $("#msg").value.length) {
    e.preventDefault();
    $("#msg").value = g;
    $("#ghost").innerHTML = "";
  }
});
$("#composer").addEventListener("submit", (e) => { e.preventDefault(); send($("#msg").value); });
$("#voice").addEventListener("click", () => {
  speakOn = !speakOn;
  $("#voice").setAttribute("aria-pressed", String(speakOn));
  $("#voice").textContent = speakOn ? "🔊" : "🔈";
});
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
if (SR) {
  $("#mic").hidden = false;
  $("#mic").addEventListener("click", () => {
    const rec = new SR();
    rec.lang = "en-US"; rec.interimResults = false;
    face.setState("thinking");
    rec.onresult = (e) => { face.setState("idle"); send(e.results[0][0].transcript); };
    rec.onerror = rec.onend = () => face.setState("idle");
    rec.start();
  });
}

// ---------------------------------------------------------------- brain actions
$("#sleep").addEventListener("click", async () => {
  face.setState("thinking"); document.body.dataset.state = "thinking";
  $("#caption").innerHTML = "<b>Sleep</b> &nbsp;rehearsing memories, anchoring weights, recalibrating confidence";
  const r = await api("/api/sleep", {});
  render(r.state);
  const n = r.result.consolidated.length;
  $("#caption").innerHTML = `<b>Sleep</b> &nbsp;consolidated ${n} network${n === 1 ? "" : "s"}, merged ${r.result.topics_merged.length} topics and ${r.result.beliefs_merged} duplicate beliefs`;
  face.setState("idle"); document.body.dataset.state = "idle";
});
$("#forget").addEventListener("submit", async (e) => {
  e.preventDefault();
  const phrase = $("#forget-phrase").value.trim();
  if (phrase.length < 2) return;
  face.flash("correction", 1500);
  const r = await api("/api/forget", { phrase });
  $("#forget-phrase").value = "";
  $("#caption").innerHTML = `<b>Forget</b> &nbsp;erased ${r.result.facts.length} belief(s) and ${r.result.episodes} memory(ies), then retrained every network without them`;
  render(r.state);
});
let armed;
$("#reset").addEventListener("click", async () => {
  const b = $("#reset");
  if (!b.classList.contains("armed")) {
    b.classList.add("armed"); b.textContent = "Click again to erase everything";
    armed = setTimeout(() => { b.classList.remove("armed"); b.textContent = "Start over"; }, 3000);
    return;
  }
  clearTimeout(armed);
  b.classList.remove("armed"); b.textContent = "Start over";
  render(await api("/api/reset", {}));
  $("#log").innerHTML = ""; seen = new Set();
  $("#caption").textContent = "";
});

// ---------------------------------------------------------------- small screens: tabs
function showTab(name) {
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-current", String(b.dataset.tab === name)));
  ["you", "stage", "brain"].forEach((t) => $(`#panel-${t}`).classList.toggle("shown", t === name));
  face.resize();
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
showTab("stage");

function esc(s) { return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function cap(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }

api("/api/state").then((s) => {
  render(s);
  $("#caption").innerHTML = s.messages ? `<b>Ready</b> &nbsp;${s.messages.toLocaleString()} messages learned so far` : "<b>Ready</b> &nbsp;Everything I learn about you stays on this machine.";
}).catch(() => { $("#caption").textContent = "Start the server with: python -m mnemo serve"; });

// MNEMO, the raise-your-own-bot interface. Runs the brain in this browser (brain.js) and saves it with store.js, or,
// when served by `python -m mnemo serve`, talks to the Python brain over the same set of calls.
import { Encoder, Brain, IMPORT_PROMPT } from "./brain.js";
import { openStore } from "./store.js";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
const fmtN = (n) => Math.round(n).toLocaleString();
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const ago = (ts) => { const d = Date.now() / 1000 - ts; return d < 3600 ? "just now" : d < 86400 ? `${Math.floor(d / 3600)} h ago` : d < 172800 ? "yesterday" : new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" }); };
let toastT;
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("show"), 3200); }

// ---------------------------------------------------------------- backends
async function fetchJSON(url, onBytes) {
  const r = await fetch(url); if (!r.ok) throw new Error(`${url}: ${r.status}`);
  if (!onBytes || !r.body) return r.json();
  const reader = r.body.getReader(), parts = []; let n = 0;
  for (;;) { const { done, value } = await reader.read(); if (done) break; parts.push(value); n += value.length; onBytes(n); }
  return JSON.parse(new TextDecoder().decode(await new Blob(parts).arrayBuffer()));
}
const capability = async (name, ms = 8000) => (window.claude && typeof window.claude.use === "function" ? Promise.race([window.claude.use(name).catch(() => null), wait(ms).then(() => null)]) : null);

async function localBackend(progress) {
  const [pack, items, stages] = await Promise.all([fetchJSON("data/words.json", (n) => progress(n / 1.6e6)), fetchJSON("data/items.json"), fetchJSON("data/stages.json")]);
  progress(1, "Finding where your bot lives");
  const enc = new Encoder(pack), data = { items, stages }, store = await openStore();
  let brain = null;
  try { const t = await store.load(); if (t) brain = Brain.fromTables(t, enc, data); } catch (e) { console.warn(e); toast("Couldn't read the saved bot: " + e.message); }
  const [sample, downloads] = await Promise.all([capability("sample", 4000), capability("downloads", 4000)]);
  let sinceSave = 0, useClaude = false;
  try { useClaude = localStorage.getItem("mnemo-claude") === "1"; } catch { /* no storage */ }
  const persist = async (force = false) => {
    if (!brain) return;
    sinceSave++;
    const ops = brain.drain({ learners: force || sinceSave >= 5 });
    if (ops.some((o) => o.table === "learners")) sinceSave = 0;
    try { await store.apply(ops); if (force && store.flush) await store.flush(); } catch (e) { toast("Saving failed: " + (e.message || e)); }
  };
  addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") persist(true); });
  const phrase = async (ctx) => { const r = await sample.json(`${ctx.system}\n\n${ctx.user}`, { modelTier: "quick", cache: false }); return Array.isArray(r?.replies) ? r.replies : []; };
  const snap = () => (brain ? brain.snapshot() : { name: "" });
  const after = async (out, force) => { await persist(force); return { ...out, state: snap() }; };
  return {
    kind: "local", store, sample, downloads,
    get claudeOn() { return useClaude && !!sample; }, setClaude(v) { useClaude = v; try { localStorage.setItem("mnemo-claude", v ? "1" : "0"); } catch { /* fine */ } },
    async snapshot() { return snap(); },
    async hatch(name) { brain = new Brain(enc, data, { seed: Math.floor(Math.random() * 1e9) }); brain.hatch(name); await persist(true); return snap(); },
    async rename(name) { brain.name = String(name).trim().slice(0, 24) || brain.name; brain.touch(); return after({}, true); },
    async chat(text) { const o = await brain.chat(text, { phrase: useClaude && sample ? phrase : null }); return after(o, !!o.stageUp); },
    async feedback(id, value) { return after(brain.feedback(id, value)); },
    async reply(id) { return brain.replyInfo(id); },
    async next() { const item = brain.nextItem(); return { item, category: brain.cat.get(item) || "" }; },
    async guess(item) { return { ...brain.guess(item), category: brain.cat.get(item) || "" }; },
    async teach(item, v) { return after(brain.teach(item, v)); },
    async belief(id) { return brain.beliefDetail(id); },
    async correct(id) { return after(brain.correctBelief(id), true); },
    async forget(phrase) { return after(brain.forget(phrase), true); },
    async complete(prefix) { return brain ? brain.complete(prefix) : ""; },
    async table(name, q, page) { return brain.table(name, { q, page }); },
    async graph() { return brain.graphView(); },
    async preview(text, name) { return brain.previewImport(text, name); },
    async commit(facts, source) { return after(brain.commitImport(facts, source), true); },
    async claudeRead(text) {
      const r = await sample.json(`Extract facts about the person from this text another assistant wrote about them. Return JSON {"facts":[{"kind":"like|dislike|hobby|pain|goal|person|attribute","obj":"short lowercase phrase","detail":"for person: relation such as sister or dog; for attribute: one of lives in, from, works as, works at, is a, birthday","sentence":"the fact as a first-person sentence"}]}. Only facts the text states. No commentary.\n\nTEXT:\n${text.slice(0, 12000)}`, { modelTier: "default", cache: false });
      const ok = new Set(["like", "dislike", "hobby", "pain", "goal", "person", "attribute"]);
      return [{ line: "Read by Claude", sentence: null, facts: (r?.facts || []).filter((f) => ok.has(f.kind) && typeof f.obj === "string" && f.obj.length < 60).map((f) => ({ kind: f.kind, obj: f.obj.toLowerCase(), detail: String(f.detail || ""), sentence: String(f.sentence || "") })) }];
    },
    async sleep() { return after(brain.sleep(), true); },
    async reset() { await store.clear(); brain = null; return snap(); },
    async exportBrain() { await persist(true); return JSON.stringify(brain.exportAll()); },
    async importBrain(obj) {
      if (obj?.format !== "mnemo-brain") throw new Error("That file isn't a MNEMO brain.");
      const b = Brain.fromTables(obj.tables, enc, data);
      await store.clear(); brain = b;
      for (const t of Object.keys(obj.tables)) for (const rec of obj.tables[t]) brain.mark(t, rec.id ?? rec.key);
      brain.touch(); await persist(true); return snap();
    },
  };
}

function remoteBackend(token) { // the Python brain behind `python -m mnemo serve`
  const call = async (path, body, method) => {
    const headers = token ? { authorization: `Bearer ${token}` } : {};
    if (body) headers["content-type"] = "application/json";
    const r = await fetch(path, { method: method || (body ? "POST" : "GET"), headers, body: body ? JSON.stringify(body) : undefined });
    if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 200)}`);
    return r.json();
  };
  const q = (o) => new URLSearchParams(o).toString();
  return {
    kind: "remote", store: { label: "Saved in the Python app's SQLite database on your computer", kind: "python" }, sample: null, downloads: null, claudeOn: false, setClaude() {},
    snapshot: () => call("api/state"), hatch: (name) => call("api/hatch", { name }), rename: (name) => call("api/rename", { name }),
    chat: (text) => call("api/chat", { text }), feedback: (id, value) => call("api/feedback", { reply_id: id, value }), reply: (id) => call(`api/reply/${encodeURIComponent(id)}`),
    next: () => call("api/next"), guess: (item) => call("api/guess?" + q({ item })), teach: (item, verdict) => call("api/teach", { item, verdict }),
    belief: (id) => call(`api/belief/${id}`), correct: (id) => call(`api/belief/${id}/correct`, {}), forget: (phrase) => call("api/forget", { phrase }),
    complete: async (prefix) => (await call("api/complete?" + q({ prefix }))).completion || "",
    table: (name, query, page) => call(`api/table/${name}?` + q({ q: query, page })), graph: () => call("api/graph"),
    preview: (text, name) => call("api/import/preview", { text, name }), commit: (facts, source) => call("api/import/commit", { facts, source }),
    sleep: () => call("api/sleep", {}), reset: () => call("api/reset", {}), exportBrain: async () => JSON.stringify(await call("api/export")), importBrain: async () => { throw new Error("Load brain files in the browser version."); },
  };
}

// ---------------------------------------------------------------- state
let api, S = null, holo = null, busy = false, seenChips = new Set(), current = null;
const STAGES = [["perceive", "Perceive"], ["remember", "Remember"], ["revise", "Revise"], ["learn", "Learn"], ["recall", "Recall"], ["anticipate", "Anticipate"], ["verify", "Verify"], ["choose", "Choose"]];
const STAGE_SKILL = { recall: "recall", anticipate: "anticipate", verify: "selfcheck", choose: "taste" };
const GROUPS = [["like", "Things you love", "var(--mint)"], ["dislike", "Things you can't stand", "var(--rose)"], ["pain", "What wears on you", "var(--amber)"],
  ["goal", "Goals", "#d6ff8c"], ["person", "People and pets", "var(--violet)"], ["attribute", "About you", "var(--sky)"]];
const KIND_COLOR = { like: "var(--mint)", hobby: "var(--mint)", dislike: "var(--rose)", pain: "var(--amber)", goal: "#d6ff8c", person: "var(--violet)", attribute: "var(--sky)" };
const KIND_NAME = { like: "likes", hobby: "does", dislike: "dislikes", pain: "stressed by", goal: "wants to", person: "person or pet", attribute: "about you" };
const LEARNER = { preferences: ["What you like", "Guesses whether you'll like things you never mentioned. Fast recall of everything you rated, plus a growing network."],
  habits: ["Your rhythm", "Predicts what kind of message comes next, from the clock and the conversation."], reply_taste: ["How you like replies", "A personal reward model trained on your thumbs."] };

// ---------------------------------------------------------------- boot
async function boot() {
  const bar = $("#boot-bar"), msg = $("#boot-msg");
  const progress = (f, text) => { bar.style.width = `${Math.min(100, Math.round(f * 100))}%`; msg.textContent = text || `Loading what words mean: ${Math.min(100, Math.round(f * 100))}%`; };
  try { const { Hologram } = await import("./face.js"); holo = new Hologram($("#face")); } catch (e) { console.warn("no WebGL hologram", e); }
  buildOrbit();
  const token = (() => { const m = location.hash.match(/token=([^&]+)/); try { if (m) { sessionStorage.setItem("mnemo-token", decodeURIComponent(m[1])); history.replaceState(null, "", location.pathname); } return sessionStorage.getItem("mnemo-token") || ""; } catch { return m ? decodeURIComponent(m[1]) : ""; } })();
  let remote = false;
  if ($('meta[name="mnemo-backend"]')) { // served by `python -m mnemo serve`
    try { const h = await Promise.race([fetch("api/health").then((r) => (r.ok ? r.json() : null)), wait(3000)]); remote = h?.brain === "python"; } catch { /* fall back to the browser brain */ }
  }
  try { api = remote ? remoteBackend(token) : await localBackend(progress); } catch (e) { msg.textContent = "Couldn't load the brain: " + e.message; return; }
  S = await api.snapshot();
  $("#boot").hidden = true;
  wire();
  if (!S.name) showHatch(); else { render(S, true); renderLog(S.log); loadItem(); }
}

function showHatch() {
  $("#hatch").hidden = false;
  $("#hatch-store").textContent = api.store.label + ".";
  holo?.setGrowth(0);
  setTimeout(() => $("#hatch-name").focus(), 50);
}

// ---------------------------------------------------------------- render
function render(s, first = false) {
  const prev = S; S = s;
  const st = s.stage;
  $("#bot-name").textContent = s.name; $("#bot-stage").textContent = st.stage.name;
  $("#v-msg").textContent = fmtN(s.metrics.messages); $("#v-know").textContent = fmtN(s.metrics.beliefs); $("#v-params").textContent = fmtN(s.params);
  $("#v-guess").textContent = s.guesses.total >= 5 ? `${Math.round(s.guesses.recent * 100)}% of last ${Math.min(30, s.guesses.total)}` : "no guesses yet";
  // bot card
  $("#bc-stage").textContent = st.stage.name;
  $("#bc-age").textContent = s.born ? `hatched ${ago(s.born)}` : "";
  $("#bc-blurb").textContent = st.stage.blurb;
  $("#bc-bar").style.width = `${Math.round(st.progress * 100)}%`;
  $(".progress").setAttribute("aria-valuenow", Math.round(st.progress * 100));
  $("#bc-needs").innerHTML = st.next ? `<li><span>To become a <b>${esc(st.next.name)}</b></span></li>` + st.needs.map((n) => `<li class="${n.done ? "done" : ""}"><span>${esc(cap(n.label))}</span><b>${n.key === "guess_acc" ? `${Math.round(n.have * 100)}% / ${Math.round(n.need * 100)}%` : `${fmtN(n.have)} of ${fmtN(n.need)}`}</b></li>`).join("") : `<li><span>Fully grown.</span></li>`;
  $("#bc-skills").innerHTML = st.skills.map((k) => `<li class="${k.unlocked ? "on" : ""}"><i></i><span>${esc(k.name)}<small>${k.unlocked ? esc(k.desc) : `Grows at ${esc(cap(k.stage))}`}</small></span></li>`).join("");
  holo?.setGrowth(Math.min(1, (st.index + (st.next ? st.progress * 0.85 : 0)) / 4));
  updateOrbit();
  renderProfile(s.profile, first);
  $("#revisions").innerHTML = s.revisions.length ? s.revisions.map((r) => `<li><b>${esc(r.obj)}</b>: ${esc(r.why)}</li>`).join("") : `<li class="empty">Nothing corrected yet. Tell it when it gets you wrong.</li>`;
  $("#topics").innerHTML = s.topics.length ? s.topics.slice(0, 7).map((t) => `<li><span>${esc(t.label)}</span><span>${t.count}</span></li>`).join("") : `<li class="empty">Topics appear as you talk.</li>`;
  $("#hint").textContent = hintFor(s);
  renderBrain(s); renderGuessStats(s); renderSettings(s);
  if (prev && prev.stage && st.index > prev.stage.index && !first) celebrate(st);
}
function hintFor(s) {
  const id = s.stage.stage.id;
  if (id === "hatchling") return "It's a hatchling: answer its questions, or play Guess my taste to teach it fast.";
  if (id === "kid") return "It guesses now. When it asks \"am I right?\", just say yes or no.";
  return "Tab accepts the grey completion, written by a model of how you type. Rate replies to teach it how you like to be answered.";
}
function renderProfile(groups, first) {
  const html = GROUPS.map(([key, title, c]) => {
    const items = groups[key] || [];
    if (!items.length) return "";
    return `<div class="group" style="--c:${c}"><h3>${esc(title)}</h3><div class="chips">${items.slice(0, 40).map((b) => {
      const fresh = !first && !seenChips.has(b.id); seenChips.add(b.id);
      const label = key === "attribute" ? `<small>${esc(b.detail)}</small> ${esc(b.obj)}` : key === "person" ? `${esc(cap(b.obj))} <small>${esc(b.detail)}</small>` : esc(b.obj);
      const src = b.source && b.source.startsWith("import:") ? ` <small>from ${esc(b.source.slice(7))}</small>` : b.source === "game" ? "" : "";
      return `<button class="chip ${b.status === "contested" ? "contested" : ""} ${fresh ? "fresh" : ""}" data-belief="${b.id}" style="--conf:${Math.round(b.conf * 100)}%" title="${Math.round(b.conf * 100)}% sure, ${b.mentions} mention${b.mentions > 1 ? "s" : ""}">${label}${src}</button>`;
    }).join("")}</div></div>`;
  }).join("");
  if (first) for (const g of Object.values(groups)) for (const b of g) seenChips.add(b.id);
  $("#profile").innerHTML = html || `<p class="empty">Nothing yet. Tell it what you love, what you can't stand, who matters to you.</p>`;
}

// ---------------------------------------------------------------- orbit of thinking stages
const OC = 300, OR = 262;
const ang = (i) => (-210 + (i * 240) / (STAGES.length - 1)) * (Math.PI / 180);
const opos = (i, r = OR) => [OC + r * Math.cos(ang(i)), OC + r * Math.sin(ang(i))];
function buildOrbit() {
  const [x0, y0] = opos(0), [x1, y1] = opos(STAGES.length - 1);
  let h = `<circle class="ticks" cx="${OC}" cy="${OC}" r="${OR + 16}"/><path class="track" d="M ${x0} ${y0} A ${OR} ${OR} 0 1 1 ${x1} ${y1}"/>`;
  STAGES.forEach(([key, label], i) => {
    const [x, y] = opos(i), [tx, ty] = opos(i, OR + 30), anchor = Math.abs(tx - OC) < 40 ? "middle" : tx < OC ? "end" : "start";
    h += `<g class="node" data-stage="${key}"><circle cx="${x}" cy="${y}" r="7"/><text x="${tx}" y="${ty + 4}" text-anchor="${anchor}">${label}</text><text class="lock" x="${tx}" y="${ty + 20}" text-anchor="${anchor}"></text></g>`;
  });
  $("#orbit").innerHTML = h + `<circle class="spark" r="4" cx="${x0}" cy="${y0}" opacity="0"/>`;
}
function updateOrbit() {
  const skills = new Map((S?.stage?.skills || []).map((k) => [k.id, k]));
  for (const g of $$("#orbit .node")) {
    const sk = skills.get(STAGE_SKILL[g.dataset.stage]), dormant = sk && !sk.unlocked;
    g.classList.toggle("dormant", !!dormant);
    $(".lock", g).textContent = dormant ? `grows at ${cap(sk.stage)}` : "";
  }
}
async function playTrace(trace) {
  $$("#orbit .node").forEach((n) => n.classList.remove("lit", "done"));
  for (const step of trace) {
    const i = STAGES.findIndex(([k]) => k === step.stage); if (i < 0) continue;
    const node = $$("#orbit .node")[i], [x, y] = opos(i), spark = $("#orbit .spark");
    node.classList.add("lit"); spark.setAttribute("cx", x); spark.setAttribute("cy", y); spark.setAttribute("opacity", 1);
    $("#caption").innerHTML = `<b>${esc(STAGES[i][1])}</b>${esc(step.summary)}`;
    if (step.stage === "learn" && (step.growth || []).some((g) => g.event === "spawn" || g.event === "widen")) { holo?.flash("growth", 1800); document.body.dataset.state = "growth"; toast("It just grew: " + growthText(step.growth[0])); }
    if (step.stage === "revise" && (step.actions || []).some((a) => ["supersede", "retract", "contest", "forget"].includes(a.action))) { holo?.flash("correction", 1800); document.body.dataset.state = "correction"; }
    await wait(reduced ? 40 : step.active === false ? 150 : 380);
    node.classList.remove("lit"); node.classList.add("done");
  }
  $("#orbit .spark").setAttribute("opacity", 0);
}
const growthText = (e) => (e.event === "spawn" ? `a new expert in "${(LEARNER[e.learner] || [e.learner])[0]}"` : e.event === "widen" ? `wider layers in "${(LEARNER[e.learner] || [e.learner])[0]}"` : "it noticed you changed");

// ---------------------------------------------------------------- conversation
const THUMB = (up) => `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="${up ? "M5 7v7H2V7zM5 7l3-5c1 0 2 .6 2 2v2h3.4c.8 0 1.3.7 1.1 1.5l-1.2 5c-.2.6-.7 1-1.3 1H5" : "M11 9V2h3v7zM11 9l-3 5c-1 0-2-.6-2-2v-2H2.6c-.8 0-1.3-.7-1.1-1.5l1.2-5C2.9 2.9 3.4 2.5 4 2.5h7"}"/></svg>`;
function renderLog(log) {
  $("#log").innerHTML = "";
  for (const l of log || []) addTurn(l.role, l.text, l.rid, false);
  $("#log").scrollTop = $("#log").scrollHeight;
}
function addTurn(role, text, rid, animate = true) {
  const div = document.createElement("div"); div.className = `turn ${role}`;
  const body = document.createElement("span"); div.append(body); $("#log").append(div);
  const finish = () => {
    body.textContent = text;
    if (role === "bot" && rid) {
      const acts = document.createElement("span"); acts.className = "acts";
      acts.innerHTML = `<button aria-label="Good reply" aria-pressed="false">${THUMB(true)}</button><button aria-label="Bad reply" aria-pressed="false">${THUMB(false)}</button><button class="whyb" aria-expanded="false">Why?</button>`;
      const [up, down, why] = $$("button", acts);
      up.onclick = () => rate(rid, 1, acts, up); down.onclick = () => rate(rid, -1, acts, down); why.onclick = () => showWhy(rid, div, why);
      div.append(acts);
    }
    $("#log").scrollTop = $("#log").scrollHeight;
  };
  if (!animate || reduced || role !== "bot") return finish();
  holo?.talk(Math.min(8, 0.9 + text.length * 0.045));
  let i = 0; const tick = () => { i += 2; body.textContent = text.slice(0, i); $("#log").scrollTop = $("#log").scrollHeight; if (i < text.length) setTimeout(tick, 16); else finish(); };
  tick();
}
async function rate(rid, value, acts, btn) {
  $$("button", acts).slice(0, 2).forEach((b) => b.setAttribute("aria-pressed", "false")); btn.setAttribute("aria-pressed", "true");
  const r = await api.feedback(rid, value);
  if (!r.ok) return toast("That reply is too old to rate.");
  if (value > 0) holo?.flash("happy", 900);
  let meta = $(".meta", acts.parentElement); if (!meta) { meta = document.createElement("span"); meta.className = "meta"; acts.parentElement.append(meta); }
  meta.textContent = `It expected ${Math.round(r.predicted * 100)}% that you'd like it. Learned.`;
  render(r.state);
}
async function showWhy(rid, div, btn) {
  const open = $(".why", div); if (open) { open.remove(); btn.setAttribute("aria-expanded", "false"); return; }
  const info = await api.reply(rid); if (!info) return toast("It no longer has the trace for that reply.");
  const ul = document.createElement("ul"); ul.className = "why";
  ul.innerHTML = info.trace.map((t) => `<li class="${t.active === false ? "off" : ""}"><b>${esc(cap(t.stage))}</b>${esc(t.summary)}</li>`).join("");
  div.append(ul); btn.setAttribute("aria-expanded", "true");
}
async function send(text) {
  text = text.trim(); if (busy || !text) return;
  busy = true; addTurn("you", text, null, false);
  $("#msg").value = ""; $("#ghost").innerHTML = ""; $("#accept").hidden = true;
  holo?.setState("thinking"); document.body.dataset.state = "thinking";
  try {
    const r = await api.chat(text);
    await playTrace(r.trace);
    const per = r.trace.find((s) => s.stage === "perceive"), mood = /mood \+0\.[4-9]|mood \+1/.test(per?.summary || "") ? "happy" : "idle";
    holo?.setState(mood); document.body.dataset.state = mood; setTimeout(() => { document.body.dataset.state = "idle"; holo?.setState("idle"); }, 2400);
    addTurn("bot", r.reply, r.id);
    render(r.state);
  } catch (e) { addTurn("bot", "Something went wrong in my brain: " + e.message, null, false); holo?.setState("idle"); document.body.dataset.state = "idle"; }
  busy = false;
}

// sentence completion, from the bot's model of how you write
let ghostT, completion = "";
function ghostUpdate() {
  clearTimeout(ghostT);
  const v = $("#msg").value; completion = ""; $("#ghost").innerHTML = ""; $("#accept").hidden = true;
  if (!v || v.length < 2) return;
  ghostT = setTimeout(async () => {
    const c = await api.complete(v);
    if ($("#msg").value !== v || !c) return;
    completion = c; $("#ghost").innerHTML = `<span class="typed">${esc(v)}</span>${esc(c)}`; $("#accept").hidden = false;
  }, 220);
}
function acceptGhost() { if (!completion) return false; $("#msg").value += completion; ghostUpdate(); return true; }

// ---------------------------------------------------------------- teach: the guess game
async function loadItem(item) {
  const g = item ? await api.guess(item) : null, n = item ? { item, category: g.category } : await api.next();
  const guess = g || await api.guess(n.item);
  current = { item: n.item, guess };
  $("#g-cat").textContent = n.category ? cap(n.category) : "something new";
  $("#g-item").textContent = n.item; $("#g-result").textContent = ""; $("#g-result").className = "g-result";
  const known = guess.known ? ` You already told it you ${guess.known === "dislike" ? "can't stand" : guess.known === "pain" ? "are stressed by" : "like"} it.` : "";
  $$(".g-buttons button").forEach((b) => (b.disabled = false));
  if (!guess.canGuess) {
    $(".gmeter").classList.add("blind");
    $("#g-guess").textContent = `It's still a hatchling, so it keeps its guesses to itself. It starts guessing out loud at Kid.${known}`;
    return;
  }
  $(".gmeter").classList.remove("blind"); $("#g-bar").style.left = `calc(${Math.round(guess.p * 100)}% - 2px)`;
  const p = Math.round(guess.p * 100), lean = p >= 65 ? "you'd love it" : p <= 35 ? "you can't stand it" : "it could go either way";
  const why = guess.because?.length ? ` Closest things it knows: ${guess.because.slice(0, 2).map((b) => `${b.item} (${b.liked ? "like" : "dislike"})`).join(", ")}.` : "";
  $("#g-guess").textContent = `It thinks ${lean} (${p}% like).${why}${known}`;
}
async function answer(v) {
  if (!current) return;
  $$(".g-buttons button").forEach((b) => (b.disabled = true));
  const r = await api.teach(current.item, v), p = Math.round(r.p * 100), el = $("#g-result");
  if (v === "meh") { el.textContent = "Noted as meh. It won't learn anything from that one."; }
  else { el.className = "g-result " + (r.correct ? "right" : "wrong"); el.textContent = `${r.correct ? "Right" : "Wrong"}: it guessed ${p}% like. Now it says ${Math.round(r.after * 100)}%.`; if (r.correct) holo?.flash("happy", 700); }
  render(r.state);
  setTimeout(() => loadItem(), reduced ? 600 : 1500);
}
function renderGuessStats(s) {
  const g = s.guesses;
  $("#g-score").textContent = g.total ? `${g.total} guesses so far, from the game and from things you mention for the first time. Last ${Math.min(30, g.total)}: ${Math.round(g.recent * 100)}% right.` : "No guesses yet. Every first mention and every card counts.";
  lineChart($("#g-chart"), g.curve.map((c) => [c.n, c.acc]), { y0: 0, y1: 1, ref: 0.5, refLabel: "coin flip", yfmt: (v) => `${Math.round(v * 100)}%` });
}

// ---------------------------------------------------------------- brain panel
function lineChart(svg, pts, { y0, y1, ref, refLabel, yfmt = (v) => fmtN(v) } = {}) {
  if (pts.length < 2) { svg.innerHTML = `<text x="0" y="50">Not enough data yet</text>`; return; }
  const W = 320, H = 80, xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const lo = y0 ?? Math.min(...ys), hi = y1 ?? (Math.max(...ys) * 1.05 || 1), xl = Math.min(...xs), xh = Math.max(...xs) || 1;
  const X = (v) => 30 + ((v - xl) / (xh - xl || 1)) * (W - 34), Y = (v) => 6 + (1 - (v - lo) / (hi - lo || 1)) * (H - 12);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
  svg.innerHTML = `${ref !== undefined ? `<line class="ref" x1="30" x2="${W - 4}" y1="${Y(ref)}" y2="${Y(ref)}"/><text x="${W - 4}" y="${Y(ref) - 3}" text-anchor="end">${esc(refLabel)}</text>` : ""}
    <path class="area" d="${d}L${X(xh)},${H - 6}L${X(xl)},${H - 6}Z"/><path class="line" d="${d}"/>
    <text x="0" y="${Y(hi) + 8}">${esc(yfmt(hi))}</text><text x="0" y="${H - 6}">${esc(yfmt(lo))}</text><text x="${W - 4}" y="${H + 8}" text-anchor="end">${fmtN(xh)}</text><text x="30" y="${H + 8}">${fmtN(xl)}</text>`;
}
function expertsSvg(net, w = 300, h = 64) {
  const ex = net.experts, routing = net.routing || [], ROWS = 5, cols = ex.map((e) => Math.ceil(e.width / ROWS)), gap = 12;
  const pitch = Math.min(6, (w - 64 - gap * ex.length) / Math.max(1, cols.reduce((a, b) => a + b, 0) + 4)), blockW = cols.map((c) => c * pitch);
  let x = (w - (blockW.reduce((a, b) => a + b, 0) + 3 * pitch + gap * ex.length)) / 2; const mid = h / 2, top = mid - ((ROWS - 1) * pitch) / 2;
  let links = "", blocks = "";
  ex.forEach((e, i) => {
    const r = Math.min(1, (routing[i] || 0) * 1.1), x0 = x, x1 = x + blockW[i] - pitch;
    links += `<path d="M14 ${mid} L${x0 - 3} ${mid}" style="--r:${r.toFixed(2)}"/><path d="M${x1 + 3} ${mid} L${w - 14} ${mid}" style="--r:${r.toFixed(2)}"/>`;
    let dots = ""; for (let u = 0; u < e.width; u++) dots += `<circle cx="${(x0 + Math.floor(u / ROWS) * pitch).toFixed(1)}" cy="${(top + (u % ROWS) * pitch).toFixed(1)}" r="${(pitch * 0.32).toFixed(2)}"/>`;
    blocks += `<g class="expert${i > 0 && e.mass < 30 ? " born" : ""}" style="--r:${(0.25 + 0.75 * r).toFixed(2)}"><title>Expert ${i + 1}: ${e.width} hidden units, took ${Math.round((routing[i] || 0) * 100)}% of the last input</title><rect x="${(x0 - pitch * 0.9).toFixed(1)}" y="${(top - pitch * 0.9).toFixed(1)}" width="${(blockW[i] + pitch * 0.8).toFixed(1)}" height="${((ROWS - 1) * pitch + pitch * 1.8).toFixed(1)}" rx="3"/>${dots}</g>`;
    x += blockW[i] + gap;
  });
  blocks += `<rect class="slot" x="${(x - pitch * 0.9).toFixed(1)}" y="${(top - pitch * 0.9).toFixed(1)}" width="${(3.8 * pitch).toFixed(1)}" height="${((ROWS - 1) * pitch + pitch * 1.8).toFixed(1)}" rx="3"><title>Room for a new expert when inputs stop fitting the ones it has</title></rect>`;
  const io = (cx, label) => `<g class="io"><circle cx="${cx}" cy="${mid}" r="4"/><text x="${cx}" y="${mid + 16}">${label}</text></g>`;
  return `<g class="experts">${links}${blocks}${io(10, "in")}${io(w - 10, "out")}</g>`;
}
function renderBrain(s) {
  const L = s.learners.map((l) => {
    const [name, note] = LEARNER[l.name] || [l.name, ""], c = l.curve.map((p) => [p.step, p.loss]);
    return `<div class="learner"><header><b>${esc(name)}</b><span>${fmtN(l.params)} parameters</span></header><p>${esc(note)} ${l.experts} expert${l.experts > 1 ? "s" : ""} (${l.widths.join(", ")} units), ${fmtN(l.steps)} examples.</p>
      <svg viewBox="0 0 300 64" aria-label="Experts and how the last input was routed">${expertsSvg(l.net)}</svg><svg class="chart" data-curve="${esc(JSON.stringify(c))}" viewBox="0 0 320 90" aria-label="Error before learning each example"></svg></div>`;
  });
  L.push(`<div class="learner"><header><b>Your voice</b><span>${fmtN(s.voice.params)} parameters</span></header><p>A language model of how you write. Vocabulary: ${fmtN(s.voice.vocab)} words${s.voice.signature.length ? `. Your words: ${esc(s.voice.signature.slice(0, 6).join(", "))}` : ""}.</p><svg class="chart" data-curve="${esc(JSON.stringify(s.voice.ppl.map((v, i) => [i, Math.log(v)])))}" viewBox="0 0 320 90" aria-label="How surprised it is by your wording, falling as it learns"></svg></div>`);
  $("#learners").innerHTML = L.join("");
  for (const svg of $$("#learners svg.chart")) lineChart(svg, JSON.parse(svg.dataset.curve), { yfmt: (v) => v.toFixed(1) });
  lineChart($("#growth-chart"), s.growth.map((g) => [g.msg, g.params]));
  $("#trust-bar").style.width = `${Math.round(s.trust * 100)}%`;
  $("#trust-note").textContent = `For your taste it trusts its recall of things you rated ${Math.round(s.trust * 100)}% and its network ${Math.round((1 - s.trust) * 100)}%, based on which one guessed better so far.`;
  const RN = ["Meaning match", "Shared words", "Recent", "Important", "Recalled before", "Holds a fact", "Same topic"];
  const mx = Math.max(...s.ranker.w.map(Math.abs), 1);
  $("#ranker").innerHTML = s.ranker.w.map((v, i) => `<div class="wrow"><span>${RN[i]}</span><div class="wb"><i style="width:${Math.round((Math.abs(v) / mx) * 100)}%"></i></div><span>${v.toFixed(2)}</span></div>`).join("") + `<p class="muted small">Weights learned from ${s.ranker.updates} answered questions and rated recalls.</p>`;
  const EV = { spawn: ["New expert", "var(--amber)"], widen: ["Wider layer", "var(--amber)"], drift: ["Noticed you changed", "var(--violet)"], stage: ["Grew up", "var(--mint)"], sleep: ["Slept", "var(--ice)"],
    import: ["Learned from another bot", "var(--sky)"], forget: ["Forgot", "var(--rose)"], corrected: ["Corrected", "var(--rose)"], hatch: ["Hatched", "var(--mint)"] };
  $("#growth-log").innerHTML = s.events.filter((e) => EV[e.type]).slice(0, 14).map((e) => `<li style="--c:${EV[e.type][1]}"><b>${EV[e.type][0]}</b> ${esc(eventText(e))} <span class="muted">${ago(e.ts)}</span></li>`).join("") || `<li class="empty">Nothing yet.</li>`;
  const C = [["Messages", s.store.episodes], ["Beliefs", s.store.beliefs], ["Nodes", s.store.nodes], ["Links", s.store.edges], ["Replies", s.store.replies], ["Guesses", s.store.guesses]];
  $("#store-counts").innerHTML = C.map(([k, v]) => `<div><dt>${k}</dt><dd>${fmtN(v)}</dd></div>`).join("");
  $("#store-label").textContent = `${api.store.label}. Each save writes only what changed.`;
}
function eventText(e) {
  if (e.type === "spawn" || e.type === "widen") return `in ${(LEARNER[e.learner] || [e.learner])[0]}${e.width ? ` (${e.width} units)` : ""}, ${fmtN(e.params)} parameters`;
  if (e.type === "stage") return `into a ${e.name}`;
  if (e.type === "import") return `${e.facts} facts from ${e.source}`;
  if (e.type === "forget") return `${e.facts} beliefs, ${e.episodes} messages, retrained without them`;
  if (e.type === "corrected") return `${e.obj}`;
  if (e.type === "hatch") return `as ${e.name}`;
  if (e.type === "drift") return `in ${(LEARNER[e.learner] || [e.learner])[0]}: learning faster for a while`;
  return "";
}

// ---------------------------------------------------------------- belief sheet and celebrations
function openSheet(html) { $("#sheet-body").innerHTML = html; $("#sheet").hidden = false; $("#sheet-close").focus(); }
function closeSheet() { $("#sheet").hidden = true; }
async function openBelief(id) {
  const b = await api.belief(id); if (!b) return;
  const kind = KIND_NAME[b.kind] || b.kind, n = b.network;
  const hist = (b.history || []).slice(-6).map((h) => `<li>${esc(h.status)}: ${esc(h.why)} <span class="muted">${ago(h.ts)}</span></li>`).join("");
  openSheet(`<h2 id="sheet-title">${esc(b.kind === "person" ? cap(b.obj) : b.obj)}</h2><p class="muted">${esc(b.kind === "attribute" || b.kind === "person" ? b.detail : kind)}${b.status !== "active" ? `, ${esc(b.status)}` : ""}</p>
    <dl class="kv"><dt>How sure</dt><dd>${Math.round(b.conf * 100)}%</dd><dt>Mentions</dt><dd>${b.mentions}</dd><dt>First heard</dt><dd>${ago(b.first)}</dd><dt>Learned from</dt><dd>${esc(b.source?.startsWith("import:") ? b.source.slice(7) : b.source === "game" ? "the guess game" : "you, in chat")}</dd>
    ${n ? `<dt>Its networks</dt><dd>recall says ${Math.round((n.episodic ?? n.blend) * 100)}% like, network says ${Math.round(n.neural * 100)}%</dd>` : ""}</dl>
    ${b.evidence?.length ? `<h3>Where it heard it</h3>${b.evidence.map((e) => `<p class="quote">${esc(e.text)}<small>${ago(e.ts)}${e.source && e.source !== "chat" ? `, ${esc(e.source.replace("import:", "from "))}` : ""}</small></p>`).join("")}` : ""}
    ${b.links?.length ? `<h3>Connected to</h3><p class="muted small">${b.links.slice(0, 10).map((l) => `${esc(l.rel)} ${esc(l.other)}`).join(", ")}</p>` : ""}
    ${hist ? `<h3>History</h3><ul class="events">${hist}</ul>` : ""}
    <div class="row wrap" style="margin-top:16px"><button id="b-wrong">${b.kind in { like: 1, hobby: 1, dislike: 1, pain: 1 } ? (b.kind === "dislike" || b.kind === "pain" ? "Wrong: I actually like it" : "Wrong: I don't like it") : "That's wrong"}</button><button id="b-forget" class="danger">Forget this</button></div>`);
  $("#b-wrong").onclick = async () => { const r = await api.correct(id); closeSheet(); holo?.flash("correction", 1400); render(r.state); toast("Corrected. Its networks were relabelled too."); };
  const f = $("#b-forget"); f.onclick = async () => {
    if (!f.classList.contains("armed")) { f.classList.add("armed"); f.textContent = "Tap again to erase it everywhere"; return; }
    const r = await api.forget(b.obj); closeSheet(); render(r.state); renderLog(r.state.log); toast(`Forgot ${b.obj}: ${r.facts?.length ?? 0} beliefs and ${r.episodes ?? 0} messages erased, networks rebuilt.`);
  };
}
function celebrate(st) {
  holo?.flash("growth", 2600);
  const fresh = st.skills.filter((k) => k.stage === st.stage.id);
  openSheet(`<div class="celebrate"><p class="muted">${esc(S.name)} grew up</p><h2 id="sheet-title">${esc(st.stage.name)}</h2><p>${esc(st.stage.blurb)}</p>
    ${fresh.length ? `<h3>New skills</h3><ul class="events">${fresh.map((k) => `<li style="--c:var(--mint)"><b>${esc(k.name)}</b> ${esc(k.desc)}</li>`).join("")}</ul>` : ""}
    <button class="primary" id="cel-ok" style="margin-top:14px">Keep going</button></div>`);
  $("#cel-ok").onclick = closeSheet;
}

// ---------------------------------------------------------------- import from other bots
let impItems = [];
function renderPreview(rows) {
  impItems = rows.flatMap((r) => r.facts.map((f) => ({ ...f, sentence: f.sentence || r.sentence })));
  const skipped = rows.filter((r) => !r.facts.length);
  $("#imp-list").innerHTML = impItems.map((f, i) => `<li><input type="checkbox" checked data-i="${i}" id="imp-${i}"><label for="imp-${i}"><span class="k" style="--c:${KIND_COLOR[f.kind] || "var(--ice)"}">${esc(KIND_NAME[f.kind] || f.kind)}</span>${esc(f.detail && f.kind !== "person" ? `${f.detail}: ` : "")}${esc(f.kind === "person" ? `${cap(f.obj)} (${f.detail})` : f.obj)}${f.sentence ? `<span class="src">${esc(f.sentence)}</span>` : ""}</label></li>`).join("")
    + (skipped.length ? `<li class="skip">${skipped.length} line${skipped.length > 1 ? "s" : ""} it couldn't read: ${esc(skipped.slice(0, 4).map((r) => r.line.slice(0, 40)).join("; "))}${skipped.length > 4 ? "..." : ""}</li>` : "");
  $("#imp-preview").hidden = !impItems.length && !skipped.length;
  $("#imp-count").textContent = `${impItems.length} fact${impItems.length === 1 ? "" : "s"} found`;
  $("#imp-commit").disabled = !impItems.length;
}

// ---------------------------------------------------------------- settings
function renderSettings(s) {
  if (document.activeElement !== $("#rename-input")) $("#rename-input").value = s.name;
  $("#set-store").textContent = api.store.label + (api.store.kind === "account" ? ". Private to you: nobody else who opens this page can see it." : api.store.kind === "browser" ? ". It stays on this device; download its brain to move it." : ".");
  $("#claude-box").hidden = !api.sample;
  $("#use-claude").checked = api.claudeOn;
  $("#imp-claude").hidden = !api.sample;
  $("#import-file").parentElement.hidden = api.kind === "remote";
}
async function exportBrain() {
  const json = await api.exportBrain(), name = `${(S.name || "mnemo").replace(/[^\w-]/g, "")}-brain.json`;
  if (api.downloads) { try { await api.downloads.save({ filename: name, data: json }); $("#export-note").textContent = "Saved. Load it on any device with Load a brain file."; return; } catch { /* declined */ } }
  try {
    const url = URL.createObjectURL(new Blob([json], { type: "application/json" })), a = Object.assign(document.createElement("a"), { href: url, download: name });
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 4000);
    $("#export-note").textContent = `Downloaded ${name} (${Math.round(json.length / 1024)} KB).`;
  } catch { $("#export-note").textContent = "This browser blocked the download."; }
}

// ---------------------------------------------------------------- mind map
const NODE_COLOR = { self: "#ffffff", like: "#8cffd9", dislike: "#ff6b9a", stressor: "#ffb86b", person: "#9b8cff", pet: "#c2b8ff", place: "#8fb8ff", work: "#7fe6ff", category: "#64779a", goal: "#d6ff8c", detail: "#9db0cb", thing: "#7fe6ff" };
const map = { nodes: [], edges: [], pos: new Map(), view: { x: 0, y: 0, k: 1.5 }, sel: null, find: "", running: false, ptrs: new Map() };
async function openMap() {
  $("#map").hidden = false;
  const g = await api.graph();
  const tone = new Map(); for (const e of g.edges) if (e.a === "you") tone.set(e.b, e.rel === "dislikes" ? "dislike" : e.rel === "likes" || e.rel === "does" ? "like" : null);
  map.nodes = g.nodes.map((n) => ({ ...n, color: NODE_COLOR[n.type === "thing" ? tone.get(n.id) || "thing" : n.type] || "#7fe6ff" }));
  map.edges = g.edges;
  for (const n of map.nodes) if (!map.pos.has(n.id)) { const a = Math.random() * Math.PI * 2, r = n.id === "you" ? 0 : 80 + Math.random() * 120; map.pos.set(n.id, { x: Math.cos(a) * r, y: Math.sin(a) * r, vx: 0, vy: 0 }); }
  $("#map-count").textContent = `${g.total.nodes} nodes and ${g.total.edges} links${g.total.nodes > g.nodes.length ? `, showing the ${g.nodes.length} most connected` : ""}`;
  $("#map-legend").innerHTML = [["You", "self"], ["Likes", "like"], ["Dislikes", "dislike"], ["Stressors", "stressor"], ["People", "person"], ["Pets", "pet"], ["Places", "place"], ["Work", "work"], ["Goals", "goal"], ["Kinds of thing", "category"]].map(([l, k]) => `<li><i style="--c:${NODE_COLOR[k]}"></i>${l}</li>`).join("");
  if (!map.running) { map.running = true; requestAnimationFrame(mapTick); }
}
function mapTick() {
  if ($("#map").hidden) { map.running = false; return; }
  const cv = $("#map-canvas"), W = cv.clientWidth, H = cv.clientHeight, dpr = Math.min(devicePixelRatio, 2);
  if (cv.width !== W * dpr) { cv.width = W * dpr; cv.height = H * dpr; }
  const P = map.pos, N = map.nodes, idx = new Map(N.map((n) => [n.id, n]));
  for (let it = 0; it < (reduced ? 4 : 1); it++) { // a small force simulation: repulsion, springs along links, gentle gravity
    for (let i = 0; i < N.length; i++) for (let j = i + 1; j < N.length; j++) {
      const a = P.get(N[i].id), b = P.get(N[j].id), dx = a.x - b.x, dy = a.y - b.y, d2 = dx * dx + dy * dy + 30, f = 1600 / d2;
      a.vx += dx * f / Math.sqrt(d2); a.vy += dy * f / Math.sqrt(d2); b.vx -= dx * f / Math.sqrt(d2); b.vy -= dy * f / Math.sqrt(d2);
    }
    for (const e of map.edges) {
      const a = P.get(e.a), b = P.get(e.b); if (!a || !b) continue;
      const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1, L = e.a === "you" ? 190 : e.rel === "is a kind of" ? 80 : 120, f = (d - L) * 0.004;
      a.vx += dx / d * f * 60; a.vy += dy / d * f * 60; b.vx -= dx / d * f * 60; b.vy -= dy / d * f * 60;
    }
    for (const n of N) { const p = P.get(n.id); if (n.id === "you") { p.x = p.y = p.vx = p.vy = 0; continue; } if (p.drag) continue; p.vx -= p.x * 0.002; p.vy -= p.y * 0.002; p.x += p.vx * 0.06; p.y += p.vy * 0.06; p.vx *= 0.82; p.vy *= 0.82; }
  }
  const c = cv.getContext("2d"), v = map.view, tx = (x) => (W / 2 + v.x + x * v.k) * dpr, ty = (y) => (H / 2 + v.y + y * v.k) * dpr;
  c.clearRect(0, 0, cv.width, cv.height);
  const sel = map.sel, near = new Set(sel ? map.edges.filter((e) => e.a === sel || e.b === sel).flatMap((e) => [e.a, e.b]) : []);
  for (const e of map.edges) {
    const a = P.get(e.a), b = P.get(e.b); if (!a || !b) continue;
    const col = e.rel === "dislikes" ? "255,107,154" : e.rel === "likes" || e.rel === "does" ? "140,255,217" : e.rel === "stressed by" ? "255,184,107" : e.rel === "mentioned with" ? "155,140,255" : "127,230,255";
    c.strokeStyle = `rgba(${col},${sel ? (e.a === sel || e.b === sel ? 0.8 : 0.06) : e.rel === "is a kind of" ? 0.14 : 0.35})`;
    c.lineWidth = Math.min(3, 0.8 + Math.log1p(e.weight) * 0.5) * dpr; c.setLineDash(e.rel === "mentioned with" ? [3 * dpr, 4 * dpr] : []);
    c.beginPath(); c.moveTo(tx(a.x), ty(a.y)); c.lineTo(tx(b.x), ty(b.y)); c.stroke();
  }
  c.setLineDash([]);
  for (const n of N) {
    const p = P.get(n.id), r = (n.id === "you" ? 12 : 4 + Math.min(9, Math.sqrt(n.weight + n.degree) * 1.6)) * Math.sqrt(v.k), hit = map.find && n.label.toLowerCase().includes(map.find);
    const dim = sel && n.id !== sel && !near.has(n.id);
    c.globalAlpha = dim ? 0.2 : 1; c.shadowColor = n.color; c.shadowBlur = (hit || n.id === sel ? 22 : 10) * dpr; c.fillStyle = n.color;
    c.beginPath(); c.arc(tx(p.x), ty(p.y), r * dpr, 0, Math.PI * 2); c.fill(); c.shadowBlur = 0;
    if (n.id === "you" || n.id === sel || near.has(n.id) || hit || v.k > 1.4 || n.weight + n.degree > 4) {
      c.fillStyle = n.type === "category" ? "#9db0cb" : "#e6f2ff"; c.font = `${(n.id === "you" ? 14 : 12) * dpr}px Sora, sans-serif`; c.textAlign = "center";
      c.fillText(n.id === "you" ? S.name ? `you (and ${S.name})` : "you" : n.label, tx(p.x), ty(p.y) + (r + 13) * dpr);
    }
    c.globalAlpha = 1;
  }
  requestAnimationFrame(mapTick);
}
function mapPick(ev) {
  const cv = $("#map-canvas"), rect = cv.getBoundingClientRect(), v = map.view, x = (ev.clientX - rect.left - rect.width / 2 - v.x) / v.k, y = (ev.clientY - rect.top - rect.height / 2 - v.y) / v.k;
  let best = null, bd = 400 / (v.k * v.k);
  for (const n of map.nodes) { const p = map.pos.get(n.id), d = (p.x - x) ** 2 + (p.y - y) ** 2; if (d < bd) { bd = d; best = n; } }
  return best;
}
function mapSelect(n) {
  map.sel = n ? n.id : null;
  if (!n) return;
  const links = map.edges.filter((e) => e.a === n.id || e.b === n.id).map((e) => { const o = map.nodes.find((m) => m.id === (e.a === n.id ? e.b : e.a)); return `<li>${e.a === n.id ? esc(e.rel) : `${esc(e.rel)} (from)`} <b>${esc(o?.id === "you" ? "you" : o?.label || "?")}</b></li>`; });
  $("#map-info").innerHTML = `<h3>${esc(n.id === "you" ? "You" : cap(n.label))}</h3><p class="muted small">${esc(n.type === "self" ? "the center of its world" : n.type)}, seen ${n.weight} time${n.weight === 1 ? "" : "s"}, ${n.degree} link${n.degree === 1 ? "" : "s"}</p><ul>${links.join("")}</ul>${n.belief ? `<button id="map-open">What it believes</button>` : ""}`;
  if (n.belief) $("#map-open").onclick = () => openBelief(n.belief);
}
function wireMap() {
  const cv = $("#map-canvas");
  let drag = null, moved = false, pinch = null;
  cv.addEventListener("pointerdown", (e) => {
    cv.setPointerCapture(e.pointerId); map.ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY }); moved = false;
    if (map.ptrs.size === 2) { const [a, b] = [...map.ptrs.values()]; pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), k: map.view.k }; drag = null; return; }
    const n = mapPick(e); drag = n && n.id !== "you" ? { node: n, p: map.pos.get(n.id) } : { pan: true, x: e.clientX - map.view.x, y: e.clientY - map.view.y };
    if (drag.p) drag.p.drag = true;
  });
  cv.addEventListener("pointermove", (e) => {
    if (!map.ptrs.has(e.pointerId)) return; map.ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pinch && map.ptrs.size === 2) { const [a, b] = [...map.ptrs.values()]; map.view.k = Math.max(0.3, Math.min(3, pinch.k * Math.hypot(a.x - b.x, a.y - b.y) / pinch.d)); return; }
    if (!drag) return; moved = true;
    if (drag.pan) { map.view.x = e.clientX - drag.x; map.view.y = e.clientY - drag.y; }
    else { const r = cv.getBoundingClientRect(); drag.p.x = (e.clientX - r.left - r.width / 2 - map.view.x) / map.view.k; drag.p.y = (e.clientY - r.top - r.height / 2 - map.view.y) / map.view.k; }
  });
  const up = (e) => { map.ptrs.delete(e.pointerId); if (map.ptrs.size < 2) pinch = null; if (drag?.p) drag.p.drag = false; if (!moved && drag) mapSelect(drag.node || null); drag = null; };
  cv.addEventListener("pointerup", up); cv.addEventListener("pointercancel", up);
  cv.addEventListener("wheel", (e) => { e.preventDefault(); map.view.k = Math.max(0.3, Math.min(3, map.view.k * (e.deltaY < 0 ? 1.1 : 0.9))); }, { passive: false });
  $("#map-search").addEventListener("input", (e) => { map.find = e.target.value.trim().toLowerCase(); const n = map.find && map.nodes.find((m) => m.label.toLowerCase().includes(map.find)); if (n) mapSelect(n); });
}

// ---------------------------------------------------------------- tables
const TNAMES = { beliefs: "Beliefs", people: "People", messages: "Messages", nodes: "Nodes", links: "Links", ratings: "Ratings", guesses: "Guesses" };
const tbl = { name: "beliefs", q: "", page: 0 };
async function openTables() { $("#tables").hidden = false; await loadTable(); }
async function loadTable() {
  const t = await api.table(tbl.name, tbl.q, tbl.page);
  $("#t-tabs").innerHTML = Object.entries(TNAMES).map(([k, v]) => `<button role="tab" aria-selected="${k === tbl.name}" data-t="${k}">${v} ${fmtN(t.counts[k] ?? 0)}</button>`).join("");
  const clickable = tbl.name === "beliefs" || tbl.name === "people", numeric = (v) => typeof v === "number";
  $("#t-table").innerHTML = `<thead><tr>${t.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${t.rows.map((r) => `<tr${clickable ? ` class="click" data-id="${r[t.columns.length]}"` : ""}>${t.columns.map((c, i) => `<td class="${numeric(r[i]) ? "num" : ""}" data-l="${esc(c)}">${esc(r[i])}</td>`).join("")}</tr>`).join("") || `<tr><td colspan="${t.columns.length}" class="empty">Nothing here yet.</td></tr>`}</tbody>`;
  const pages = Math.max(1, Math.ceil(t.total / 50));
  $("#t-page").textContent = `${fmtN(t.total)} rows, page ${tbl.page + 1} of ${pages}`;
  $("#t-prev").disabled = tbl.page === 0; $("#t-next").disabled = tbl.page >= pages - 1;
}

// ---------------------------------------------------------------- wiring
function showPane(p) { $$(".side-tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.pane === p)); $$(".pane").forEach((el) => (el.hidden = el.id !== `pane-${p}`)); if (p === "teach" && !current && S?.name) loadItem().catch(() => {}); }
function showMobile(m) {
  $$(".mtabs button").forEach((b) => (b.getAttribute("data-m") === m ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current")));
  $("#p-chat").classList.toggle("shown", m === "chat"); $("#p-you").classList.toggle("shown", m === "you");
  $("#p-side").classList.toggle("shown", ["teach", "brain", "more"].includes(m));
  if (m === "teach") showPane("teach"); if (m === "brain") showPane("brain");
  if (m === "more") { $$(".pane").forEach((el) => (el.hidden = !["pane-import", "pane-settings"].includes(el.id))); }
  window.scrollTo(0, 0);
}
function wire() {
  $("#hatch-form").addEventListener("submit", async (e) => {
    e.preventDefault(); const name = $("#hatch-name").value.trim() || "Pip";
    const s = await api.hatch(name); $("#hatch").hidden = true; render(s, true); renderLog([]); current = null; loadItem();
    holo?.flash("growth", 1600);
    const hello = `Hi, I'm ${s.name}. I just hatched. I know what words mean, but nothing about you yet. What's something you love?`;
    addTurn("bot", hello, null, true);
  });
  $("#hatch-load").onclick = () => $("#import-file").click();
  $("#composer").addEventListener("submit", (e) => { e.preventDefault(); send($("#msg").value); });
  $("#msg").addEventListener("input", ghostUpdate);
  $("#msg").addEventListener("keydown", (e) => { if ((e.key === "Tab" || (e.key === "ArrowRight" && e.target.selectionStart === e.target.value.length)) && completion) { e.preventDefault(); acceptGhost(); } });
  $("#accept").onclick = () => { acceptGhost(); $("#msg").focus(); };
  $("#profile").addEventListener("click", (e) => { const b = e.target.closest("[data-belief]"); if (b) openBelief(+b.dataset.belief); });
  $$(".side-tabs button").forEach((b) => (b.onclick = () => showPane(b.dataset.pane)));
  $$(".mtabs button").forEach((b) => (b.onclick = () => showMobile(b.getAttribute("data-m"))));
  $$(".g-buttons button").forEach((b) => (b.onclick = () => answer(b.dataset.v)));
  $("#g-own").addEventListener("submit", (e) => { e.preventDefault(); const v = $("#g-own-item").value.trim(); if (v) { loadItem(v.toLowerCase().slice(0, 40)); $("#g-own-item").value = ""; } });
  $("#imp-prompt").textContent = IMPORT_PROMPT;
  $("#imp-copy").onclick = async () => { try { await navigator.clipboard.writeText(IMPORT_PROMPT); toast("Prompt copied. Paste it into the other bot."); } catch { toast("Select the prompt text and copy it."); } };
  $("#imp-form").addEventListener("submit", async (e) => { e.preventDefault(); const t = $("#imp-text").value; if (!t.trim()) return; renderPreview(await api.preview(t, $("#imp-name").value.trim())); $("#imp-result").textContent = ""; });
  $("#imp-claude").onclick = async () => {
    const t = $("#imp-text").value; if (!t.trim()) return;
    $("#imp-result").textContent = "Claude is reading it..."; try { renderPreview(await api.claudeRead(t)); $("#imp-result").textContent = ""; } catch (e) { $("#imp-result").textContent = e.code === "not_granted" ? "Claude isn't available here." : "Claude couldn't read it: " + (e.message || e.code); }
  };
  $("#imp-commit").onclick = async () => {
    const pick = $$("#imp-list input:checked").map((c) => impItems[+c.dataset.i]); if (!pick.length) return;
    const src = $("#imp-src").value, r = await api.commit(pick, src);
    $("#imp-result").textContent = `Learned ${pick.length} thing${pick.length > 1 ? "s" : ""} from ${src}. They show "from ${src}" in what it knows, and you can fix any of them.`;
    $("#imp-preview").hidden = true; $("#imp-text").value = ""; render(r.state); holo?.flash("growth", 1400);
  };
  $("#rename").addEventListener("submit", async (e) => { e.preventDefault(); const r = await api.rename($("#rename-input").value); render(r.state); toast(`Renamed to ${r.state.name}.`); });
  $("#export").onclick = exportBrain;
  $("#import-file").addEventListener("change", async (e) => {
    const f = e.target.files[0]; if (!f) return;
    try { const s = await api.importBrain(JSON.parse(await f.text())); $("#hatch").hidden = true; render(s, true); renderLog(s.log); current = null; loadItem(); toast(`Loaded ${s.name}.`); } catch (err) { toast(err.message); }
    e.target.value = "";
  });
  $("#use-claude").addEventListener("change", (e) => api.setClaude(e.target.checked));
  $("#sleep").onclick = async () => { const r = await api.sleep(); render(r.state); holo?.flash("thinking", 1600); toast(`Slept: rehearsed ${r.consolidated ?? 3} networks, merged ${r.topicsMerged ?? 0} topics.`); };
  const reset = $("#reset"); reset.onclick = async () => {
    if (!reset.classList.contains("armed")) { reset.classList.add("armed"); reset.textContent = "Tap again: this erases it"; $("#reset-note").textContent = "Download its brain first if you might want it back."; return; }
    reset.classList.remove("armed"); reset.textContent = "Start a new bot"; $("#reset-note").textContent = "";
    S = await api.reset(); seenChips = new Set(); current = null; showHatch();
  };
  $("#open-map").onclick = openMap; $("#open-tables").onclick = openTables;
  $$("[data-close]").forEach((b) => (b.onclick = () => { $("#" + b.dataset.close).hidden = true; }));
  $("#sheet-close").onclick = closeSheet; $("#sheet").addEventListener("click", (e) => { if (e.target.id === "sheet") closeSheet(); });
  addEventListener("keydown", (e) => { if (e.key === "Escape") { closeSheet(); $("#map").hidden = true; $("#tables").hidden = true; } });
  $("#t-tabs").addEventListener("click", (e) => { const b = e.target.closest("[data-t]"); if (b) { tbl.name = b.dataset.t; tbl.page = 0; loadTable(); } });
  let tq; $("#t-search").addEventListener("input", (e) => { clearTimeout(tq); tq = setTimeout(() => { tbl.q = e.target.value; tbl.page = 0; loadTable(); }, 200); });
  $("#t-prev").onclick = () => { tbl.page = Math.max(0, tbl.page - 1); loadTable(); }; $("#t-next").onclick = () => { tbl.page++; loadTable(); };
  $("#t-table").addEventListener("click", (e) => { const tr = e.target.closest("tr[data-id]"); if (tr) openBelief(+tr.dataset.id); });
  wireMap();
  showPane("teach"); showMobile("chat");
}

boot();

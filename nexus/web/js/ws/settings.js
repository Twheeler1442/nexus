// Settings: assistant identity, budgets, the look of the holographic view, voice, the feature-status register and
// local system metrics.
import { PRESETS } from "../scene.js";
import { editionCard } from "../editions.js";
import { dot, field, fmt, guard, h, input, mount, select, table, tabs, toast } from "../ui.js";

let ctx, tab = "assistant";
const api = () => ctx.api;

export async function render(root, c) {
  ctx = c;
  const body = h("div", { class: "ws-body" });
  mount(root, h("div", { class: "ws-head" }, h("div", {}, h("h2", {}, "Settings"), h("p", {}, "Identity, limits, appearance and voice. Changes apply immediately and are stored locally."))),
    tabs([["assistant", "Assistant"], ["budget", "Budgets and limits"], ["visual", "Appearance"], ["voice", "Voice"], ["status", "Feature status"], ["system", "System"]], tab, (k) => { tab = k; draw(body); }), body);
  draw(body);
}

function draw(body) { return { assistant, budget, visual, voice, status, system }[tab](body); }

async function assistant(body) {
  const s = await api().get("/api/settings");
  const name = input({ value: s["assistant.name"] }), tone = h("textarea", { class: "in", rows: 2 }, s["assistant.tone"]), instr = h("textarea", { class: "in", rows: 4 }, s["assistant.instructions"]);
  const ctxChars = input({ type: "number", min: 500, max: 60000, step: 500, value: s["rag.max_context_chars"] }), topk = input({ type: "number", min: 1, max: 30, value: s["rag.top_k"] });
  mount(body, h("div", { class: "card" }, h("h3", {}, "Identity"), h("p", {}, "The same name, tone and standing instructions go to whichever model answers, so the assistant feels like one assistant across providers."),
    h("div", { class: "form" }, field("Name", name), field("Tone", tone)), field("Standing instructions", instr),
    h("h3", { style: { marginTop: "12px" } }, "Context"), h("div", { class: "form" }, field("Most characters of context per call", ctxChars), field("Items retrieved per call", topk)),
    h("button", { class: "btn primary", style: { marginTop: "8px" }, onclick: async () => {
      await guard(() => api().patch("/api/settings", { "assistant.name": name.value, "assistant.tone": tone.value, "assistant.instructions": instr.value, "rag.max_context_chars": parseInt(ctxChars.value), "rag.top_k": parseInt(topk.value) }), "Saved");
      ctx.refresh();
    } }, "Save")));
}

async function budget(body) {
  const s = await api().get("/api/settings");
  const f = (k, step = 0.1) => input({ type: "number", step, min: 0, value: s[k] });
  const fields = { "budget.daily_usd": f("budget.daily_usd"), "budget.monthly_usd": f("budget.monthly_usd", 1), "budget.per_task_usd": f("budget.per_task_usd", 0.05), "budget.max_calls_per_task": f("budget.max_calls_per_task", 1),
    "budget.max_concurrency": f("budget.max_concurrency", 1), "budget.assumed_in_per_mtok": f("budget.assumed_in_per_mtok", 1), "budget.assumed_out_per_mtok": f("budget.assumed_out_per_mtok", 1),
    "council.max_models": f("council.max_models", 1), "council.critique_rounds": f("council.critique_rounds", 1), "retention.events_days": f("retention.events_days", 1) };
  const labels = { "budget.daily_usd": "Daily budget ($)", "budget.monthly_usd": "Monthly budget ($)", "budget.per_task_usd": "Per task ($)", "budget.max_calls_per_task": "Model calls per task", "budget.max_concurrency": "Parallel calls",
    "budget.assumed_in_per_mtok": "Assumed input price when unknown ($/M)", "budget.assumed_out_per_mtok": "Assumed output price when unknown ($/M)", "council.max_models": "Council size", "council.critique_rounds": "Council critique rounds (0 or 1)",
    "retention.events_days": "Keep events (days)" };
  mount(body, h("div", { class: "card" }, h("h3", {}, "Limits"), h("p", {}, "Every call is priced before it is made and refused if it would cross a limit. Nothing spends without a boundary you set; there are no unbounded model-to-model loops."),
    h("div", { class: "form" }, Object.entries(fields).map(([k, i]) => field(labels[k], i))),
    h("button", { class: "btn primary", style: { marginTop: "8px" }, onclick: async () => {
      const out = {};
      for (const [k, i] of Object.entries(fields)) out[k] = /max_|rounds|days|models/.test(k) ? parseInt(i.value) : parseFloat(i.value);
      await guard(() => api().patch("/api/settings", out), "Limits saved"); ctx.refresh();
    } }, "Save limits")));
}

function visual(body) {
  const v = ctx.view;
  if (!v) return mount(body, h("p", { class: "note warn" }, "The 3D view is not available in this browser."));
  const p = v.prefs;
  const save = (patch) => {
    v.applyPrefs(patch);
    const keep = { ...v.prefs };
    try { localStorage.setItem("nexus-prefs", JSON.stringify(keep)); } catch { /* fine */ }
    api().patch("/api/settings", { "ui.prefs": keep }).catch(() => {});
  };
  const preset = select(Object.keys(PRESETS), p.preset);
  preset.onchange = () => { const pr = PRESETS[preset.value]; save({ preset: preset.value, ...pr }); if (pr.mode) v.setMode(pr.mode); visual(body); };
  const range = (k, min, max, step, label) => { const r = h("input", { type: "range", min, max, step, value: p[k] }); const val = h("span", { class: "num" }, p[k]); r.onchange = () => { save({ [k]: parseFloat(r.value) }); }; r.oninput = () => { val.textContent = r.value; }; return h("label", { class: "f" }, h("span", {}, label, " ", val), r); };
  const color = h("input", { type: "color", value: p.base }); color.onchange = () => save({ base: color.value });
  const quality = select([["auto", "Automatic"], ["high", "High"], ["medium", "Medium"], ["low", "Low (simplified)"]], p.quality); quality.onchange = () => save({ quality: quality.value });
  const fps = select([["30", "30"], ["45", "45"], ["60", "60"], ["120", "120"]], String(p.fpsCap)); fps.onchange = () => save({ fpsCap: parseInt(fps.value) });
  const reduced = select([["", "Follow the system setting"], ["true", "Reduced motion on"], ["false", "Reduced motion off"]], p.reduced === null || p.reduced === undefined ? "" : String(p.reduced));
  reduced.onchange = () => save({ reduced: reduced.value === "" ? null : reduced.value === "true" });
  const drift = h("input", { type: "checkbox", checked: p.drift ? "" : null }); drift.onchange = () => save({ drift: drift.checked });
  const labels = h("input", { type: "checkbox", checked: p.labels ? "" : null }); labels.onchange = () => save({ labels: labels.checked });
  const bloom = h("input", { type: "checkbox", checked: p.bloom !== false ? "" : null }); bloom.onchange = () => save({ bloom: bloom.checked });
  const hud = h("input", { type: "checkbox", checked: p.hud !== false ? "" : null }); hud.onchange = () => save({ hud: hud.checked });
  const detail = select([["auto", "Automatic"], ["high", "High (about 380,000 faces, loads 8 MB)"], ["standard", "Standard (about 180,000 faces)"]], p.detail || "auto");
  detail.onchange = () => { save({ detail: detail.value }); toast("Brain detail applies the next time NEXUS opens."); };
  mount(body, h("div", { class: "card" }, h("h3", {}, "Presets"), field("Preset", preset),
    h("h3", { style: { marginTop: "12px" } }, "Fine tuning"),
    h("div", { class: "form" }, field("Hologram colour", color), range("glow", 0.4, 1.6, 0.05, "Glow"), range("solidity", 0.8, 2.4, 0.05, "Brain solidity"), range("density", 0.3, 2, 0.1, "Particle density"), range("speed", 0.3, 2.5, 0.1, "Dot speed (display only)"),
      range("trails", 0, 12, 1, "Trail length"), range("nodeSize", 2, 9, 0.2, "Node size"), range("linkOpacity", 0, 0.3, 0.01, "Link brightness"),
      field("Graphics quality", quality), field("Frame-rate cap", fps), field("Motion", reduced), h("label", { class: "tog" }, drift, "Camera drift (labelled as decoration)"), h("label", { class: "tog" }, labels, "Labels"),
      field("Brain detail", detail), h("label", { class: "tog" }, bloom, "Bloom (light bleeding from bright parts)"), h("label", { class: "tog" }, hud, "Telemetry ring and readouts")),
    h("p", { class: "note" }, `Current renderer: ${v.qualityLevel()} quality${v.fps ? `, about ${v.fps} frames per second` : ""}. Rendering pauses when the command view is hidden and never blocks conversations or background tasks.`)));
}

async function voice(body) {
  const st = await api().get("/api/voice");
  const s = st.settings;
  const vc = ctx.voice;
  const engine = select([["browser", "Browser voice (on this computer)"], ["elevenlabs", "ElevenLabs"]], s["voice.engine"]);
  const stt = select([["browser", "Browser recognition"], ["elevenlabs", "ElevenLabs Scribe"], ["openai", "OpenAI transcription"]], s["voice.stt"]);
  const voiceSel = select([[s["voice.voice_id"] || "", s["voice.voice_id"] ? s["voice.voice_id"] : "Load voices first"]], s["voice.voice_id"]);
  const model = input({ value: s["voice.model_id"] });
  const r = (k, min, max, step) => input({ type: "number", min, max, step, value: s[k] });
  const stab = r("voice.stability", 0, 1, 0.05), sim = r("voice.similarity", 0, 1, 0.05), speed = r("voice.speed", 0.7, 1.2, 0.05);
  const hands = h("input", { type: "checkbox", checked: vc.handsFree ? "" : null }), auto = h("input", { type: "checkbox", checked: vc.autoSpeak ? "" : null });
  const silence = input({ type: "number", min: 400, max: 4000, step: 100, value: vc.silenceMs }), thr = input({ type: "number", min: 0.005, max: 0.2, step: 0.005, value: vc.threshold });
  const load = async () => {
    const vs = await guard(() => api().get("/api/voice/voices"));
    voiceSel.replaceChildren(...vs.map((x) => h("option", { value: x.voice_id, selected: x.voice_id === s["voice.voice_id"] ? "" : null }, `${x.name} (${x.category || "voice"})`)));
    toast(`${vs.length} voices loaded`);
  };
  mount(body, h("div", { class: "card" }, h("h3", {}, "Speaking"),
    !st.elevenlabs_key ? h("p", { class: "note" }, "ElevenLabs needs a key in the Model lab. Until then the browser's own voice speaks, with lip sync from word timings.") : null,
    h("div", { class: "form" }, field("Engine", engine), field("Voice", voiceSel), h("button", { class: "btn", onclick: load, disabled: st.elevenlabs_key ? null : "" }, "Load ElevenLabs voices"), field("Model", model),
      field("Stability", stab), field("Similarity", sim), field("Speed", speed), h("label", { class: "tog" }, auto, "Speak every answer")),
    h("h3", { style: { marginTop: "12px" } }, "Listening"),
    h("div", { class: "form" }, field("Transcription", stt), h("label", { class: "tog" }, hands, "Hands-free (listen again after each answer)"), field("End of turn after silence (ms)", silence), field("Speech threshold", thr)),
    h("p", { class: "note" }, "Push to talk: hold the microphone button. Click it to toggle. Speaking while NEXUS talks stops its playback. Browser recognition in Chrome uses Google's speech service; choose ElevenLabs or OpenAI to keep that within providers you set up."),
    h("div", { class: "row" }, h("button", { class: "btn primary", onclick: async () => {
      await guard(() => api().patch("/api/settings", { "voice.engine": engine.value, "voice.stt": stt.value, "voice.voice_id": voiceSel.value, "voice.model_id": model.value, "voice.stability": parseFloat(stab.value),
        "voice.similarity": parseFloat(sim.value), "voice.speed": parseFloat(speed.value) }), "Voice saved");
      vc.handsFree = hands.checked; vc.autoSpeak = auto.checked; vc.silenceMs = parseInt(silence.value); vc.threshold = parseFloat(thr.value); vc.savePrefs();
      ctx.refresh();
    } }, "Save"), h("button", { class: "btn", onclick: () => vc.speak("Hello. This is how I sound, and how my face moves when I talk.") }, "Test voice"))));
}

async function status(body) {
  const reg = await api().get("/api/status-register");
  const order = { implemented: 0, partial: 1, not_configured: 2, blocked: 3, planned: 4 };
  const counts = reg.reduce((m, r) => ((m[r.status] = (m[r.status] || 0) + 1), m), {});
  mount(body, h("p", { class: "note" }, "What exists, what is partial, what needs configuration and what is planned. Connection rows come from real tests on this machine."),
    h("div", { class: "row" }, Object.entries(counts).sort((a, b) => order[a[0]] - order[b[0]]).map(([k, v]) => h("span", { class: "chip" }, dot(k), `${v} ${k.replace("_", " ")}`))),
    h("div", { class: "scroll", style: { maxHeight: "none" } }, table(reg.sort((a, b) => order[a.status] - order[b.status]), [["area", "Area"], ["feature", "Feature"], ["status", "Status", (r) => h("span", {}, dot(r.status), r.status.replace("_", " "))], ["note", "Note"]])));
}

async function system(body) {
  const m = await api().get("/api/system/metrics");
  const ed = await editionCard();
  const v = ctx.view;
  const gl = v && v.renderer ? v.renderer.getContext() : null;
  const dbg = gl && gl.getExtension("WEBGL_debug_renderer_info");
  const renderer = dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : gl ? gl.getParameter(gl.RENDERER) : "unavailable";
  mount(body, h("div", { class: "cards" }, ed,
    h("div", { class: "card" }, h("h3", {}, "This computer"), m.measured ? h("dl", { class: "kv" }, [["CPU", `${m.cpu_percent}% of ${m.cpu_count} cores`], ["Memory", `${m.ram_used_gb} of ${m.ram_total_gb} GB (${m.ram_percent}%)`],
      ["Disk free", `${m.disk_free_gb} GB`], ["Network", `${m.net_sent_mb} MB sent, ${m.net_recv_mb} MB received since boot`], ["NEXUS server", `${m.process_rss_mb} MB`]].flatMap(([k, val]) => [h("dt", {}, k), h("dd", {}, val)])) : h("p", { class: "note" }, m.note),
      h("p", { class: "note" }, `Measured at ${fmt.time(m.time)}.`)),
    h("div", { class: "card" }, h("h3", {}, "Graphics"), h("dl", { class: "kv" }, h("dt", {}, "Renderer"), h("dd", {}, renderer), h("dt", {}, "Quality"), h("dd", {}, v ? v.qualityLevel() : "n/a"),
      h("dt", {}, "Frame rate"), h("dd", {}, v && v.fps ? `${v.fps} fps (measured)` : "n/a")), h("p", { class: "note" }, m.gpu))));
}

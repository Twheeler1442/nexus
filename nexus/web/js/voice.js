// Voice: speaking answers (ElevenLabs with character timings, or the browser's own voices) with lip sync on the face,
// and listening (browser recognition, or recording sent to ElevenLabs Scribe or OpenAI for transcription), with
// push-to-talk, hands-free listening on a simple energy detector, and barge-in. States are shown honestly; when a
// service is missing, text entry keeps working.
import { api } from "./api.js";
import { $, toast } from "./ui.js";

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const LABEL = { idle: "Voice idle", listening: "Listening", transcribing: "Transcribing", waiting: "Waiting for the answer", speaking: "Speaking", interrupted: "Interrupted",
  muted: "Muted", disconnected: "Disconnected", error: "Voice error", unavailable: "Speech recognition unavailable here" };

export class Voice {
  constructor(ctx) {
    this.ctx = ctx;
    this.state = "idle";
    this.audio = null;
    this.handsFree = false;
    this.autoSpeak = false;
    try { const v = JSON.parse(localStorage.getItem("nexus-voice") || "{}"); this.handsFree = !!v.handsFree; this.autoSpeak = !!v.autoSpeak; this.silenceMs = v.silenceMs || 1100; this.threshold = v.threshold || 0.035; } catch { this.silenceMs = 1100; this.threshold = 0.035; }
    const mic = $("#mic-btn");
    let downAt = 0;
    mic.addEventListener("pointerdown", () => { downAt = performance.now(); if (this.state !== "listening") this.listen(); });
    mic.addEventListener("pointerup", () => { if (performance.now() - downAt > 450 && this.state === "listening") this.endListening(); });
    mic.addEventListener("click", (e) => { e.preventDefault(); if (performance.now() - downAt < 450 && this.state === "listening" && this.startedAt < downAt - 50) this.endListening(); });
  }

  savePrefs() { try { localStorage.setItem("nexus-voice", JSON.stringify({ handsFree: this.handsFree, autoSpeak: this.autoSpeak, silenceMs: this.silenceMs, threshold: this.threshold })); } catch { /* fine */ } }

  setState(s) {
    this.state = s;
    const el = $("#voice-state");
    el.dataset.state = s;
    el.textContent = LABEL[s] || s;
    $("#mic-btn").classList.toggle("live", s === "listening");
    const face = this.ctx.view && this.ctx.view.face;
    if (face) {
      if (s === "listening") face.setState("listening");
      else if (s === "speaking") face.setState("speaking");
      else if (face.state === "listening" || face.state === "speaking") face.setState("idle");
    }
  }

  settings() { return this.ctx.S.settings || {}; }

  // ---------------------------------------------------------------------------------------------- speaking
  async speak(text, { taskId, traceId } = {}) {
    this.stop();
    const clean = text.replace(/\[(doc|web|mem) ?\d+[^\]]*\]/g, "").replace(/[*#`_>]/g, "").slice(0, 4800);
    if (this.settings()["voice.engine"] === "elevenlabs") {
      this.setState("waiting");
      try {
        const r = await api.post("/api/voice/speak", { text: clean, task_id: taskId, trace_id: traceId });
        return this.playAudio(r);
      } catch (e) { toast(`ElevenLabs: ${e.message}. Using the browser voice instead.`, true); }
    }
    return this.speakBrowser(clean);
  }

  playAudio(r) {
    const bin = atob(r.audio_base64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const url = URL.createObjectURL(new Blob([bytes], { type: r.mime }));
    const audio = new Audio(url);
    this.audio = audio;
    const face = this.ctx.view && this.ctx.view.face;
    try {
      const ac = this.ac || (this.ac = new AudioContext());
      const src = ac.createMediaElementSource(audio);
      const an = ac.createAnalyser();
      an.fftSize = 512;
      src.connect(an); an.connect(ac.destination);
      const buf = new Float32Array(an.fftSize);
      const loop = () => {
        if (this.audio !== audio) return;
        an.getFloatTimeDomainData(buf);
        let s = 0; for (const v of buf) s += v * v;
        if (face) face.speakLevel(Math.min(1, Math.sqrt(s / buf.length) * 5));
        requestAnimationFrame(loop);
      };
      requestAnimationFrame(loop);
    } catch { /* lip sync falls back to the character timings */ }
    audio.onplay = () => {
      this.setState("speaking");
      if (face && r.alignment && r.alignment.chars.length) face.speakChars(r.alignment.chars, r.alignment.start, r.alignment.end, performance.now() / 1000);
    };
    audio.onended = () => { URL.revokeObjectURL(url); if (this.audio === audio) { this.audio = null; face && face.stopSpeaking(); this.setState("idle"); if (this.handsFree) this.listen(); } };
    return audio.play().catch((e) => { toast(`Could not play audio: ${e.message}`, true); this.setState("idle"); });
  }

  speakBrowser(text) {
    if (!("speechSynthesis" in window)) { toast("This browser has no speech synthesis; set up ElevenLabs in Settings for voice.", true); return; }
    const u = new SpeechSynthesisUtterance(text);
    u.rate = this.settings()["voice.speed"] || 1;
    const face = this.ctx.view && this.ctx.view.face;
    u.onstart = () => this.setState("speaking");
    u.onboundary = (e) => {
      // the browser reports word boundaries only: spread that word's letters over its likely duration
      if (!face) return;
      const word = text.slice(e.charIndex, e.charIndex + (e.charLength || (text.slice(e.charIndex).match(/^\S+/) || [""])[0].length));
      const per = 0.075 / (u.rate || 1);
      const t0 = performance.now() / 1000;
      face.speakChars([...word], [...word].map((_, i) => i * per), [...word].map((_, i) => (i + 1) * per), t0);
    };
    u.onend = () => { face && face.stopSpeaking(); if (this.state === "speaking") this.setState("idle"); if (this.handsFree) this.listen(); };
    this.utter = u;
    speechSynthesis.speak(u);
  }

  stop() {
    const was = this.state === "speaking";
    if (this.audio) { this.audio.pause(); this.audio = null; }
    if ("speechSynthesis" in window && speechSynthesis.speaking) speechSynthesis.cancel();
    const face = this.ctx.view && this.ctx.view.face;
    face && face.stopSpeaking();
    if (was) this.setState("interrupted");
  }

  // --------------------------------------------------------------------------------------------- listening
  async listen() {
    if (this.state === "speaking") this.stop(); // barge-in
    this.startedAt = performance.now();
    const engine = this.settings()["voice.stt"] || "browser";
    if (engine === "browser") {
      if (!SR) { this.setState("unavailable"); toast("This browser has no speech recognition. Choose ElevenLabs or OpenAI transcription in Settings, or type.", true); return; }
      const rec = new SR();
      rec.continuous = this.handsFree;
      rec.interimResults = true;
      rec.lang = navigator.language || "en-US";
      let finalText = "";
      rec.onresult = (e) => {
        let interim = "";
        for (let i = e.resultIndex; i < e.results.length; i++) {
          const r = e.results[i];
          if (r.isFinal) finalText += r[0].transcript; else interim += r[0].transcript;
        }
        $("#msg").value = (finalText + interim).trim();
        clearTimeout(this.silenceTimer);
        if (this.handsFree) this.silenceTimer = setTimeout(() => rec.stop(), this.silenceMs);
      };
      rec.onerror = (e) => { this.setState(e.error === "not-allowed" ? "muted" : "error"); if (e.error === "not-allowed") toast("Microphone permission was denied.", true); };
      rec.onend = () => {
        this.rec = null;
        const text = $("#msg").value.trim();
        if (this.state === "listening") this.setState("idle");
        if (text) this.ctx.command.send(text);
      };
      this.rec = rec;
      rec.start();
      this.setState("listening");
      return;
    }
    // record and send to the server for transcription
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: { noiseSuppression: true, echoCancellation: true } }); } catch { this.setState("muted"); toast("Microphone permission was denied.", true); return; }
    const mr = new MediaRecorder(stream);
    const chunks = [];
    mr.ondataavailable = (e) => chunks.push(e.data);
    mr.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      this.vad && this.vad();
      this.setState("transcribing");
      const fd = new FormData();
      fd.append("file", new Blob(chunks, { type: mr.mimeType || "audio/webm" }), "speech.webm");
      fd.append("engine", engine);
      try {
        const r = await api.upload("/api/voice/transcribe", fd);
        this.setState("idle");
        if (r.text.trim()) this.ctx.command.send(r.text.trim());
      } catch (e) { this.setState("error"); toast(`Transcription failed: ${e.message}`, true); }
    };
    this.mr = mr;
    mr.start();
    this.setState("listening");
    if (this.handsFree) this.vad = this.detectSilence(stream, () => mr.state === "recording" && mr.stop());
  }

  endListening() {
    clearTimeout(this.silenceTimer);
    if (this.rec) this.rec.stop();
    if (this.mr && this.mr.state === "recording") this.mr.stop();
  }

  detectSilence(stream, onSilence) {
    // energy-based end-of-turn: brief pauses (under silenceMs) do not end the turn
    const ac = this.ac || (this.ac = new AudioContext());
    const src = ac.createMediaStreamSource(stream);
    const an = ac.createAnalyser();
    an.fftSize = 1024;
    src.connect(an);
    const buf = new Float32Array(an.fftSize);
    let quietSince = null, spoke = false, live = true;
    const tick = () => {
      if (!live) return;
      an.getFloatTimeDomainData(buf);
      let s = 0; for (const v of buf) s += v * v;
      const rms = Math.sqrt(s / buf.length);
      const now = performance.now();
      if (rms > this.threshold) { spoke = true; quietSince = null; } else if (spoke) { quietSince ??= now; if (now - quietSince > this.silenceMs) { live = false; onSilence(); return; } }
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
    return () => { live = false; src.disconnect(); };
  }
}

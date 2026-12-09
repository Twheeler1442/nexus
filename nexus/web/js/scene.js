// The holographic command view: one renderer, ten view modes, an event pipeline into the brain, face and observatory,
// picking for the inspector, labels, presets and adaptive quality. Rendering pauses when the view is hidden.
import * as THREE from "../vendor/three.module.min.js";
import { OrbitControls } from "../vendor/OrbitControls.js";
import { Brain, loadBrain } from "./brain.js";
import { Face, loadFace } from "./face.js";
import { Graph3D } from "./graph3d.js";
import { Network } from "./network.js";
import { COLORS, category, regionsFor } from "./palette.js";

export const MODES = [["face", "Face"], ["head", "Head"], ["brain", "Brain"], ["split", "Split"], ["observatory", "Observatory"], ["cooperation", "Cooperation"],
  ["diagnostic", "Diagnostic"], ["exploded", "Exploded"], ["graph", "Knowledge graph"]];

export const PRESETS = {
  "Neural laboratory": { base: "#6fd9ff", density: 1, speed: 1, trails: 6, nodeSize: 4.6, linkOpacity: 0.08, glow: 1, drift: true },
  "Intelligence command center": { base: "#7aa8ff", density: 1.25, speed: 1.2, trails: 8, nodeSize: 5, linkOpacity: 0.1, glow: 1.15, drift: true },
  "Cybernetic interface": { base: "#b494ff", density: 1, speed: 1, trails: 5, nodeSize: 4.4, linkOpacity: 0.12, glow: 1.1, drift: true },
  "Scientific research station": { base: "#bfeaff", density: 0.8, speed: 0.8, trails: 4, nodeSize: 4, linkOpacity: 0.06, glow: 0.85, drift: false },
  "Deep space hologram": { base: "#5fe0d0", density: 1.5, speed: 1, trails: 10, nodeSize: 5.4, linkOpacity: 0.07, glow: 1.25, drift: true },
  "Minimalist workspace": { base: "#9fb3c8", density: 0.5, speed: 1, trails: 2, nodeSize: 3.6, linkOpacity: 0.04, glow: 0.7, drift: false },
  "Diagnostic mode": { base: "#48e0ff", density: 0.8, speed: 1, trails: 3, nodeSize: 4, linkOpacity: 0.14, glow: 0.9, drift: false, mode: "diagnostic" },
};
export const DEFAULT_PREFS = { preset: "Neural laboratory", ...PRESETS["Neural laboratory"], quality: "auto", fpsCap: 60, reduced: null, labels: true };

const CAMS = {
  face: [[0, 0.1, 4.6], [0, 0.02, 0]], head: [[3.4, 0.85, 4.1], [0, 0.12, -0.35]], brain: [[2.9, 1.1, 2.9], [0, 0, 0]], split: [[0, 0.1, 5.4], [0, 0.02, 0]],
  observatory: [[0, 1.9, 7.4], [0, 0.1, 0]], cooperation: [[0, 2.4, 6.2], [0, 0.4, 0]], diagnostic: [[3.5, 0.85, 2.1], [0, 0, 0]], exploded: [[3.5, 1.5, 3.6], [0, -0.05, 0]],
  graph: [[0, 0.4, 4.2], [0, 0, 0]],
};

export class View {
  constructor(canvas, labelsEl) {
    this.canvas = canvas;
    this.labelsEl = labelsEl;
    this.mode = "head";
    this.prefs = { ...DEFAULT_PREFS };
    this.active = true;
    this.listeners = {};
    this.mql = window.matchMedia("(prefers-reduced-motion: reduce)");
  }

  get reduced() { return this.prefs.reduced === null ? this.mql.matches : !!this.prefs.reduced; }

  async init(providers, progress = () => {}) {
    const r = new THREE.WebGLRenderer({ canvas: this.canvas, antialias: true, alpha: true, powerPreference: "high-performance" });
    r.setClearColor(0x000000, 0);
    this.renderer = r;
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(34, 1, 0.05, 60);
    this.camera2 = new THREE.PerspectiveCamera(34, 1, 0.05, 60);
    this.controls = new OrbitControls(this.camera, this.canvas);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.minDistance = 0.9;
    this.controls.maxDistance = 12;
    this.controls.autoRotateSpeed = 0.35;
    this.renderer.info.autoReset = true;
    progress(0.15, "Loading the brain");
    this.brain = new Brain(await loadBrain("assets/brain.bin"), this.qualityLevel());
    progress(0.55, "Loading the face");
    this.face = new Face(await loadFace("assets/face.bin"));
    progress(0.75, "Building the observatory");
    this.network = new Network({ providers, density: this.prefs.density });
    this.graph = new Graph3D();
    this.floor = this.buildFloor();
    this.field = this.buildField();
    this.headRoot = new THREE.Group();
    this.headRoot.add(this.face.group);
    this.scene.add(this.headRoot, this.brain.group, this.network.group, this.graph.group, this.floor, this.field);
    this.clock = new THREE.Clock();
    this.frames = [];
    this.lastFrame = 0;
    this.labelT = 0;
    this.labelPool = [];
    this.pointer = new THREE.Vector2();
    this.raycaster = new THREE.Raycaster();
    this.resize();
    new ResizeObserver(() => this.resize()).observe(this.canvas.parentElement);
    this.canvas.addEventListener("pointermove", (e) => this.onPointer(e));
    this.canvas.addEventListener("click", (e) => this.onClick(e));
    document.addEventListener("visibilitychange", () => { if (!document.hidden) this.kick(); });
    this.applyPrefs();
    this.setMode(this.mode, true);
    progress(1, "Ready");
    this.kick();
  }

  on(name, fn) { (this.listeners[name] ||= []).push(fn); }
  emit(name, v) { for (const fn of this.listeners[name] || []) fn(v); }

  qualityLevel() {
    if (this.prefs.quality !== "auto") return this.prefs.quality;
    return this.autoQuality || (window.devicePixelRatio > 1.5 ? "high" : "medium");
  }

  buildFloor() {
    const g = new THREE.Group();
    const mat = new THREE.LineBasicMaterial({ color: "#48e0ff", transparent: true, opacity: 0.07, blending: THREE.AdditiveBlending, depthWrite: false });
    for (const r of [0.6, 1.0, 1.5, 2.1, 2.8, 3.6]) {
      const pts = [];
      for (let i = 0; i <= 96; i++) { const a = (i / 96) * Math.PI * 2; pts.push(new THREE.Vector3(Math.cos(a) * r, 0, Math.sin(a) * r)); }
      g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), mat));
    }
    for (let i = 0; i < 24; i++) {
      const a = (i / 24) * Math.PI * 2;
      g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(Math.cos(a) * 0.6, 0, Math.sin(a) * 0.6), new THREE.Vector3(Math.cos(a) * 3.6, 0, Math.sin(a) * 3.6)]), mat));
    }
    g.position.y = -1.3;
    return g;
  }

  buildField() {
    const n = 1400, p = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const u = Math.random() * 2 - 1, th = Math.random() * Math.PI * 2, s = Math.sqrt(1 - u * u), r = 6 + Math.random() * 5;
      p.set([s * Math.cos(th) * r, u * r * 0.6, s * Math.sin(th) * r], i * 3);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(p, 3));
    return new THREE.Points(g, new THREE.PointsMaterial({ color: "#3b6f8f", size: 0.025, transparent: true, opacity: 0.5, depthWrite: false }));
  }

  // ------------------------------------------------------------------------------------------------- modes
  setMode(mode, instant = false) {
    this.mode = mode;
    const m = mode;
    const b = this.brain.group, f = this.face, n = this.network;
    this.face.group.visible = ["face", "head", "split"].includes(m);
    f.cranium.visible = m === "face" || m === "head";
    f.setOpacity((m === "head" ? 0.6 : 1) * this.prefs.glow);
    f.setWireframe(m === "diagnostic");
    b.visible = ["head", "brain", "split", "diagnostic", "exploded"].includes(m);
    if (m === "head") { b.position.set(0, 0.23, -0.35); b.scale.setScalar(0.92); } else {
      const s = 1.25;
      b.scale.setScalar(s);
      b.position.copy(this.brain.center).multiplyScalar(-s);
    }
    this.brain.setExploded(m === "exploded");
    this.brain.setSection(m === "diagnostic");
    this.brain.setOpacity((m === "head" ? 0.75 : 1) * this.prefs.glow);
    n.group.visible = ["head", "brain", "observatory", "cooperation", "diagnostic", "split"].includes(m);
    n.setLayout(m === "observatory" ? "observatory" : m === "cooperation" ? "cooperation" : "anatomical", b);
    this.graph.group.visible = m === "graph";
    this.floor.visible = m !== "graph";
    this.field.visible = ["observatory", "cooperation", "graph"].includes(m);
    if (m === "graph") this.emit("needGraph");
    const [p, t] = CAMS[m] || CAMS.head;
    this.flyTo(new THREE.Vector3(...p), new THREE.Vector3(...t), instant);
    this.emit("mode", m);
    this.kick();
  }

  flyTo(pos, target, instant) {
    if (instant || this.reduced) { this.camera.position.copy(pos); this.controls.target.copy(target); this.fly = null; return; }
    this.fly = { p0: this.camera.position.clone(), t0: this.controls.target.clone(), p1: pos, t1: target, k: 0 };
  }

  resetCamera() { const [p, t] = CAMS[this.mode]; this.flyTo(new THREE.Vector3(...p), new THREE.Vector3(...t)); }

  // ------------------------------------------------------------------------------------------------ prefs
  applyPrefs(p = {}) {
    Object.assign(this.prefs, p);
    const q = this.qualityLevel();
    const pr = Math.min(window.devicePixelRatio || 1, q === "low" ? 1 : q === "medium" ? 1.5 : 2);
    this.renderer.setPixelRatio(pr);
    this.applyPixel();
    this.brain.setColor(this.prefs.base);
    this.face.setColor(this.prefs.base);
    if (this.network.density !== this.prefs.density || this.network.trail !== this.prefs.trails) {
      this.network.density = this.prefs.density; this.network.trail = this.prefs.trails; this.network.build();
      if (this.mode) this.network.setLayout(this.network.layout, this.brain.group);
    }
    this.network.speed = this.prefs.speed;
    this.network.setNodeSize(this.prefs.nodeSize);
    this.network.setLinkOpacity(this.prefs.linkOpacity);
    this.controls.autoRotate = !!this.prefs.drift && !this.reduced;
    if (this.mode) this.setMode(this.mode, true);
    this.emit("prefs", this.prefs);
  }

  setPixels() {
    const v = this.pixel || 1;
    this.brain.setPixel(v); this.face.setPixel(v); this.network.setPixel(v); this.graph.setPixel(v);
  }

  setProviders(providers) {
    this.network.providers = providers;
    this.network.build();
    this.network.setLayout(this.network.layout, this.brain.group);
  }

  // ------------------------------------------------------------------------------------------------ events
  onEvent(ev, opts = {}) {
    if (!this.network) return;
    const cat = category(ev);
    this.network.onEvent(ev, opts);
    const regions = regionsFor(ev);
    if (regions.length) this.brain.light(regions, COLORS[cat] || COLORS.general, cat === "error" ? 0.9 : 0.55, ev);
    if (cat === "error" && ev.type.startsWith("task.")) { this.face.setState("error"); setTimeout(() => this.face.state === "error" && this.face.setState("idle"), 1600); }
    this.kick();
  }
  onFlow(msg) { if (this.network) { this.network.onFlow(msg); this.brain.light(["temporal"], COLORS.language, 0.15); this.kick(); } }

  // ------------------------------------------------------------------------------------------------- input
  resize() {
    const el = this.canvas.parentElement;
    const w = el.clientWidth, h = el.clientHeight;
    if (!w || !h || !this.renderer) return;
    this.renderer.setSize(w, h, false);
    this.w = w; this.h = h;
    const split = this.mode === "split";
    this.camera.aspect = (split ? w / 2 : w) / h;
    this.camera.updateProjectionMatrix();
    this.camera2.aspect = w / 2 / h;
    this.camera2.updateProjectionMatrix();
    this.applyPixel();
    this.kick();
  }
  applyPixel() {
    // point sprites are sized in world units: this is the projection scale (pixels per unit at distance 1), times a unit
    const pr = this.renderer.getPixelRatio();
    this.pixel = ((this.h || this.canvas.clientHeight || 600) * pr * 0.5) / Math.tan(THREE.MathUtils.degToRad(17)) * 0.0026;
    this.setPixels();
  }

  onPointer(e) {
    const r = this.canvas.getBoundingClientRect();
    this.pointer.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    this.face.lookAt(this.pointer.x, this.pointer.y);
  }

  onClick(e) {
    if (this.dragged) return;
    const r = this.canvas.getBoundingClientRect();
    const p = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    this.raycaster.setFromCamera(p, this.camera);
    if (this.mode === "graph") {
      const n = this.graph.pick(this.raycaster.ray);
      if (n) this.emit("pick", { kind: "graph", node: n });
      return;
    }
    if (this.network.group.visible) {
      const c = this.network.pick(this.raycaster.ray);
      if (c) { this.emit("pick", { kind: "cluster", cluster: c, history: this.network.history.get(c.id) || [] }); return; }
    }
    if (this.brain.group.visible) {
      const meshes = Object.values(this.brain.parts).map((h) => h.userData.mesh);
      const hit = this.raycaster.intersectObjects(meshes, false)[0];
      if (hit) {
        const region = this.brain.regionAt(hit);
        const i = region ? ["prefrontal", "motor", "parietal", "temporal", "occipital", "cerebellum", "brainstem", "corpus_callosum", "thalamus", "hippocampus", "amygdala"].indexOf(region) : -1;
        this.emit("pick", { kind: "region", region, history: i >= 0 ? this.brain.lastLit[i] : [] });
      }
    }
  }

  // -------------------------------------------------------------------------------------------------- loop
  setInset(px) { this.inset = px; this.kick(); }
  setActive(on) { this.active = on; if (on) { this.resize(); this.kick(); } }
  kick() { if (!this.raf && this.active && !document.hidden && this.renderer) this.raf = requestAnimationFrame((t) => this.frame(t)); }

  frame(now) {
    this.raf = 0;
    if (!this.active || document.hidden) return;
    const cap = this.prefs.fpsCap || 60;
    if (now - this.lastFrame < 1000 / cap - 2) { this.kick(); return; }
    const dt = Math.min(0.05, (now - (this.lastFrame || now)) / 1000 || 0.016);
    this.lastFrame = now;
    const t = this.clock.getElapsedTime();
    const red = this.reduced;
    if (this.fly) {
      this.fly.k = Math.min(1, this.fly.k + dt * 1.25);
      const e = 1 - (1 - this.fly.k) ** 3;
      this.camera.position.lerpVectors(this.fly.p0, this.fly.p1, e);
      this.controls.target.lerpVectors(this.fly.t0, this.fly.t1, e);
      if (this.fly.k >= 1) this.fly = null;
    }
    this.controls.update();
    this.brain.update(dt, t, red);
    this.face.update(dt, t, red);
    this.network.update(dt, t, red);
    this.graph.update(dt);
    this.render();
    this.labelT -= dt;
    if (this.labelT <= 0) { this.labelT = 0.07; this.drawLabels(); }
    this.adapt(dt);
    this.kick();
  }

  render() {
    const r = this.renderer;
    if (this.mode !== "split") {
      r.setScissorTest(false);
      r.setViewport(0, 0, this.w, this.h);
      // keep the object centred in the part of the stage the transcript does not cover
      const d = this.inset || 0;
      if (d > 0 && this.w > 700) { this.camera.aspect = (this.w + d) / this.h; this.camera.setViewOffset(this.w + d, this.h, 0, 0, this.w, this.h); }
      else { this.camera.aspect = this.w / this.h; this.camera.clearViewOffset(); }
      this.camera.updateProjectionMatrix();
      r.render(this.scene, this.camera);
      return;
    }
    this.camera.clearViewOffset();
    // split the part of the stage the transcript leaves visible
    const x0 = this.inset && this.w > 700 ? this.inset : 0;
    const half = Math.floor((this.w - x0) / 2);
    this.camera.clearViewOffset();
    r.setScissorTest(true);
    // left: the face, front on
    this.camera.aspect = half / this.h; this.camera.updateProjectionMatrix();
    const vis = { b: this.brain.group.visible, n: this.network.group.visible };
    this.brain.group.visible = false; this.network.group.visible = false; this.face.group.visible = true;
    r.setScissor(x0, 0, half, this.h); r.setViewport(x0, 0, half, this.h);
    r.render(this.scene, this.camera);
    // right: the brain and its modules, from a fixed three-quarter view that follows the left camera's orbit
    this.face.group.visible = false; this.brain.group.visible = true; this.network.group.visible = true;
    const dir = this.camera.position.clone().sub(this.controls.target).normalize();
    const rot = new THREE.Vector3(dir.x * Math.cos(0.8) - dir.z * Math.sin(0.8), dir.y + 0.15, dir.x * Math.sin(0.8) + dir.z * Math.cos(0.8)).normalize();
    const c = new THREE.Vector3(0, 0.23, -0.35);
    this.camera2.aspect = half / this.h; this.camera2.updateProjectionMatrix();
    this.camera2.position.copy(c).addScaledVector(rot, 5.6);
    this.camera2.lookAt(c);
    r.setScissor(x0 + half, 0, this.w - x0 - half, this.h); r.setViewport(x0 + half, 0, this.w - x0 - half, this.h);
    r.render(this.scene, this.camera2);
    this.face.group.visible = true; this.brain.group.visible = vis.b; this.network.group.visible = vis.n;
    r.setScissorTest(false);
  }

  adapt(dt) {
    if (this.prefs.quality !== "auto") return;
    this.frames.push(dt);
    if (this.frames.length < 90) return;
    const avg = this.frames.reduce((a, b) => a + b, 0) / this.frames.length;
    this.frames = [];
    const q = this.qualityLevel();
    const cap = 1 / (this.prefs.fpsCap || 60);
    if (avg > Math.max(0.03, cap * 1.6) && q !== "low") {
      this.autoQuality = q === "high" ? "medium" : "low";
      this.applyPrefs();
      this.emit("quality", this.autoQuality);
    }
    this.fps = Math.round(1 / avg);
  }

  drawLabels() {
    if (!this.prefs.labels) { this.labelsEl.replaceChildren(); return; }
    const items = [];
    const w = this.mode === "split" ? this.w / 2 : this.w;
    if (this.mode === "graph") items.push(...this.graph.labels(this.camera, this.w, this.h));
    else if (this.network.group.visible && this.mode !== "split") items.push(...this.network.labels(this.camera, w, this.h).filter((l) => this.mode !== "head" || !l.dim || l.id === "orchestrator"));
    if (["diagnostic", "exploded"].includes(this.mode)) {
      const v = new THREE.Vector3();
      for (const [region, c] of Object.entries(this.brain.regionCenters)) {
        v.copy(c).applyMatrix4(this.brain.parts[this.partOf(region)]?.matrixWorld || this.brain.group.matrixWorld).project(this.camera);
        if (v.z > 1) continue;
        const i = ["prefrontal", "motor", "parietal", "temporal", "occipital", "cerebellum", "brainstem", "corpus_callosum", "thalamus", "hippocampus", "amygdala"].indexOf(region);
        items.push({ x: (v.x * 0.5 + 0.5) * this.w, y: (-v.y * 0.5 + 0.5) * this.h, text: region.replace("_", " "), sub: this.brain.act[i] > 0.05 ? "active" : "", region: true });
      }
    }
    while (this.labelPool.length < items.length) { const d = document.createElement("div"); d.className = "lbl"; this.labelsEl.append(d); this.labelPool.push(d); }
    this.labelPool.forEach((d, i) => {
      const it = items[i];
      if (!it) { d.style.display = "none"; return; }
      d.style.display = "";
      d.style.left = `${it.x}px`; d.style.top = `${it.y}px`;
      d.className = "lbl" + (it.dim ? " dim" : "") + (it.region ? " region" : "");
      if (d._t !== it.text + (it.sub || "")) { d._t = it.text + (it.sub || ""); d.innerHTML = ""; d.append(it.text); if (it.sub) { const s = document.createElement("small"); s.textContent = it.sub; d.append(s); } }
    });
  }

  partOf(region) {
    if (["corpus_callosum", "thalamus", "hippocampus", "amygdala", "cerebellum", "brainstem"].includes(region)) return region;
    return "left";
  }
}

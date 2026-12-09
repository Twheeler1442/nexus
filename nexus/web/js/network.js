// The neural observatory: one cluster of nodes per module (orchestrator, each provider, memory, profile, database...),
// luminous trunks between the modules that talk to each other, and dots that travel along a trunk only when an event
// says data moved that way. Dot colour is the event's category, dot count grows with the log of the payload, hollow
// dots come from the labelled test fixture. Idle modules stay dim. The only motion without an event is the optional
// camera drift, which the legend names.
import * as THREE from "../vendor/three.module.min.js";
import { Brain } from "./brain.js";
import { COLORS, INTERNAL, category, hexToRgb, moduleLabel } from "./palette.js";

const MAXC = 32;
const NVERT = /* glsl */ `
attribute float cid; attribute float seed;
uniform float uAct[${MAXC}]; uniform vec3 uCol[${MAXC}]; uniform float uErr[${MAXC}]; uniform float uDim[${MAXC}];
uniform float uSize; uniform float uPixel; uniform float uTime;
varying vec3 vC; varying float vA;
void main() {
  int i = int(cid + 0.5);
  float a = uAct[i];
  vec4 mv = modelViewMatrix * vec4(position, 1.0);
  vec3 base = mix(vec3(0.5, 0.7, 0.86), uCol[i], 0.6 + 0.4 * a);
  vC = mix(base, vec3(1.0, 0.3, 0.36), uErr[i]);
  float flick = 0.75 + 0.25 * fract(seed * 91.7 + floor(uTime * 8.0 * a) * 0.37);
  vA = (0.42 + 0.58 * a * flick) * uDim[i];
  gl_PointSize = uSize * uPixel * (0.55 + 0.9 * fract(seed * 13.1)) * (1.0 + 0.8 * a) / -mv.z;
  gl_Position = projectionMatrix * mv;
}`;
const NFRAG = /* glsl */ `
varying vec3 vC; varying float vA;
void main() {
  vec2 c = gl_PointCoord - 0.5; float d = dot(c, c);
  if (d > 0.25) discard;
  gl_FragColor = vec4(vC, vA * (1.0 - d * 4.0));
}`;
const DVERT = /* glsl */ `
attribute vec3 color; attribute float size; attribute float alpha; attribute float ring;
uniform float uPixel;
varying vec3 vC; varying float vA; varying float vR;
void main() {
  vec4 mv = modelViewMatrix * vec4(position, 1.0);
  vC = color; vA = alpha; vR = ring;
  gl_PointSize = size * uPixel / -mv.z;
  gl_Position = projectionMatrix * mv;
}`;
const DFRAG = /* glsl */ `
varying vec3 vC; varying float vA; varying float vR;
void main() {
  vec2 c = gl_PointCoord - 0.5; float d = sqrt(dot(c, c));
  if (d > 0.5 || vA <= 0.0) discard;
  float body = vR > 0.5 ? smoothstep(0.30, 0.36, d) * (1.0 - smoothstep(0.44, 0.5, d)) : 1.0 - smoothstep(0.0, 0.5, d);
  float core = vR > 0.5 ? 0.0 : (1.0 - smoothstep(0.0, 0.16, d));
  gl_FragColor = vec4(vC * (1.0 + core), vA * (body + core * 0.6));
}`;

function bez(a, b, c, d, t, out) {
  const u = 1 - t;
  return out.set(
    u * u * u * a.x + 3 * u * u * t * b.x + 3 * u * t * t * c.x + t * t * t * d.x,
    u * u * u * a.y + 3 * u * u * t * b.y + 3 * u * t * t * c.y + t * t * t * d.y,
    u * u * u * a.z + 3 * u * u * t * b.z + 3 * u * t * t * c.z + t * t * t * d.z,
  );
}

const EXTRA_TRUNKS = [["memory", "vector"], ["documents", "vector"], ["profile", "vector"], ["profile", "memory"], ["research", "documents"], ["research", "database"],
  ["documents", "database"], ["speech", "ui"], ["router", "orchestrator"], ["budget", "orchestrator"], ["approvals", "orchestrator"], ["ui", "orchestrator"]];
// where each module sits inside the brain (MNI millimetres), following the specification's region table
const ANAT = {
  orchestrator: [0, 42, 30], router: [24, 50, 8], approvals: [-24, 50, 8], budget: [0, -28, -32], memory: [-28, -24, -12], vector: [28, -24, -12],
  profile: [-22, -4, -20], documents: [-54, -18, -10], speech: [54, -18, -4], database: [34, -56, 46], research: [-34, -56, 46], compute: [0, -64, -34],
};

export class Network {
  constructor({ providers = [], density = 1 }) {
    this.group = new THREE.Group();
    this.group.name = "network";
    this.providers = providers;
    this.density = density;
    this.filter = null; // null = everything; otherwise a Set of categories
    this.activeOnly = false;
    this.speed = 1;
    this.trail = 6;
    this.clusters = [];
    this.byId = new Map();
    this.trunks = new Map();
    this.dots = [];
    this.history = new Map(); // module id -> recent events
    this.layout = "observatory";
    this.transition = 1;
    this.tmp = new THREE.Vector3();
    this.build();
  }

  ids() {
    const prov = this.providers.filter((p) => p.chat !== false && p.provider_id !== "elevenlabs").map((p) => "provider:" + p.provider_id);
    return [...INTERNAL, ...prov].slice(0, MAXC);
  }

  build() {
    for (const c of [...this.group.children]) this.group.remove(c);
    this.clusters = [];
    this.byId.clear();
    this.trunks.clear();
    const ids = this.ids();
    const total = Math.round(3600 * this.density);
    const weight = (id) => (id === "orchestrator" ? 5 : id.startsWith("provider:") ? 2.4 : id === "ui" ? 1 : 1.6);
    const wsum = ids.reduce((s, id) => s + weight(id), 0);
    ids.forEach((id, i) => {
      const p = id.startsWith("provider:") ? this.providers.find((x) => "provider:" + x.provider_id === id) : null;
      const color = id === "orchestrator" ? COLORS.general : id.startsWith("provider:") ? COLORS.language : id === "memory" || id === "vector" || id === "profile" ? COLORS.memory
        : id === "research" ? COLORS.search : id === "database" || id === "documents" || id === "compute" ? COLORS.analysis : id === "speech" ? COLORS.voice
        : id === "approvals" || id === "budget" ? COLORS.approval : id === "router" ? COLORS.planning : COLORS.synthesis;
      const count = Math.max(40, Math.round((total * weight(id)) / wsum));
      const radius = id === "orchestrator" ? 0.36 : id.startsWith("provider:") ? 0.24 : 0.16;
      const off = new Float32Array(count * 3);
      for (let k = 0; k < count; k++) {
        // a dense core and filament-like arms
        const u = Math.random() * 2 - 1, th = Math.random() * Math.PI * 2, s = Math.sqrt(1 - u * u);
        const r = radius * Math.pow(Math.random(), 0.7);
        const arm = Math.random() < 0.3 ? 1.6 : 1;
        off[k * 3] = s * Math.cos(th) * r * arm; off[k * 3 + 1] = u * r * (arm > 1 ? 0.5 : 1); off[k * 3 + 2] = s * Math.sin(th) * r * arm;
      }
      const c = { id, index: i, label: moduleLabel(id, this.providers), color, rgb: hexToRgb(color), count, radius, off, center: new THREE.Vector3(),
        from: new THREE.Vector3(), to: new THREE.Vector3(), act: 0, err: 0, idle: p ? !(p.enabled && (p.has_key || !p.needs_key)) : false, provider: p, events: 0, last: null };
      this.clusters.push(c);
      this.byId.set(id, c);
    });
    const n = this.clusters.reduce((s, c) => s + c.count, 0);
    const pos = new Float32Array(n * 3), cid = new Float32Array(n), seed = new Float32Array(n);
    let k = 0;
    for (const c of this.clusters) { c.start = k; for (let j = 0; j < c.count; j++, k++) { cid[k] = c.index; seed[k] = Math.random(); } }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    g.setAttribute("cid", new THREE.BufferAttribute(cid, 1));
    g.setAttribute("seed", new THREE.BufferAttribute(seed, 1));
    this.uniforms = { uAct: { value: new Float32Array(MAXC) }, uCol: { value: Array.from({ length: MAXC }, () => new THREE.Color()) }, uErr: { value: new Float32Array(MAXC) },
      uDim: { value: new Float32Array(MAXC).fill(1) }, uSize: { value: 2.4 }, uPixel: { value: 1 }, uTime: { value: 0 } };
    this.clusters.forEach((c) => this.uniforms.uCol.value[c.index].set(c.color));
    this.nodes = new THREE.Points(g, new THREE.ShaderMaterial({ vertexShader: NVERT, fragmentShader: NFRAG, uniforms: this.uniforms, transparent: true, depthWrite: false,
      blending: THREE.AdditiveBlending }));
    this.nodes.frustumCulled = false;
    this.group.add(this.nodes);
    // filaments inside each cluster: each node joined to its nearest neighbour
    const pairs = [];
    for (const c of this.clusters) {
      for (let a = 0; a < c.count; a += 2) {
        let best = -1, bd = 1e9;
        for (let b = 0; b < c.count; b++) {
          if (b === a) continue;
          const dx = c.off[a * 3] - c.off[b * 3], dy = c.off[a * 3 + 1] - c.off[b * 3 + 1], dz = c.off[a * 3 + 2] - c.off[b * 3 + 2];
          const d = dx * dx + dy * dy + dz * dz;
          if (d < bd) { bd = d; best = b; }
        }
        if (best >= 0) pairs.push(c.start + a, c.start + best);
      }
    }
    const lg = new THREE.BufferGeometry();
    lg.setAttribute("position", g.getAttribute("position"));
    lg.setIndex(pairs);
    this.filaments = new THREE.LineSegments(lg, new THREE.LineBasicMaterial({ color: "#3fb6dd", transparent: true, opacity: 0.08, blending: THREE.AdditiveBlending, depthWrite: false }));
    this.filaments.frustumCulled = false;
    this.group.add(this.filaments);
    // trunks
    const pairsT = this.clusters.filter((c) => c.id !== "orchestrator").map((c) => [c.id, "orchestrator"]);
    for (const [a, b] of EXTRA_TRUNKS) if (this.byId.has(a) && this.byId.has(b) && !pairsT.some(([x, y]) => (x === a && y === b) || (x === b && y === a))) pairsT.push([a, b]);
    for (const [a, b] of pairsT) this.addTrunk(a, b);
    // dot pool
    this.POOL = 900;
    const T = this.trail + 1;
    const dp = new Float32Array(this.POOL * T * 3), dc = new Float32Array(this.POOL * T * 3), ds = new Float32Array(this.POOL * T), da = new Float32Array(this.POOL * T),
      dr = new Float32Array(this.POOL * T);
    const dg = new THREE.BufferGeometry();
    dg.setAttribute("position", new THREE.BufferAttribute(dp, 3));
    dg.setAttribute("color", new THREE.BufferAttribute(dc, 3));
    dg.setAttribute("size", new THREE.BufferAttribute(ds, 1));
    dg.setAttribute("alpha", new THREE.BufferAttribute(da, 1));
    dg.setAttribute("ring", new THREE.BufferAttribute(dr, 1));
    this.dotUniforms = { uPixel: { value: 1 } };
    this.dotPoints = new THREE.Points(dg, new THREE.ShaderMaterial({ vertexShader: DVERT, fragmentShader: DFRAG, uniforms: this.dotUniforms, transparent: true,
      depthWrite: false, blending: THREE.AdditiveBlending }));
    this.dotPoints.frustumCulled = false;
    this.dotPoints.renderOrder = 10;
    this.group.add(this.dotPoints);
    this.applyLayout(true);
  }

  addTrunk(a, b) {
    const strands = [];
    const mat = new THREE.LineBasicMaterial({ color: "#4fc9ee", transparent: true, opacity: 0.1, blending: THREE.AdditiveBlending, depthWrite: false });
    for (let s = 0; s < 4; s++) {
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(41 * 3), 3));
      const line = new THREE.Line(g, mat);
      line.frustumCulled = false;
      this.group.add(line);
      strands.push({ line, jitter: new THREE.Vector3((Math.random() - 0.5) * 0.12, (Math.random() - 0.5) * 0.12, (Math.random() - 0.5) * 0.12) });
    }
    const t = { a, b, strands, mat, act: 0, ctrl: [new THREE.Vector3(), new THREE.Vector3(), new THREE.Vector3(), new THREE.Vector3()] };
    this.trunks.set(`${a}|${b}`, t);
    return t;
  }

  trunk(a, b) {
    const t = this.trunks.get(`${a}|${b}`);
    if (t) return { t, dir: 1 };
    const r = this.trunks.get(`${b}|${a}`);
    return r ? { t: r, dir: -1 } : null;
  }

  // ------------------------------------------------------------------------------------------------ layouts
  setLayout(name, brainGroup) {
    this.layout = name;
    this.brainGroup = brainGroup;
    for (const c of this.clusters) c.from.copy(c.center);
    this.applyLayout(false);
  }

  applyLayout(instant) {
    const provs = this.clusters.filter((c) => c.id.startsWith("provider:"));
    const internal = this.clusters.filter((c) => !c.id.startsWith("provider:") && c.id !== "orchestrator" && c.id !== "ui");
    const anat = this.layout === "anatomical" && this.brainGroup;
    if (anat) this.brainGroup.updateMatrixWorld(true);
    for (const c of this.clusters) {
      if (anat && ANAT[c.id]) {
        c.to.copy(this.brainGroup.localToWorld(Brain.mni(...ANAT[c.id])));
      } else if (c.id === "orchestrator") {
        c.to.set(0, anat ? 0.6 : 0, 0);
      } else if (c.id === "ui") {
        c.to.set(0, anat ? -0.95 : -1.55, anat ? 1.6 : 1.5);
      } else if (c.id.startsWith("provider:")) {
        const i = provs.indexOf(c), n = Math.max(1, provs.length);
        const ang = -Math.PI * 0.85 + (i / Math.max(1, n - 1)) * Math.PI * 1.7;
        const R = anat ? 1.75 : this.layout === "cooperation" ? 1.6 : 2.25;
        c.to.set(Math.sin(ang) * R, (anat ? 1.05 : 1.05) + Math.cos(ang * 2) * 0.12, -Math.cos(ang) * R * 0.55 - (anat ? 0.2 : 0.3));
      } else {
        const i = internal.indexOf(c), n = internal.length;
        const ang = (i / n) * Math.PI * 2 + 0.3;
        const R = this.layout === "cooperation" ? 2.6 : 1.45;
        c.to.set(Math.cos(ang) * R, -0.55 + Math.sin(ang * 2) * 0.18, Math.sin(ang) * R * 0.75);
      }
      if (instant) c.center.copy(c.to);
    }
    this.transition = instant ? 1 : 0;
    if (instant) this.reposition();
  }

  reposition() {
    const pos = this.nodes.geometry.getAttribute("position").array;
    const scale = this.layout === "anatomical" ? 0.55 : 1;
    for (const c of this.clusters) {
      for (let j = 0; j < c.count; j++) {
        const k = (c.start + j) * 3;
        pos[k] = c.center.x + c.off[j * 3] * scale; pos[k + 1] = c.center.y + c.off[j * 3 + 1] * scale; pos[k + 2] = c.center.z + c.off[j * 3 + 2] * scale;
      }
    }
    this.nodes.geometry.getAttribute("position").needsUpdate = true;
    for (const t of this.trunks.values()) this.shapeTrunk(t);
  }

  shapeTrunk(t) {
    const A = this.byId.get(t.a).center, B = this.byId.get(t.b).center;
    const mid = this.tmp.copy(A).add(B).multiplyScalar(0.5);
    const d = A.distanceTo(B);
    const lift = new THREE.Vector3(0, 0.18 + d * 0.12, 0);
    if (this.layout === "anatomical" && t.a.startsWith("provider:") && this.brainGroup) {
      // provider traffic enters the brain through the temporal (language) lobe
      const side = A.x < 0 ? -1 : 1;
      const temporal = this.brainGroup.localToWorld(Brain.mni(side * 58, -16, -8));
      t.ctrl[1].copy(A).lerp(temporal, 0.75);
      t.ctrl[2].copy(temporal).lerp(B, 0.35);
    } else {
      t.ctrl[1].copy(A).lerp(mid, 0.6).add(lift);
      t.ctrl[2].copy(B).lerp(mid, 0.6).add(lift);
    }
    t.ctrl[0].copy(A); t.ctrl[3].copy(B);
    const p = new THREE.Vector3();
    for (const s of t.strands) {
      const arr = s.line.geometry.getAttribute("position").array;
      const c1 = t.ctrl[1].clone().add(s.jitter), c2 = t.ctrl[2].clone().sub(s.jitter);
      for (let i = 0; i <= 40; i++) {
        bez(A, c1, c2, B, i / 40, p);
        arr[i * 3] = p.x; arr[i * 3 + 1] = p.y; arr[i * 3 + 2] = p.z;
      }
      s.line.geometry.getAttribute("position").needsUpdate = true;
      s.c1 = c1; s.c2 = c2;
    }
  }

  // ------------------------------------------------------------------------------------------------- events
  moduleOf(id) {
    if (!id) return null;
    if (this.byId.has(id)) return id;
    if (id.startsWith("provider:")) return this.byId.has(id) ? id : null;
    return null;
  }

  record(id, ev) {
    const c = this.byId.get(id);
    if (!c) return;
    c.events++;
    c.last = ev;
    const h = this.history.get(id) || [];
    h.unshift(ev);
    if (h.length > 40) h.length = 40;
    this.history.set(id, h);
  }

  onEvent(ev, { replay = false } = {}) {
    const cat = category(ev);
    const src = this.moduleOf(ev.source), dst = this.moduleOf(ev.destination);
    if (src) this.record(src, ev);
    if (dst && dst !== src) this.record(dst, ev);
    const visible = !this.filter || this.filter.has(cat) || (ev.provider_id && this.filter.has("provider:" + ev.provider_id));
    if (src) { const c = this.byId.get(src); c.act = Math.min(1, c.act + 0.35); if (cat === "error") c.err = 1; }
    if (!visible) return;
    if (!src || !dst || src === dst) { if (src) this.byId.get(src).act = Math.min(1, this.byId.get(src).act + 0.4); return; }
    const m = ev.meta || {};
    const size = m.bytes || (m.tokens_out ? m.tokens_out * 4 : 0) || (m.chars || 0) || 400;
    const n = Math.max(2, Math.min(10, Math.round(Math.log2(Math.max(1, size) / 512)) + 2));
    this.launch(src, dst, cat, n, ev.fixture, replay);
  }

  onFlow(msg) {
    // sampled streaming progress: the model's text arriving at the orchestrator
    const src = this.moduleOf(msg.source), dst = this.moduleOf(msg.destination);
    if (!src || !dst) return;
    if (this.filter && !this.filter.has("language")) return;
    this.launch(src, dst, "language", 1, msg.fixture);
    this.byId.get(src).act = Math.min(1, this.byId.get(src).act + 0.25);
  }

  route(src, dst) {
    const direct = this.trunk(src, dst);
    if (direct) return [direct];
    const a = this.trunk(src, "orchestrator"), b = this.trunk("orchestrator", dst);
    return a && b ? [a, b] : [];
  }

  launch(src, dst, cat, n, fixture, replay) {
    const legs = this.route(src, dst);
    if (!legs.length) return;
    const rgb = hexToRgb(COLORS[cat] || COLORS.general);
    for (let i = 0; i < n; i++) {
      if (this.dots.length >= this.POOL) this.dots.shift();
      this.dots.push({ legs, leg: 0, t: -i * 0.07, strand: Math.floor(Math.random() * 4), rgb, size: 7 + Math.random() * 4, ring: fixture ? 1 : 0, dst,
        speed: (0.65 + Math.random() * 0.25) * this.speed, replay });
    }
    for (const L of legs) L.t.act = Math.min(1, L.t.act + 0.5);
  }

  // -------------------------------------------------------------------------------------------------- frame
  update(dt, t, reduced) {
    this.uniforms.uTime.value = t;
    if (this.transition < 1) {
      this.transition = Math.min(1, this.transition + dt * (reduced ? 10 : 1.4));
      const e = this.transition < 0.5 ? 2 * this.transition ** 2 : 1 - (-2 * this.transition + 2) ** 2 / 2;
      for (const c of this.clusters) c.center.lerpVectors(c.from, c.to, e);
      this.reposition();
    }
    const act = this.uniforms.uAct.value, err = this.uniforms.uErr.value, dim = this.uniforms.uDim.value;
    const kd = Math.exp(-dt / 1.4), ke = Math.exp(-dt / 2.2);
    for (const c of this.clusters) {
      c.act *= kd; c.err *= ke;
      let a = c.act;
      if (c.id === "approvals" && this.pendingApprovals) a = Math.max(a, 0.45 + 0.25 * Math.sin(t * 3)); // a real wait, shown while it lasts
      act[c.index] = a; err[c.index] = c.err;
      const hide = this.activeOnly && c.act < 0.05 && c.id !== "orchestrator";
      dim[c.index] = hide ? 0.05 : c.idle ? 0.3 : this.layout === "cooperation" && !c.id.startsWith("provider:") && c.id !== "orchestrator" ? 0.3 : 1;
    }
    for (const tr of this.trunks.values()) {
      tr.act *= kd;
      const a = this.byId.get(tr.a), b = this.byId.get(tr.b);
      const idle = (a.idle || b.idle) ? 0.35 : 1;
      const coop = this.layout === "cooperation" && !(tr.a.startsWith("provider:") || tr.b.startsWith("provider:")) ? 0.35 : 1;
      tr.mat.opacity = (0.06 + tr.act * 0.45) * idle * coop * (this.activeOnly && tr.act < 0.05 ? 0.2 : 1);
    }
    // dots
    const g = this.dotPoints.geometry;
    const P = g.getAttribute("position").array, C = g.getAttribute("color").array, S = g.getAttribute("size").array, A = g.getAttribute("alpha").array,
      R = g.getAttribute("ring").array;
    const T = this.trail + 1;
    const p = this.tmp;
    let w = 0;
    const keep = [];
    for (const d of this.dots) {
      d.t += dt * d.speed * (reduced ? 3 : 1);
      if (d.t >= 1) {
        if (d.leg + 1 < d.legs.length) { d.leg++; d.t -= 1; } else { const c = this.byId.get(d.dst); if (c) c.act = Math.min(1, c.act + 0.12); continue; }
      }
      keep.push(d);
      const L = d.legs[d.leg];
      const s = L.t.strands[d.strand];
      if (!s.c1) continue;
      for (let k = 0; k < T; k++) {
        let tt = d.t - k * 0.022;
        if (reduced && k > 0) break;
        if (tt < 0 || tt > 1) { A[w] = 0; S[w] = 0; w++; continue; }
        if (L.dir < 0) tt = 1 - tt;
        const A0 = this.byId.get(L.t.a).center, B0 = this.byId.get(L.t.b).center;
        bez(A0, s.c1, s.c2, B0, tt, p);
        P[w * 3] = p.x; P[w * 3 + 1] = p.y; P[w * 3 + 2] = p.z;
        C[w * 3] = d.rgb[0]; C[w * 3 + 1] = d.rgb[1]; C[w * 3 + 2] = d.rgb[2];
        S[w] = d.size * (1 - k / T) * (k ? 0.75 : 1);
        A[w] = (k ? 0.55 * (1 - k / T) : 1) * (d.replay ? 0.85 : 1);
        R[w] = k ? 0 : d.ring;
        w++;
        if (w >= this.POOL * T) break;
      }
    }
    this.dots = keep;
    for (let i = w; i < Math.min(this.lastW || 0, this.POOL * T); i++) { A[i] = 0; S[i] = 0; }
    this.lastW = w;
    g.setDrawRange(0, Math.max(w, 1));
    for (const k of ["position", "color", "size", "alpha", "ring"]) g.getAttribute(k).needsUpdate = true;
  }

  setPixel(v) { this.uniforms.uPixel.value = v; this.dotUniforms.uPixel.value = v; }
  setNodeSize(v) { this.uniforms.uSize.value = v; }
  setLinkOpacity(v) { this.filaments.material.opacity = v; }

  pick(ray) {
    let best = null, bd = 1e9;
    for (const c of this.clusters) {
      const r = c.radius * (this.layout === "anatomical" ? 0.6 : 1) + 0.06;
      const d = ray.distanceToPoint(c.center);
      if (d < r) {
        const dist = ray.origin.distanceTo(c.center);
        if (dist < bd) { bd = dist; best = c; }
      }
    }
    return best;
  }

  labels(camera, w, h) {
    const out = [];
    const v = new THREE.Vector3();
    for (const c of this.clusters) {
      v.copy(c.center).project(camera);
      if (v.z > 1) continue;
      const status = c.idle ? (c.provider && c.provider.needs_key && !c.provider.has_key ? "not configured" : "off") : c.act > 0.08 ? "active" : "idle";
      out.push({ x: (v.x * 0.5 + 0.5) * w, y: (-v.y * 0.5 + 0.5) * h + c.radius * 40, text: c.label, sub: status, dim: c.idle || c.act < 0.08, id: c.id });
    }
    return out;
  }
}

// The holographic face: MediaPipe's canonical face (Apache-2.0), subdivided, with morph targets for jaw, lips, smile,
// blinks and brows (see scripts/build_face_mesh.py). Morphs are blended on the CPU each frame so the surface, its
// vertex points and the wireframe all move together. Expressions show interface state (listening, working, speaking),
// not feelings.
import * as THREE from "../vendor/three.module.min.js";
import { fetchBinary } from "./runtime.js";

const VERT = /* glsl */ `
varying vec3 vN; varying vec3 vV; varying vec3 vW; varying vec3 vL;
void main() {
  vec4 wp = modelMatrix * vec4(position, 1.0); vW = wp.xyz; vL = position;
  vec4 mv = viewMatrix * wp;
  vN = normalize(normalMatrix * normal); vV = normalize(-mv.xyz);
  gl_Position = projectionMatrix * mv;
}`;
const FRAG = /* glsl */ `
uniform vec3 uColor; uniform vec3 uAccent; uniform float uOpacity; uniform float uTime; uniform float uAccentAmt;
varying vec3 vN; varying vec3 vV; varying vec3 vW; varying vec3 vL;
void main() {
  float fr = pow(1.0 - abs(dot(normalize(vN), normalize(vV))), 1.8);
  float scan = 0.78 + 0.22 * smoothstep(0.25, 0.5, abs(fract(vW.y * 60.0 - uTime * 0.35) - 0.5));
  float facing = clamp(dot(normalize(vN), normalize(vV)), 0.0, 1.0);
  vec3 col = uColor * (0.10 + 0.35 * facing) * scan + uColor * fr * 1.1;
  col = mix(col, uAccent * (0.4 + fr), uAccentAmt * 0.35);
  // depth contours: a topographic map of the face, front to back
  float dz = vL.z * 34.0; float fw = max(fwidth(dz), 1e-4); float fd = min(fract(dz), 1.0 - fract(dz));
  float iso = (1.0 - smoothstep(0.0, fw * 1.3, fd)) * smoothstep(0.05, 0.5, facing);
  col += uColor * iso * 0.42;
  gl_FragColor = vec4(col, (0.05 + 0.55 * fr + 0.10 * facing + iso * 0.10) * uOpacity);
}`;
const PVERT = /* glsl */ `
uniform float uSize; uniform float uPixel; uniform float uTime;
attribute float seed;
varying float vA;
void main() {
  vec4 mv = modelViewMatrix * vec4(position, 1.0);
  vA = 0.35 + 0.65 * fract(seed * 7.13);
  gl_PointSize = uSize * uPixel * (0.6 + 0.8 * fract(seed * 3.7)) / -mv.z;
  gl_Position = projectionMatrix * mv;
}`;
const PFRAG = /* glsl */ `
uniform vec3 uColor; uniform float uOpacity;
varying float vA;
void main() {
  vec2 c = gl_PointCoord - 0.5; float d = dot(c, c);
  if (d > 0.25) discard;
  gl_FragColor = vec4(uColor, vA * uOpacity * (1.0 - d * 4.0) * 0.55);
}`;

// characters to mouth shapes (jaw, spread, round); m/b/p close the lips
const VISEME = (() => {
  const m = {};
  const set = (chars, v) => { for (const c of chars) m[c] = v; };
  set("a", [0.7, 0.2, 0]); set("ei", [0.35, 0.7, 0]); set("y", [0.3, 0.6, 0]); set("o", [0.55, 0, 0.6]); set("uwq", [0.25, 0, 0.9]);
  set("mbp", [0, 0, 0]); set("fv", [0.12, 0.25, 0]); set("ltdnszrckgjhx", [0.25, 0.3, 0.05]);
  return m;
})();
export function viseme(ch) { return VISEME[(ch || " ").toLowerCase()] || [0, 0, 0]; }

export async function loadFace(url) {
  const buf = await fetchBinary(url);
  const dv = new DataView(buf);
  const hl = dv.getUint32(4, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 8, hl)));
  return { header, buf, base: 8 + hl };
}

export class Face {
  constructor(data) {
    const { header, buf, base } = data;
    const n = header.count;
    const S = 0.1; // centimetres -> scene units (1 = 10 cm)
    const src = new Float32Array(buf, base + header.blocks.position, n * 3);
    this.rest = Float32Array.from(src, (v) => v * S);
    this.pos = new Float32Array(this.rest);
    this.normals = new Float32Array(buf, base + header.blocks.normal, n * 3);
    this.morphs = {};
    for (const k of header.morphs) this.morphs[k] = Float32Array.from(new Float32Array(buf, base + header.blocks["morph:" + k], n * 3), (v) => v * S);
    this.weights = Object.fromEntries(header.morphs.map((k) => [k, 0]));
    this.target = { ...this.weights };
    this.lm = header.landmarks;
    this.group = new THREE.Group();
    this.group.name = "face";

    this.uniforms = { uColor: { value: new THREE.Color("#7fe3ff") }, uAccent: { value: new THREE.Color("#ff6fb5") }, uAccentAmt: { value: 0 },
      uOpacity: { value: 1 }, uTime: { value: 0 }, uSize: { value: 2.4 }, uPixel: { value: 1 } };
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(this.pos, 3));
    g.setAttribute("normal", new THREE.BufferAttribute(new Float32Array(this.normals), 3));
    g.setIndex(new THREE.BufferAttribute(new Uint32Array(buf, base + header.blocks.index, header.faces * 3), 1));
    g.computeBoundingSphere();
    this.geo = g;
    this.mesh = new THREE.Mesh(g, new THREE.ShaderMaterial({ vertexShader: VERT, fragmentShader: FRAG, uniforms: this.uniforms, transparent: true,
      depthWrite: false, blending: THREE.AdditiveBlending }));
    this.mesh.renderOrder = 4;
    const seeds = Float32Array.from({ length: n }, (_, i) => (Math.sin(i * 12.9898) * 43758.5453) % 1);
    g.setAttribute("seed", new THREE.BufferAttribute(seeds, 1));
    this.points = new THREE.Points(g, new THREE.ShaderMaterial({ vertexShader: PVERT, fragmentShader: PFRAG, uniforms: this.uniforms, transparent: true,
      depthWrite: false, blending: THREE.AdditiveBlending }));
    this.points.renderOrder = 5;
    // wireframe on the original 468-vertex topology: those vertices come first in the subdivided mesh, so it deforms too
    const wi = new Uint16Array(buf, base + header.blocks.wireIndex, header.wireEdges * 2);
    const wg = new THREE.BufferGeometry();
    wg.setAttribute("position", g.getAttribute("position"));
    wg.setIndex(new THREE.BufferAttribute(Uint32Array.from(wi), 1));
    this.wire = new THREE.LineSegments(wg, new THREE.LineBasicMaterial({ color: "#48e0ff", transparent: true, opacity: 0.16, blending: THREE.AdditiveBlending, depthWrite: false }));
    this.wire.renderOrder = 6;
    this.head = new THREE.Group();
    this.head.add(this.mesh, this.points, this.wire);
    this.buildEyes(S);
    this.cranium = this.buildCranium();
    this.head.add(this.cranium);
    this.group.add(this.head);

    this.state = "idle";
    this.blinkT = 2 + Math.random() * 3;
    this.blinking = 0;
    this.gaze = new THREE.Vector2();
    this.gazeTarget = new THREE.Vector2();
    this.saccadeT = 1;
    this.speech = null; // {start, chars, starts, ends} or {level}
    this.level = 0;
    this.tilt = 0;
  }

  buildEyes(S) {
    const make = (c) => {
      const pivot = new THREE.Group();
      const r = 1.18 * S;
      pivot.position.set(c[0] * S, c[1] * S, (c[2] - 1.05) * S);
      const ball = new THREE.Mesh(new THREE.SphereGeometry(r, 24, 16), new THREE.MeshBasicMaterial({ color: "#0d2533", transparent: true, opacity: 0.2,
        blending: THREE.AdditiveBlending, depthWrite: false }));
      const iris = new THREE.Mesh(new THREE.RingGeometry(this.lm.irisRadius * S * 0.45, this.lm.irisRadius * S * 0.98, 40), new THREE.MeshBasicMaterial({ color: "#48e0ff",
        transparent: true, opacity: 0.5, blending: THREE.AdditiveBlending, side: THREE.DoubleSide, depthWrite: false }));
      iris.position.z = r * 0.985;
      const glint = new THREE.Mesh(new THREE.CircleGeometry(this.lm.irisRadius * S * 0.1, 12), new THREE.MeshBasicMaterial({ color: "#dff7ff", transparent: true,
        opacity: 0.45 }));
      glint.position.set(this.lm.irisRadius * S * 0.32, this.lm.irisRadius * S * 0.32, r * 1.0);
      pivot.add(ball, iris, glint);
      pivot.renderOrder = 3;
      return pivot;
    };
    this.eyeR = make(this.lm.irisR);
    this.eyeL = make(this.lm.irisL);
    this.irisMats = [this.eyeR.children[1].material, this.eyeL.children[1].material];
    this.head.add(this.eyeR, this.eyeL);
  }

  buildCranium() {
    // a stylised skull outline behind the face mask: points on an ellipsoid plus a few contour rings (labelled as stylised)
    const g = new THREE.Group();
    const pts = [];
    const c = new THREE.Vector3(0, 0.25, -0.42), R = new THREE.Vector3(0.79, 0.98, 1.02);
    for (let i = 0; i < 2600; i++) {
      const u = Math.random() * 2 - 1, th = Math.random() * Math.PI * 2;
      const s = Math.sqrt(1 - u * u);
      const p = new THREE.Vector3(s * Math.cos(th) * R.x, u * R.y, s * Math.sin(th) * R.z).add(c);
      if (p.z > 0.05 && p.y < 0.75 && Math.abs(p.x) < 0.72) continue; // the face mask covers the front
      if (p.y < -0.62) continue;
      pts.push(p.x, p.y, p.z);
    }
    const pg = new THREE.BufferGeometry();
    pg.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
    g.add(new THREE.Points(pg, new THREE.PointsMaterial({ color: "#48e0ff", size: 0.008, transparent: true, opacity: 0.35, blending: THREE.AdditiveBlending, depthWrite: false })));
    const ringMat = new THREE.LineBasicMaterial({ color: "#48e0ff", transparent: true, opacity: 0.09, blending: THREE.AdditiveBlending, depthWrite: false });
    for (let k = 0; k < 7; k++) {
      const a = (k / 6 - 0.5) * Math.PI * 0.9;
      const ring = [];
      for (let j = 0; j <= 64; j++) {
        const t = (j / 64) * Math.PI * 2;
        const p = new THREE.Vector3(Math.cos(a) * Math.sin(t) * R.x, Math.cos(t) * R.y, Math.sin(a) * Math.sin(t) * R.z).add(c);
        if (p.y < -0.62 || (p.z > 0.05 && p.y < 0.75 && Math.abs(p.x) < 0.72)) { if (ring.length) { g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(ring), ringMat)); ring.length = 0; } continue; }
        ring.push(p);
      }
      if (ring.length > 1) g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(ring), ringMat));
    }
    g.name = "cranium";
    return g;
  }

  setState(s) { this.state = s; }
  setColor(hex) { this.uniforms.uColor.value.set(hex); this.wire.material.color.set(hex); }
  setOpacity(v) { this.uniforms.uOpacity.value = v; this.wire.material.opacity = 0.16 * v; }
  setPixel(v) { this.uniforms.uPixel.value = v; }
  setWireframe(on) { this.mesh.visible = !on; this.wire.material.opacity = on ? 0.55 : 0.16 * this.uniforms.uOpacity.value; }

  // speech: either timed characters (ElevenLabs alignment, browser boundaries) or a live amplitude level
  speakChars(chars, starts, ends, t0) { this.speech = { chars, starts, ends, t0 }; this.state = "speaking"; }
  speakLevel(level) { this.level = level; }
  stopSpeaking() { this.speech = null; this.level = 0; if (this.state === "speaking") this.state = "idle"; }

  lookAt(x, y) { this.gazeTarget.set(THREE.MathUtils.clamp(x, -1, 1), THREE.MathUtils.clamp(y, -1, 1)); }

  update(dt, t, reduced) {
    this.uniforms.uTime.value = reduced ? 0 : t;
    const T = this.target;
    for (const k in T) T[k] = 0;
    // blinking (also while speaking), faster when listening
    this.blinkT -= dt;
    if (this.blinkT <= 0 && !this.blinking) { this.blinking = 0.16; this.blinkT = (this.state === "listening" ? 1.6 : 2.4) + Math.random() * 3.5; }
    if (this.blinking) { this.blinking = Math.max(0, this.blinking - dt); const b = Math.sin((1 - this.blinking / 0.16) * Math.PI); T.blinkL = T.blinkR = b; }
    if (this.state === "listening") { T.browUp = 0.45; T.smile = 0.12; }
    if (this.state === "working") { T.browUp = 0.12; }
    if (this.state === "error") { T.browUp = 0; T.smile = 0; }
    let jaw = 0, spread = 0, round = 0;
    if (this.speech && this.speech.chars) {
      const st = performance.now() / 1000 - this.speech.t0;
      const { chars, starts, ends } = this.speech;
      let i = 0;
      while (i < starts.length && starts[i] <= st) i++;
      i = Math.max(0, i - 1);
      if (st > (ends[ends.length - 1] || 0) + 0.2) this.stopSpeaking();
      else if (st >= starts[i] && st <= ends[i] + 0.05) [jaw, spread, round] = viseme(chars[i]);
    }
    if (this.level > 0.02) jaw = Math.max(jaw * (0.6 + this.level), this.level * 0.65);
    T.jawOpen = jaw; T.spread = spread; T.round = round;
    if (this.state === "speaking") T.browUp = Math.max(T.browUp, 0.15 * this.level);
    // smooth towards targets (fast attack for speech, slower release)
    let changed = false;
    for (const k in this.weights) {
      const w = this.weights[k], g = T[k];
      const rate = k.startsWith("blink") ? 1 : g > w ? 0.55 : 0.28;
      const nw = reduced && !k.startsWith("blink") ? g : w + (g - w) * Math.min(1, rate * dt * 60 / 2);
      if (Math.abs(nw - w) > 1e-4) { this.weights[k] = nw; changed = true; }
    }
    if (changed) {
      const p = this.pos, r = this.rest;
      p.set(r);
      for (const k in this.weights) {
        const w = this.weights[k];
        if (w < 1e-3) continue;
        const d = this.morphs[k];
        for (let i = 0; i < p.length; i++) p[i] += d[i] * w;
      }
      this.geo.getAttribute("position").needsUpdate = true;
    }
    // gaze: small saccades around the target, upward glance while working
    this.saccadeT -= dt;
    if (this.saccadeT <= 0) { this.saccadeT = 0.6 + Math.random() * 1.8; this.sacc = [(Math.random() - 0.5) * 0.15, (Math.random() - 0.5) * 0.1]; }
    const s = this.sacc || [0, 0];
    const gx = this.gazeTarget.x * 0.32 + s[0] + (this.state === "working" ? -0.12 : 0);
    const gy = this.gazeTarget.y * 0.22 + s[1] + (this.state === "working" ? 0.14 : 0);
    this.gaze.x += (gx - this.gaze.x) * Math.min(1, dt * 12);
    this.gaze.y += (gy - this.gaze.y) * Math.min(1, dt * 12);
    for (const e of [this.eyeR, this.eyeL]) { e.rotation.y = this.gaze.x; e.rotation.x = -this.gaze.y; }
    const irisCol = this.state === "listening" || this.state === "speaking" ? "#ff8fc8" : this.state === "error" ? "#ff6b78" : "#48e0ff";
    for (const m of this.irisMats) m.color.lerp(new THREE.Color(irisCol), Math.min(1, dt * 4));
    this.uniforms.uAccentAmt.value += ((this.state === "listening" || this.state === "speaking" ? 1 : 0) - this.uniforms.uAccentAmt.value) * Math.min(1, dt * 3);
    // breathing and a gentle head sway (presentation only); tilt toward the user while listening
    if (!reduced) {
      const breath = Math.sin(t * 1.35) * 0.004;
      this.head.scale.setScalar(1 + breath);
      this.head.position.y = breath * 0.6;
      this.tilt += ((this.state === "listening" ? 0.08 : 0) - this.tilt) * Math.min(1, dt * 2);
      this.head.rotation.z = this.tilt + Math.sin(t * 0.37) * 0.012;
      this.head.rotation.y = this.gaze.x * 0.25 + Math.sin(t * 0.21) * 0.03;
      this.head.rotation.x = -this.gaze.y * 0.15;
    }
  }
}

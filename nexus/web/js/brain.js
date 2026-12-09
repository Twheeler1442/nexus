// The anatomical brain: real cortical folds from the MNI ICBM 152 template (see scripts/build_brain_mesh.py).
// Regions light only when an event maps to them (palette.regionsFor); nothing pulses on its own.
import * as THREE from "../vendor/three.module.min.js";
import { REGIONS, hexToRgb } from "./palette.js";
import { fetchBinary } from "./runtime.js";

const VERT = /* glsl */ `
attribute float depth;
attribute float region;
uniform float uAct[11];
uniform vec3 uRegCol[11];
uniform float uFocus;
varying vec3 vN; varying vec3 vV; varying float vDepth; varying vec3 vGlow; varying float vAct; varying vec3 vW; varying float vSel;
void main() {
  int r = int(region + 0.5);
  vSel = uFocus < 0.0 ? 1.0 : (abs(region - uFocus) < 0.5 ? 1.0 : 0.28);
  float a = uAct[r];
  vAct = a; vGlow = uRegCol[r] * a;
  vec4 wp = modelMatrix * vec4(position, 1.0); vW = wp.xyz;
  vec4 mv = viewMatrix * wp;
  vN = normalize(normalMatrix * normal); vV = normalize(-mv.xyz);
  vDepth = depth;
  gl_Position = projectionMatrix * mv;
}`;
const FRAG = /* glsl */ `
uniform vec3 uBase; uniform float uOpacity; uniform float uTime; uniform vec4 uClip; uniform float uSolid; uniform float uDetail; uniform float uSolidity;
varying vec3 vN; varying vec3 vV; varying float vDepth; varying vec3 vGlow; varying float vAct; varying vec3 vW; varying float vSel;
void main() {
  if (dot(vW, uClip.xyz) > uClip.w) discard;
  float fr = pow(1.0 - abs(dot(normalize(vN), normalize(vV))), 2.0);
  float crown = 1.0 - vDepth;
  float scan = 0.84 + 0.16 * smoothstep(0.30, 0.5, abs(fract(vW.y * 46.0 - uTime * 0.12) - 0.5));
  vec3 col = uBase * (0.16 + 0.62 * crown) * scan + uBase * fr * 0.85;
  col += vGlow * (0.2 + 0.28 * crown);
  // isolines of fold depth: engraves every gyrus and sulcus outline, like a contour map of the cortex
  float dd = vDepth * 9.0; float fw = max(fwidth(dd), 1e-4); float fd = min(fract(dd), 1.0 - fract(dd));
  float iso = (1.0 - smoothstep(0.0, fw * 1.4, fd)) * uDetail;
  col += (uBase * 0.55 + vGlow * 0.8) * iso * (0.35 + 0.65 * crown);
  // solidity raises the body of the surface (not the rim), so the brain reads as a volume rather than a shell
  float alpha = ((0.045 + 0.12 * crown) * uSolidity + 0.4 * fr + vAct * 0.3 + uSolid + iso * 0.07) * uOpacity * vSel;
  gl_FragColor = vec4(col * mix(0.45, 1.0, vSel), clamp(alpha, 0.0, 0.95));
}`;
const PVERT = /* glsl */ `
attribute float depth;
attribute float region;
uniform float uAct[11]; uniform vec3 uRegCol[11]; uniform float uSize; uniform float uPixel; uniform float uFocus;
varying vec3 vCol; varying float vA; varying vec3 vW;
uniform vec3 uBase;
void main() {
  int r = int(region + 0.5);
  float a = uAct[r];
  vec4 wp = modelMatrix * vec4(position, 1.0); vW = wp.xyz;
  vec4 mv = viewMatrix * wp;
  float crown = 1.0 - depth;
  vCol = uBase * (0.35 + 0.65 * crown) + uRegCol[r] * a * 0.8;
  vA = (0.07 + 0.2 * crown) * (0.55 + a * 0.7) * (uFocus < 0.0 ? 1.0 : (abs(region - uFocus) < 0.5 ? 1.4 : 0.25));
  gl_PointSize = uSize * uPixel * (1.0 + a) / -mv.z;
  gl_Position = projectionMatrix * mv;
}`;
const PFRAG = /* glsl */ `
uniform float uOpacity; uniform vec4 uClip; uniform float uGain;
varying vec3 vCol; varying float vA; varying vec3 vW;
void main() {
  if (dot(vW, uClip.xyz) > uClip.w) discard;
  vec2 c = gl_PointCoord - 0.5; float d = dot(c, c);
  if (d > 0.25) discard;
  gl_FragColor = vec4(vCol, vA * uOpacity * uGain * (1.0 - d * 4.0));
}`;

const DEEP = new Set(["corpus_callosum", "thalamus", "hippocampus", "amygdala"]);
const EXPLODE = {
  left: [-0.42, 0.05, 0], right: [0.42, 0.05, 0], cerebellum: [0, -0.28, -0.42], brainstem: [0, -0.55, 0.05],
  corpus_callosum: [0, 0.34, 0.18], thalamus: [0, 0.18, 0.42], hippocampus: [0, -0.1, 0.62], amygdala: [0, -0.22, 0.78],
};

export async function loadBrain(url) {
  const buf = await fetchBinary(url);
  const dv = new DataView(buf);
  const magic = String.fromCharCode(dv.getUint8(0), dv.getUint8(1), dv.getUint8(2), dv.getUint8(3));
  if (magic !== "NXBR") throw new Error("brain mesh: bad file");
  const hl = dv.getUint32(4, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 8, hl)));
  const base = 8 + hl;
  return { header, buf, base };
}

export class Brain {
  constructor(data, quality = "high") {
    this.group = new THREE.Group();
    this.group.name = "brain";
    this.act = new Float32Array(11);
    this.focusIdx = -1;
    this.regCol = Array.from({ length: 11 }, () => new THREE.Color("#48e0ff"));
    this.lastLit = Array.from({ length: 11 }, () => []);
    this.uniforms = {
      uTime: { value: 0 }, uBase: { value: new THREE.Color("#6fd9ff") }, uOpacity: { value: 1 }, uClip: { value: new THREE.Vector4(0, 0, 0, 99) },
      uAct: { value: this.act }, uRegCol: { value: this.regCol }, uSolid: { value: 0 }, uDetail: { value: 1 }, uGain: { value: 1 }, uFocus: { value: -1 }, uSolidity: { value: 1.35 }, uSize: { value: 1.7 }, uPixel: { value: 1 },
    };
    this.parts = {};
    this.regionCenters = {};
    this.explode = 0;
    this.explodeTarget = 0;
    const { header, buf, base } = data;
    const sums = {};
    for (const p of header.parts) {
      const n = p.count;
      const raw = new Int16Array(buf, base + p.position, n * 3);
      const nr = new Int8Array(buf, base + p.normal, n * 3);
      const pos = new Float32Array(n * 3), nor = new Float32Array(n * 3);
      for (let i = 0; i < n; i++) { // MNI (x right, y front, z up) in 0.01 mm -> scene (x, y up, z toward viewer) at 1 unit = 10 cm
        pos[i * 3] = raw[i * 3] * 1e-4; pos[i * 3 + 1] = raw[i * 3 + 2] * 1e-4; pos[i * 3 + 2] = raw[i * 3 + 1] * 1e-4;
        nor[i * 3] = nr[i * 3] / 127; nor[i * 3 + 1] = nr[i * 3 + 2] / 127; nor[i * 3 + 2] = nr[i * 3 + 1] / 127;
      }
      const depth = Float32Array.from(new Uint8Array(buf, base + p.depth, n), (v) => v / 255);
      const region = Float32Array.from(new Uint8Array(buf, base + p.region, n));
      const index = new Uint32Array(buf, base + p.index, p.faces * 3);
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
      g.setAttribute("normal", new THREE.BufferAttribute(nor, 3));
      g.setAttribute("depth", new THREE.BufferAttribute(depth, 1));
      g.setAttribute("region", new THREE.BufferAttribute(region, 1));
      g.setIndex(new THREE.BufferAttribute(index, 1));
      g.computeBoundingSphere();
      const deep = DEEP.has(p.name);
      const mat = new THREE.ShaderMaterial({ vertexShader: VERT, fragmentShader: FRAG, uniforms: deep ? { ...this.uniforms, uSolid: { value: 0.22 } } : this.uniforms,
        transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.FrontSide });
      const mesh = new THREE.Mesh(g, mat);
      mesh.name = p.name;
      mesh.renderOrder = deep ? 2 : 1;
      const holder = new THREE.Group();
      holder.add(mesh);
      if (!deep && quality !== "low") {
        const pts = new THREE.Points(g, new THREE.ShaderMaterial({ vertexShader: PVERT, fragmentShader: PFRAG, uniforms: this.uniforms, transparent: true,
          depthWrite: false, blending: THREE.AdditiveBlending }));
        pts.renderOrder = 3;
        holder.add(pts);
        holder.userData.points = pts;
      }
      holder.userData.mesh = mesh;
      this.group.add(holder);
      this.parts[p.name] = holder;
      for (let i = 0; i < n; i++) {
        const r = REGIONS[region[i]];
        const s = (sums[r] ||= [0, 0, 0, 0]);
        s[0] += pos[i * 3]; s[1] += pos[i * 3 + 1]; s[2] += pos[i * 3 + 2]; s[3]++;
      }
    }
    for (const [r, s] of Object.entries(sums)) this.regionCenters[r] = new THREE.Vector3(s[0] / s[3], s[1] / s[3], s[2] / s[3]);
    const box = new THREE.Box3().setFromObject(this.group);
    this.center = box.getCenter(new THREE.Vector3());
    this.size = box.getSize(new THREE.Vector3());
  }

  // MNI millimetres -> this group's local coordinates
  static mni(x, y, z) { return new THREE.Vector3(x * 0.01, z * 0.01, y * 0.01); }

  light(regions, hex, amount = 0.65, ev = null) {
    const rgb = hexToRgb(hex);
    for (const r of regions) {
      const i = REGIONS.indexOf(r);
      if (i < 0) continue;
      this.act[i] = Math.min(1, this.act[i] + amount);
      this.regCol[i].setRGB(rgb[0], rgb[1], rgb[2]);
      if (ev) { this.lastLit[i].unshift(ev); this.lastLit[i].length = Math.min(this.lastLit[i].length, 12); }
    }
  }

  // a region you picked in the Regions tab: held lit in its colour, everything else dimmed, until you pick it again
  focus(name, hex) {
    const i = name ? REGIONS.indexOf(name) : -1;
    this.focusIdx = i;
    this.focusRgb = i >= 0 && hex ? hexToRgb(hex) : null;
    this.uniforms.uFocus.value = i;
  }
  setSolidity(v) { this.uniforms.uSolidity.value = v; }

  setExploded(on) { this.explodeTarget = on ? 1 : 0; }
  setSection(on) { this.uniforms.uClip.value.set(on ? 1 : 0, 0, 0, on ? 0.0 : 99); }
  setOpacity(v) { this.uniforms.uOpacity.value = v; }
  setColor(hex) { this.uniforms.uBase.value.set(hex); }
  setPixel(v) { this.uniforms.uPixel.value = v; }

  update(dt, t, reduced) {
    this.uniforms.uTime.value = reduced ? 0 : t;
    const k = Math.exp(-dt / 1.1);
    for (let i = 0; i < 11; i++) this.act[i] *= k;
    if (this.focusIdx >= 0) { this.act[this.focusIdx] = Math.max(this.act[this.focusIdx], 0.7); if (this.focusRgb) this.regCol[this.focusIdx].setRGB(...this.focusRgb); }
    this.explode += (this.explodeTarget - this.explode) * Math.min(1, dt * (reduced ? 30 : 4));
    for (const [name, off] of Object.entries(EXPLODE)) {
      const holder = this.parts[name];
      if (holder) holder.position.set(off[0] * this.explode, off[1] * this.explode, off[2] * this.explode);
    }
  }

  regionAt(intersection) {
    const g = intersection.object.geometry;
    const r = g.getAttribute("region");
    if (!r || intersection.face === undefined || !intersection.face) return null;
    return REGIONS[Math.round(r.getX(intersection.face.a))];
  }
}

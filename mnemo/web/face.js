// The hologram: a procedurally built face rendered as light points and scan lines in a projection beam.
// It grows with the bot: a hatchling is a sparse, egg-shaped glow with big eyes; every stage adds points and pulls
// the shape toward a full face, and shoulders appear once it is a teen. States drive color and motion: idle (ice),
// thinking (violet), growth (amber), correction (rose), happy (mint), speaking (mouth).
import * as THREE from "./vendor/three.module.min.js";

const STATE_COLORS = {
  idle: [0.50, 0.90, 1.00],
  thinking: [0.61, 0.55, 1.00],
  growth: [1.00, 0.72, 0.42],
  correction: [1.00, 0.42, 0.60],
  happy: [0.55, 1.00, 0.85],
};

// Face surface: depth as a function of (x, y) on a mask, built from a few smooth features.
function faceDepth(x, y) {
  const g = (dx, dy, sx, sy) => Math.exp(-(dx * dx) / sx - (dy * dy) / sy);
  let z = 0;
  z += 0.30 * g(x, y + 0.10, 0.005, 0.09);            // nose ridge
  z += 0.18 * g(x, y + 0.27, 0.010, 0.005);           // nose tip
  z += 0.05 * g(Math.abs(x) - 0.07, y + 0.29, 0.003, 0.003); // nostrils
  z -= 0.14 * g(Math.abs(x) - 0.29, y - 0.15, 0.020, 0.009); // eye sockets
  z += 0.04 * g(x, y + 0.455, 0.03, 0.0012);          // upper lip
  z += 0.05 * g(x, y + 0.53, 0.025, 0.0018);          // lower lip
  z += 0.05 * g(0, y - 0.31, 1, 0.003) * (Math.abs(x) < 0.55 ? 1 : 0); // brow
  z += 0.06 * g(Math.abs(x) - 0.42, y + 0.06, 0.02, 0.03);   // cheekbones
  z -= 0.035 * g(x, y + 0.49, 0.035, 0.0025);         // mouth line
  z += 0.07 * g(x, y + 0.80, 0.03, 0.012);            // chin
  z += 0.03 * g(x, y - 0.62, 0.2, 0.05);              // forehead
  return z;
}
function halfWidth(y) {
  // head silhouette: rounded skull (superellipse), jaw tapering to the chin
  const t = Math.max(0, 1 - Math.pow(Math.abs(y) / 1.04, 2.4));
  let w = 0.8 * Math.pow(t, 1 / 2.4);
  if (y < -0.12) w *= 1 - 0.4 * Math.pow((-y - 0.12) / 0.92, 1.35);
  return w;
}
function eggWidth(y) { return 0.66 * Math.sqrt(Math.max(0, 1 - y * y)) * (1 - 0.14 * y); }
function eggPoint(x, y, z) { // where a face point sits on the egg it grew from
  const hw = halfWidth(y), u = hw > 0.01 ? Math.max(-1, Math.min(1, x / hw)) : 0, ew = eggWidth(y * 0.97);
  return [u * ew, y * 0.97, Math.sign(z || 1) * Math.sqrt(Math.max(0, 1 - u * u)) * ew * 0.95];
}
function surfaceZ(x, y) {
  const hw = halfWidth(y);
  if (hw < 0.01) return 0;
  const u = Math.min(1, Math.abs(x) / hw);
  return Math.sqrt(Math.max(0, 1 - u * u)) * 0.55 + faceDepth(x, y) * Math.sqrt(Math.max(0, 1 - u * u * 0.6));
}
const LIGHT = (() => { const l = [-0.45, 0.55, 0.75], n = Math.hypot(...l); return l.map((v) => v / n); })();
function shade(x, y) {
  // fake key light from the upper left, from the surface normal
  const e = 0.01, dzdx = (surfaceZ(x + e, y) - surfaceZ(x - e, y)) / (2 * e), dzdy = (surfaceZ(x, y + e) - surfaceZ(x, y - e)) / (2 * e);
  const n = [-dzdx, -dzdy, 1], k = Math.hypot(...n);
  return 0.25 + 0.75 * Math.max(0, (n[0] * LIGHT[0] + n[1] * LIGHT[1] + n[2] * LIGHT[2]) / k);
}

export class Hologram {
  constructor(canvas) {
    this.canvas = canvas;
    this.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(32, 1, 0.1, 50);
    this.camera.position.set(0, -0.2, 7.0);
    this.camera.lookAt(0, -0.38, 0);
    this.head = new THREE.Group();
    this.scene.add(this.head);
    this.color = new THREE.Color(...STATE_COLORS.idle);
    this.target = new THREE.Color(...STATE_COLORS.idle);
    this.state = "idle";
    this.speak = 0;          // mouth opening target 0..1
    this.mouth = 0;
    this.blink = 0;
    this.pointer = { x: 0, y: 0 };
    this.pulse = 0;          // brief flash on events
    this.t0 = performance.now();
    this.uniforms = {
      uTime: { value: 0 }, uColor: { value: this.color }, uScan: { value: -2 }, uPulse: { value: 0 },
      uGlitch: { value: 0 }, uPx: { value: this.renderer.getPixelRatio() }, uGrowth: { value: 0 }, uDensity: { value: 0.35 },
    };
    this.growth = 0; this.growthTarget = 0;
    this._buildFace();
    this._buildEyes();
    this._buildMouth();
    this._buildMotes();
    this._buildBase();
    addEventListener("pointermove", (e) => {
      this.pointer.x = (e.clientX / innerWidth) * 2 - 1;
      this.pointer.y = (e.clientY / innerHeight) * 2 - 1;
    });
    new ResizeObserver(() => this.resize()).observe(canvas);
    this.resize();
    this.frame = this.frame.bind(this);
    requestAnimationFrame(this.frame);
  }

  pointMaterial(size, opacity) {
    return new THREE.ShaderMaterial({
      uniforms: { ...this.uniforms, uSize: { value: size }, uOpacity: { value: opacity } },
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      vertexShader: `
        uniform float uTime, uSize, uPx, uGlitch, uScan, uGrowth, uDensity;
        attribute float aSeed;
        attribute float aShade;
        attribute vec3 aEgg;
        varying float vDepth, vScan, vSeed, vShade;
        void main() {
          vShade = aShade;
          vec3 p = mix(aEgg, position, uGrowth);
          float row = floor(p.y * 40.0);
          p.x += uGlitch * 0.06 * step(0.92, fract(sin(row * 12.9898 + floor(uTime * 9.0)) * 43758.5453));
          vec4 mv = modelViewMatrix * vec4(p, 1.0);
          gl_Position = projectionMatrix * mv;
          vDepth = clamp(p.z * 1.6 + 0.4, 0.0, 1.0);
          vScan = exp(-pow((p.y - uScan) * 9.0, 2.0));
          vSeed = aSeed;
          gl_PointSize = aSeed > uDensity ? 0.0 : uSize * uPx * (0.5 + 0.8 * aShade) * (3.0 / -mv.z);
        }`,
      fragmentShader: `
        uniform vec3 uColor; uniform float uOpacity, uPulse, uTime;
        varying float vDepth, vScan, vSeed, vShade;
        void main() {
          vec2 c = gl_PointCoord - 0.5;
          float d = length(c);
          if (d > 0.5) discard;
          float soft = smoothstep(0.5, 0.0, d);
          float flicker = 0.85 + 0.15 * sin(uTime * 7.0 + vSeed * 40.0);
          vec3 col = mix(uColor * 0.55, vec3(1.0), 0.18 + 0.5 * vScan + 0.3 * uPulse);
          gl_FragColor = vec4(col, soft * uOpacity * vShade * flicker * (1.0 + 1.5 * vScan));
        }`,
    });
  }

  lineMaterial(opacity) {
    return new THREE.ShaderMaterial({
      uniforms: { ...this.uniforms, uOpacity: { value: opacity } },
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      vertexShader: `
        uniform float uScan, uGlitch, uTime, uGrowth;
        attribute float aShade;
        attribute vec3 aEgg;
        varying float vDepth, vScan, vShade;
        void main() {
          vShade = aShade;
          vec3 p = mix(aEgg, position, uGrowth);
          float row = floor(p.y * 40.0);
          p.x += uGlitch * 0.06 * step(0.92, fract(sin(row * 12.9898 + floor(uTime * 9.0)) * 43758.5453));
          vDepth = clamp(p.z * 1.6 + 0.4, 0.0, 1.0);
          vScan = exp(-pow((p.y - uScan) * 9.0, 2.0));
          gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
        }`,
      fragmentShader: `
        uniform vec3 uColor; uniform float uOpacity, uPulse;
        varying float vDepth, vScan, vShade;
        void main() { gl_FragColor = vec4(mix(uColor, vec3(1.0), 0.25 * vScan + 0.3 * uPulse), uOpacity * vShade * (1.0 + 2.0 * vScan)); }`,
    });
  }

  _geom(pts, extra = {}) {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
    const n = pts.length / 3;
    g.setAttribute("aSeed", new THREE.Float32BufferAttribute(extra.seed || Array.from({ length: n }, Math.random), 1));
    g.setAttribute("aShade", new THREE.Float32BufferAttribute(extra.shade || new Array(n).fill(0.7), 1));
    g.setAttribute("aEgg", new THREE.Float32BufferAttribute(extra.egg || pts, 3));
    return g;
  }

  _buildFace() {
    const pts = [], shades = [], rows = [];
    const NY = 74, NX = 60;
    for (let j = 0; j <= NY; j++) {
      const y = 1.04 - (2.08 * j) / NY;
      const hw = halfWidth(y);
      if (hw < 0.03) continue;
      const row = [];
      for (let i = 0; i <= NX; i++) {
        const x = (-1 + (2 * i) / NX) * hw;
        const v = [x, y, surfaceZ(x, y), shade(x, y)];
        row.push(v);
        if ((i + j) % 2 === 0) { pts.push(v[0], v[1], v[2]); shades.push(v[3]); }
      }
      rows.push(row);
    }
    // the back of the skull, sparse, for volume when the head turns
    for (let k = 0; k < 700; k++) {
      const th = Math.random() * Math.PI, y = -0.7 + Math.random() * 1.7, hw = halfWidth(y);
      if (hw < 0.05) continue;
      pts.push(hw * Math.cos(th), y, -0.45 * Math.sin(th) * (hw / 0.8)); shades.push(0.3);
    }
    const egg = []; for (let k = 0; k < pts.length; k += 3) egg.push(...eggPoint(pts[k], pts[k + 1], pts[k + 2]));
    this.face = new THREE.Points(this._geom(pts, { shade: shades, egg }), this.pointMaterial(3.0, 1.0));
    this.head.add(this.face);
    const seg = [], segShade = [];
    const push = (a, b) => { seg.push(a[0], a[1], a[2], b[0], b[1], b[2]); segShade.push(a[3], b[3]); };
    rows.forEach((row, j) => { if (j % 2 === 0) for (let i = 0; i < row.length - 1; i++) push(row[i], row[i + 1]); });
    for (let i = 3; i <= NX; i += 6) for (let j = 0; j < rows.length - 1; j++) push(rows[j][i], rows[j + 1][i]);
    const segEgg = []; for (let k = 0; k < seg.length; k += 3) segEgg.push(...eggPoint(seg[k], seg[k + 1], seg[k + 2]));
    this.lineMat = this.lineMaterial(0.28);
    this.lines = new THREE.LineSegments(this._geom(seg, { shade: segShade, egg: segEgg }), this.lineMat);
    this.head.add(this.lines);
    this._buildBust();
  }

  _buildBust() {
    // neck and shoulders: contour lines only, so the face stays the focus
    const seg = [], shades = [], pts = [], pshade = [];
    const ring = (y, rx, rz, n, from = 0, to = Math.PI) => {
      for (let k = 0; k < n; k++) {
        const a = from + ((to - from) * k) / n, b = from + ((to - from) * (k + 1)) / n;
        const s1 = 0.25 + 0.6 * Math.sin(a), s2 = 0.25 + 0.6 * Math.sin(b);
        seg.push(rx * Math.cos(a), y, rz * Math.sin(a), rx * Math.cos(b), y, rz * Math.sin(b));
        shades.push(s1, s2);
      }
    };
    for (let y = -0.78; y > -1.32; y -= 0.07) ring(y, 0.3 + 0.05 * (-0.78 - y), 0.28, 26);
    for (let k = 0; k < 9; k++) {
      const y = -1.3 - k * 0.055, spread = 0.42 + k * 0.11 + Math.sqrt(k) * 0.1;
      ring(y, Math.min(spread, 1.35), 0.36 + k * 0.012, 44);
    }
    for (let k = 0; k < 500; k++) {
      const a = Math.random() * Math.PI, y = -0.8 - Math.random() * 0.95;
      const rx = y > -1.3 ? 0.3 : Math.min(1.35, 0.42 + (-1.3 - y) * 3.2), rz = y > -1.3 ? 0.28 : 0.38;
      pts.push(rx * Math.cos(a), y, rz * Math.sin(a)); pshade.push(0.2 + 0.5 * Math.sin(a));
    }
    this.bustLines = new THREE.LineSegments(this._geom(seg, { shade: shades }), this.lineMaterial(0.16));
    this.bust = new THREE.Points(this._geom(pts, { shade: pshade }), this.pointMaterial(2.0, 0.6));
    this.scene.add(this.bustLines, this.bust);
  }

  _ring(cx, cy, cz, r, n, flatten = 0.55) {
    const a = [];
    for (let k = 0; k < n; k++) {
      const t = (k / n) * Math.PI * 2;
      a.push(cx + r * Math.cos(t), cy + r * flatten * Math.sin(t), cz);
    }
    return a;
  }

  _buildEyes() {
    this.eyes = [];
    for (const side of [-1, 1]) {
      const g = new THREE.Group();
      const cx = side * 0.29, cy = 0.15, cz = surfaceZ(cx, cy) + 0.02;
      const lid = [];
      for (let k = 0; k <= 36; k++) {
        const u = -1 + (2 * k) / 36, x = u * 0.12, h = Math.cos((u * Math.PI) / 2);
        lid.push(x, 0.05 * h + 0.008 * side * u, 0, x, -0.035 * h, 0);
      }
      const ip = [];
      for (let k = 0; k < 90; k++) {
        const r = 0.042 * Math.sqrt(Math.random()), t = Math.random() * Math.PI * 2;
        ip.push(r * Math.cos(t), r * Math.sin(t) * 0.95, 0.012);
      }
      const lids = new THREE.Points(this._geom(lid, { shade: new Array(lid.length / 3).fill(1) }), this.pointMaterial(2.4, 1));
      const iris = new THREE.Points(this._geom(ip, { shade: new Array(90).fill(1) }), this.pointMaterial(4.4, 1));
      g.add(lids, iris);
      g.position.set(cx, cy, cz);
      this.head.add(g);
      this.eyes.push({ group: g, iris, face: [cx, cy, cz], egg: eggPoint(cx, cy, cz).map((v, i) => (i === 2 ? v + 0.03 : v)) });
    }
  }

  _buildMouth() {
    const n = 46;
    const g = this._geom(new Array(n * 2 * 3).fill(0), { shade: new Array(n * 2).fill(0.95) });
    this.mouthGeo = g;
    this.mouthN = n;
    this.head.add(new THREE.Points(g, this.pointMaterial(3.0, 1)));
    this._mouthShape(0);
  }

  _mouthShape(open) {
    const p = this.mouthGeo.attributes.position.array, n = this.mouthN;
    for (let k = 0; k < n; k++) {
      const u = -1 + (2 * k) / (n - 1), x = u * 0.2;
      const curve = 0.018 * (1 - u * u);
      const yU = -0.47 + curve * 0.4 + open * 0.02 * (1 - u * u);
      const yL = -0.49 - curve - open * 0.09 * (1 - u * u);
      const fz = surfaceZ(x, -0.48) + 0.03, ez = eggPoint(x, -0.48, 1)[2] + 0.03, g = this.growth || 0;
      const z = ez + (fz - ez) * g;
      p.set([x, yU, z], k * 3);
      p.set([x, yL, z], (n + k) * 3);
    }
    this.mouthGeo.attributes.position.needsUpdate = true;
  }

  _buildMotes() {
    const n = this.reduced ? 120 : 520, p = [], s = [];
    for (let k = 0; k < n; k++) {
      const r = 0.3 + Math.random() * 1.25, t = Math.random() * Math.PI * 2;
      p.push(r * Math.cos(t), -2.0 + Math.random() * 3.6, r * Math.sin(t) * 0.6); s.push(Math.random());
    }
    this.motes = new THREE.Points(this._geom(p, { seed: s, shade: new Array(s.length).fill(0.8) }), this.pointMaterial(1.6, 0.55));
    this.scene.add(this.motes);
  }

  _buildBase() {
    const seg = [];
    for (let ring = 0; ring < 4; ring++) {
      const r = 0.45 + ring * 0.18, n = 90;
      for (let k = 0; k < n; k++) {
        const a = (k / n) * Math.PI * 2, b = ((k + 1) / n) * Math.PI * 2;
        if (ring % 2 && k % 3 === 0) continue;
        seg.push(r * Math.cos(a), -1.85, r * Math.sin(a), r * Math.cos(b), -1.85, r * Math.sin(b));  // true circles: perspective flattens them
      }
    }
    this.base = new THREE.LineSegments(this._geom(seg, { shade: new Array(seg.length / 3).fill(0.9) }), this.lineMaterial(0.5));
    this.scene.add(this.base);
  }

  setGrowth(level) { this.growthTarget = Math.max(0, Math.min(1, level)); }

  setState(state) {
    this.state = state;
    this.target.setRGB(...(STATE_COLORS[state] || STATE_COLORS.idle));
  }

  flash(state, ms = 1400) {
    const prev = this.state;
    this.setState(state);
    this.pulse = 1;
    this.uniforms.uGlitch.value = this.reduced ? 0 : 1;
    clearTimeout(this._flashT);
    this._flashT = setTimeout(() => this.setState(prev === state ? "idle" : prev), ms);
  }

  talk(seconds) {
    this.speakUntil = performance.now() + seconds * 1000;
  }

  resize() {
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.position.z = w / h < 0.9 ? 12.5 : 7.0;
    this.camera.updateProjectionMatrix();
  }

  frame(now) {
    const t = (now - this.t0) / 1000;
    this.uniforms.uTime.value = t;
    this.color.lerp(this.target, 0.06);
    this.growth += (this.growthTarget - this.growth) * (this.reduced ? 1 : 0.03);
    const g = this.growth;
    this.uniforms.uGrowth.value = 0.15 + 0.85 * g; // even a hatchling has a hint of a face
    this.uniforms.uDensity.value = 0.3 + 0.7 * g;
    const bust = Math.max(0, (g - 0.45) / 0.55);
    this.bust.material.uniforms.uOpacity.value = 0.6 * bust; this.bustLines.material.uniforms.uOpacity.value = 0.16 * bust;
    this.head.scale.setScalar(0.82 + 0.18 * g);
    for (const e of this.eyes) { e.group.position.set(...e.egg.map((v, i) => v + (e.face[i] - v) * g)); e.group.scale.x = 1 + 0.9 * (1 - g); }
    const thinking = this.state === "thinking";
    // scan band sweeps top to bottom every few seconds (faster while thinking)
    const period = thinking ? 1.1 : 4.5;
    this.uniforms.uScan.value = 1.3 - ((t % period) / period) * 3.2;
    this.pulse *= 0.94;
    this.uniforms.uPulse.value = this.pulse;
    this.uniforms.uGlitch.value *= 0.9;
    if (!this.reduced && Math.random() < 0.004) this.uniforms.uGlitch.value = 0.6;
    // gaze and idle sway
    const sway = this.reduced ? 0 : 0.05 * Math.sin(t * 0.5);
    this.head.rotation.y += (this.pointer.x * 0.35 + sway - this.head.rotation.y) * 0.05;
    this.head.rotation.x += (this.pointer.y * 0.18 - this.head.rotation.x) * 0.05;
    this.head.position.y = this.reduced ? 0 : 0.03 * Math.sin(t * 0.8);
    for (const e of this.eyes) {
      e.iris.position.x = this.pointer.x * 0.035;
      e.iris.position.y = -this.pointer.y * 0.025;
    }
    // blink every few seconds
    if (t > (this.nextBlink || 2)) { this.blink = 1; this.nextBlink = t + 2.5 + Math.random() * 4; }
    this.blink *= 0.8;
    for (const e of this.eyes) e.group.scale.y = (1 + 0.9 * (1 - g)) * (1 - 0.9 * this.blink);
    // mouth
    const speaking = this.speakUntil && now < this.speakUntil;
    const want = speaking ? 0.35 + 0.65 * Math.abs(Math.sin(t * 13) * Math.sin(t * 7.3)) : 0;
    this.mouth += (want - this.mouth) * 0.35;
    this._mouthShape(this.mouth);
    // motes rise; orbit while thinking
    const mp = this.motes.geometry.attributes.position;
    const speed = thinking ? 0.018 : 0.004;
    for (let k = 0; k < mp.count; k++) {
      let y = mp.getY(k) + speed * (0.5 + (k % 7) / 7);
      if (y > 1.6) y = -2.0;
      mp.setY(k, y);
    }
    mp.needsUpdate = true;
    this.motes.rotation.y += thinking ? 0.012 : 0.0015;
    this.base.rotation.y -= thinking ? 0.02 : 0.003;
    this.renderer.render(this.scene, this.camera);
    requestAnimationFrame(this.frame);
  }
}

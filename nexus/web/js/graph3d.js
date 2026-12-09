// The personal knowledge graph in 3D: you at the centre, categories, characteristics, people, goals, projects and the
// typed links between them. Built from /api/profile/graph; after an answer, the items NEXUS actually used light up and
// dots run from you to them (from the task's real context-usage log).
import * as THREE from "../vendor/three.module.min.js";

const TYPE_COLOR = { self: "#f4f8ff", category: "#a27bff", attribute: "#48e0ff", person: "#ff6fb5", pet: "#ff6fb5", organization: "#4f8dff", place: "#4f8dff",
  skill: "#f2c14e", tool: "#f2c14e", interest: "#48e0ff", topic: "#48e0ff", goal: "#f2c14e", project: "#4f8dff", memory: "#45e39a", document: "#ff8f3d", other: "#8697aa" };

export class Graph3D {
  constructor() {
    this.group = new THREE.Group();
    this.group.name = "graph";
    this.nodes = [];
    this.byId = new Map();
    this.edges = [];
    this.flash = new Map();
    this.pulses = [];
  }

  set(data) {
    for (const c of [...this.group.children]) this.group.remove(c);
    this.nodes = data.nodes.map((n, i) => ({ ...n, i, p: new THREE.Vector3((Math.random() - 0.5) * 2, (Math.random() - 0.5) * 2, (Math.random() - 0.5) * 2), v: new THREE.Vector3() }));
    this.byId = new Map(this.nodes.map((n) => [n.id, n]));
    this.edges = data.edges.filter((e) => this.byId.has(e.a) && this.byId.has(e.b));
    const self = this.byId.get("ent_self");
    if (self) self.p.set(0, 0, 0);
    this.layout(260);
    // fit the layout into a sphere of radius 1.3 around you
    const far = Math.max(0.01, ...this.nodes.map((nd) => nd.p.length()));
    for (const nd of this.nodes) nd.p.multiplyScalar(1.3 / far);
    const n = this.nodes.length;
    const pos = new Float32Array(n * 3), col = new Float32Array(n * 3), size = new Float32Array(n), ring = new Float32Array(n);
    this.nodes.forEach((nd, i) => {
      const c = new THREE.Color(nd.status === "proposed" ? "#ffb02e" : TYPE_COLOR[nd.type] || "#8697aa");
      col.set([c.r, c.g, c.b], i * 3);
      size[i] = nd.type === "self" ? 34 : nd.type === "category" ? 20 : 13;
      ring[i] = nd.status === "proposed" ? 1 : 0;
    });
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    g.setAttribute("color", new THREE.BufferAttribute(col, 3));
    g.setAttribute("size", new THREE.BufferAttribute(size, 1));
    g.setAttribute("alpha", new THREE.BufferAttribute(new Float32Array(n).fill(0.9), 1));
    g.setAttribute("ring", new THREE.BufferAttribute(ring, 1));
    this.uniforms = { uPixel: { value: this.pixel || 1 } };
    this.points = new THREE.Points(g, new THREE.ShaderMaterial({
      uniforms: this.uniforms, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      vertexShader: `attribute vec3 color; attribute float size; attribute float alpha; attribute float ring; uniform float uPixel; varying vec3 vC; varying float vA; varying float vR;
        void main(){ vec4 mv = modelViewMatrix * vec4(position,1.0); vC=color; vA=alpha; vR=ring; gl_PointSize = size * uPixel / -mv.z * 0.9; gl_Position = projectionMatrix*mv; }`,
      fragmentShader: `varying vec3 vC; varying float vA; varying float vR;
        void main(){ vec2 c=gl_PointCoord-0.5; float d=sqrt(dot(c,c)); if(d>0.5) discard;
          float b = vR>0.5 ? smoothstep(0.32,0.38,d)*(1.0-smoothstep(0.44,0.5,d)) : 1.0-smoothstep(0.05,0.5,d);
          gl_FragColor=vec4(vC*(1.2), vA*b); }`,
    }));
    this.points.frustumCulled = false;
    const lp = new Float32Array(this.edges.length * 6);
    const lg = new THREE.BufferGeometry();
    lg.setAttribute("position", new THREE.BufferAttribute(lp, 3));
    this.lines = new THREE.LineSegments(lg, new THREE.LineBasicMaterial({ color: "#5fb9e6", transparent: true, opacity: 0.22, blending: THREE.AdditiveBlending, depthWrite: false }));
    this.lines.frustumCulled = false;
    const dg = new THREE.BufferGeometry();
    dg.setAttribute("position", new THREE.BufferAttribute(new Float32Array(300 * 3), 3));
    this.dotMesh = new THREE.Points(dg, new THREE.PointsMaterial({ color: "#45e39a", size: 0.05, transparent: true, opacity: 0.95, blending: THREE.AdditiveBlending, depthWrite: false }));
    this.dotMesh.frustumCulled = false;
    this.group.add(this.lines, this.points, this.dotMesh);
    this.sync();
  }

  layout(iters) {
    const N = this.nodes;
    const adj = this.edges.map((e) => [this.byId.get(e.a), this.byId.get(e.b)]);
    for (let it = 0; it < iters; it++) {
      const temp = 0.06 * (1 - it / iters) + 0.004;
      for (const a of N) a.v.set(0, 0, 0);
      for (let i = 0; i < N.length; i++) for (let j = i + 1; j < N.length; j++) {
        const d = N[i].p.clone().sub(N[j].p);
        const l2 = Math.max(d.lengthSq(), 0.01);
        d.multiplyScalar(0.012 / l2);
        N[i].v.add(d); N[j].v.sub(d);
      }
      for (const [a, b] of adj) {
        const d = b.p.clone().sub(a.p);
        const want = a.type === "self" || b.type === "self" ? 0.75 : 0.45;
        d.multiplyScalar((d.length() - want) * 0.08);
        a.v.add(d); b.v.sub(d);
      }
      for (const a of N) {
        if (a.type === "self") continue;
        a.v.addScaledVector(a.p, -0.004);
        if (a.v.length() > temp) a.v.setLength(temp);
        a.p.add(a.v);
      }
    }
  }

  sync() {
    const pos = this.points.geometry.getAttribute("position").array;
    this.nodes.forEach((n, i) => pos.set([n.p.x, n.p.y, n.p.z], i * 3));
    this.points.geometry.getAttribute("position").needsUpdate = true;
    const lp = this.lines.geometry.getAttribute("position").array;
    this.edges.forEach((e, i) => { const a = this.byId.get(e.a).p, b = this.byId.get(e.b).p; lp.set([a.x, a.y, a.z, b.x, b.y, b.z], i * 6); });
    this.lines.geometry.getAttribute("position").needsUpdate = true;
  }

  // light the items a task really used and send dots from you to each of them
  showUsage(usage) {
    for (const u of usage) {
      if (!u.transmitted) continue;
      const n = this.byId.get(u.item_id);
      if (!n) continue;
      this.flash.set(n.i, 1);
      this.pulses.push({ to: n, t: -Math.random() * 0.3 });
    }
  }

  update(dt) {
    if (!this.points) return;
    const alpha = this.points.geometry.getAttribute("alpha").array;
    for (const [i, v] of this.flash) {
      const nv = v * Math.exp(-dt / 2.5);
      alpha[i] = 0.9 + nv * 2;
      if (nv < 0.02) { this.flash.delete(i); alpha[i] = 0.9; } else this.flash.set(i, nv);
    }
    this.points.geometry.getAttribute("alpha").needsUpdate = true;
    const dp = this.dotMesh.geometry.getAttribute("position").array;
    const self = this.byId.get("ent_self");
    let w = 0;
    this.pulses = this.pulses.filter((p) => (p.t += dt * 0.9) < 1);
    for (const p of this.pulses) {
      if (p.t < 0 || !self || w >= 300) continue;
      const v = self.p.clone().lerp(p.to.p, p.t);
      dp.set([v.x, v.y, v.z], w * 3); w++;
    }
    this.dotMesh.geometry.setDrawRange(0, w);
    this.dotMesh.geometry.getAttribute("position").needsUpdate = true;
  }

  setPixel(v) { this.pixel = v; if (this.uniforms) this.uniforms.uPixel.value = v; }

  pick(ray) {
    let best = null, bd = 0.09;
    for (const n of this.nodes) {
      const d = ray.distanceToPoint(n.p.clone().applyMatrix4(this.group.matrixWorld));
      if (d < bd) { bd = d; best = n; }
    }
    return best;
  }

  labels(camera, w, h) {
    const v = new THREE.Vector3();
    return this.nodes.filter((n) => n.type === "self" || n.type === "category" || this.flash.has(n.i) || this.nodes.length < 60).map((n) => {
      v.copy(n.p).applyMatrix4(this.group.matrixWorld).project(camera);
      return { x: (v.x * 0.5 + 0.5) * w, y: (-v.y * 0.5 + 0.5) * h + 14, text: n.label.length > 34 ? n.label.slice(0, 33) + "…" : n.label, dim: n.status === "proposed", id: n.id };
    }).filter((l) => l.x > -50 && l.x < w + 50);
  }
}

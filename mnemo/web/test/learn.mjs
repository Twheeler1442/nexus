// Does the browser brain learn? Replays held-out simulated people (exported by scripts/export_sim.py) and scores it
// like the Python evaluation: taste AUC on things never mentioned vs kNN, belief accuracy after opinion flips, memory
// questions answered, and milliseconds per message as the store grows.  node test/learn.mjs [--long]
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { enc, newBrain } from "./load.mjs";
import { normPhrase } from "../brain.js";
const here = dirname(fileURLToPath(import.meta.url));
const people = JSON.parse(readFileSync(join(here, "sim.json"), "utf8"));
const auc = (y, s) => { let n = 0, c = 0; y.forEach((yi, i) => y.forEach((yj, j) => { if (yi === 1 && yj === 0) { n++; c += s[i] > s[j] ? 1 : s[i] === s[j] ? 0.5 : 0; } })); return n ? c / n : null; };
const knn = (X, y, x) => { const s = X.map((v, i) => [v.reduce((a, b, k) => a + b * x[k], 0), y[i]]).sort((a, b) => b[0] - a[0]).slice(0, 5); let nu = 0, de = 0; for (const [si, yi] of s) { const w = Math.max(si, 0) + 1e-3; nu += w * yi; de += w; } return nu / de; };
const mean = (a) => a.reduce((x, y) => x + y, 0) / a.length;
const results = [];
for (const P of people) {
  const b = newBrain(P.seed), seen = new Map(), ms = [], probes = []; let flipped = false;
  for (const [ts, text, meta] of P.messages) {
    const t0 = performance.now();
    const out = await b.chat(text, { ts });
    ms.push(performance.now() - t0); b.drain();
    if (meta.kind === "item" || meta.kind === "flip") seen.set(meta.item, meta.liked);
    if (meta.kind === "flip") flipped = true;
    if (meta.kind === "probe") probes.push(out.reply.toLowerCase().includes(P.facts[meta.slot]));
  }
  const held = Object.keys(P.held_out), y = held.map((i) => P.held_out[i]), X = [...seen.keys()].map((i) => enc.encode(i)), ys = [...seen.values()];
  const beliefs = new Map(b.memory.beliefs.filter((x) => x.status === "active" && ["like", "hobby", "dislike"].includes(x.kind)).map((x) => [x.norm, +(x.kind !== "dislike")]));
  const correct = [...seen].map(([i, v]) => beliefs.get(normPhrase(i)) === v);
  results.push({ seed: P.seed, messages: P.messages.length, stage: b.stage().stage.name, params: b.nParams(), experts: [b.prefs, b.habits, b.taste].map((L) => L.net.experts.length),
    auc: auc(y, held.map((i) => b.prefs.score(enc.encode(i)))), knn: auc(y, held.map((i) => knn(X, ys, enc.encode(i)))), network: auc(y, held.map((i) => b.prefs.neural(enc.encode(i)))),
    beliefs: mean(correct), probes: probes.length ? mean(probes) : null, nProbes: probes.length, msFirst50: mean(ms.slice(5, 55)), msLast50: mean(ms.slice(-50)), flipped });
  console.log(JSON.stringify(results[results.length - 1]));
}
const sum = { personas: results.length, auc: mean(results.map((r) => r.auc)), knn: mean(results.map((r) => r.knn)), network: mean(results.map((r) => r.network)),
  beliefs: mean(results.map((r) => r.beliefs)), probes: mean(results.map((r) => r.probes)), probesTotal: results.reduce((s, r) => s + r.nProbes, 0),
  msFirst50: mean(results.map((r) => r.msFirst50)), msLast50: mean(results.map((r) => r.msLast50)) };
console.log("summary", JSON.stringify(sum));
if (process.argv.includes("--long")) { // one person for about 2,000 messages: does it slow down?
  const P = people[0], b = newBrain(7), rows = []; let t = P.messages[0][0], n = 0, bytes = 0, ms = 0;
  for (let rep = 0; rep < 6; rep++) for (const [, text] of P.messages) {
    t += 3600 * 3; const t0 = performance.now(); await b.chat(text, { ts: t }); const ops = b.drain({ learners: n % 10 === 0 }); ms += performance.now() - t0; n++;
    bytes += ops.filter((o) => o.table !== "learners").reduce((s, o) => s + JSON.stringify(o.value || "").length, 0);
    if (n % 250 === 0) { rows.push({ messages: n, msPerMessage: +(ms / 250).toFixed(2), recordBytesPerMessage: Math.round(bytes / 250), params: b.nParams(), episodes: b.memory.eps.length, nodes: b.graph.nodes.size }); console.log(JSON.stringify(rows[rows.length - 1])); ms = 0; bytes = 0; }
  }
  sum.long = rows;
}
writeFileSync(join(here, "learn-results.json"), JSON.stringify({ summary: sum, people: results }, null, 1));
// a regression gate for CI: the browser brain must keep learning people
if (sum.auc < 0.65 || sum.beliefs < 0.95 || sum.probes < 0.9) { console.error("learning regressed", sum); process.exit(1); }

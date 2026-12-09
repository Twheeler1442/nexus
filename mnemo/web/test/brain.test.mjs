// node --test mnemo/web/test/
import test from "node:test";
import assert from "node:assert/strict";
import { enc, data, newBrain } from "./load.mjs";
import { Brain, MoE, perceive, rng, toFirstPerson, stageInfo, normPhrase } from "../brain.js";

const T0 = 1767225600 + 9 * 3600;
const talk = async (b, lines, t = T0) => { let o; for (const l of lines) o = await b.chat(l, { ts: (t += 900) }); return o; };
const close = (a, b, tol = 1e-5) => a.every((v, i) => Math.abs(v - b[i]) < tol);

test("widening an expert keeps what the network computes", () => {
  const r = rng(1), net = new MoE(12, 4, 8, r), x = Float32Array.from({ length: 12 }, () => r() - 0.5);
  const before = Array.from(net.forward(x).h);
  net.experts[0].widen(20, r, 0);
  assert.equal(net.experts[0].width, 20);
  assert.ok(close(before, Array.from(net.forward(x).h)));
});

test("spawning an expert keeps what the network computes at birth", () => {
  const r = rng(2), net = new MoE(10, 4, 8, r), x = Float32Array.from({ length: 10 }, () => r() - 0.5);
  const before = Array.from(net.forward(x).h);
  assert.equal(net.spawn(Float32Array.from({ length: 10 }, () => r()), [], 0), 1);
  assert.ok(close(before, Array.from(net.forward(x).h)));
});

test("perception matches the Python extractor on shared cases", () => {
  const f = (t) => perceive(t).facts.map((x) => `${x.kind}:${x.obj}`);
  assert.deepEqual(f("i love jazz, hiking and board games"), ["like:jazz", "like:hiking", "like:board games"]);
  assert.deepEqual(f("haha tacos is the best"), ["like:tacos"]);
  assert.deepEqual(f("ugh my landlord is ignoring me again"), ["pain:landlord"]);
  assert.ok(f("my sister Liam lives in Boston").includes("person:liam"));
  assert.deepEqual(f("i love how you remember things"), []);
  const o = perceive("actually i don't like sushi anymore");
  assert.equal(o.facts[0].kind, "dislike"); assert.ok(o.facts[0].change);
  assert.ok(perceive("forget about my ex").forget && !perceive("forget about my ex").facts.length);
  assert.ok(perceive("what's my dog's name?").memoryQuery);
});

test("what other bots know turns into first-person facts", () => {
  assert.equal(toFirstPerson("- Likes trail running"), "I like trail running");
  assert.equal(toFirstPerson("The user hates mondays."), "I hate mondays");
  assert.equal(toFirstPerson("Has a dog named Max"), "my dog's name is Max");
  assert.equal(toFirstPerson("Stressed about deadlines"), "I am stressed about deadlines");
  assert.equal(toFirstPerson("Thomas works as a nurse", "Thomas"), "I work as a nurse");
  assert.equal(toFirstPerson("Here is what I know:"), null);
  const b = newBrain(3);
  const prev = b.previewImport("- Likes trail running\n- Lives in Denver\n- Has a sister named Ava");
  const facts = prev.flatMap((p) => p.facts.map((f) => ({ ...f, sentence: p.sentence })));
  assert.equal(facts.length, 3);
  b.commitImport(facts, "ChatGPT", T0);
  const learned = b.memory.active().map((x) => `${x.kind}:${x.norm}:${x.source}`);
  assert.ok(learned.includes("like:trail running:import:ChatGPT") && learned.includes("person:ava:import:ChatGPT"));
  assert.ok(b.graph.nodes.has("thing:trail running") && b.graph.nodes.has("place:denver"));
});

test("a hatchling grows through stages as it learns, and dormant skills stay off until then", async () => {
  const b = newBrain(4);
  const o = await b.chat("hello", { ts: T0 });
  assert.equal(b.stage().stage.id, "hatchling");
  assert.equal(o.trace.length, 8);
  assert.deepEqual(o.trace.filter((s) => !s.active).map((s) => s.stage), ["recall", "anticipate", "verify", "choose"]);
  assert.equal(b.complete("i really"), "");
  await talk(b, ["i love hockey", "i love hiking", "i hate traffic", "i love jazz", "i can't stand sushi", "my dog's name is Mochi", "i live in Denver", "i love camping", "nice day", "ok", "cool", "i love coffee"]);
  assert.equal(b.stage().stage.id, "kid");
  const s = stageInfo(data.stages, { messages: 500, beliefs: 50, vocab: 500, ratings: 100, guess_acc: 0.9 });
  assert.equal(s.stage.id, "sage"); assert.equal(s.next, null);
});

test("changing your mind supersedes the belief and relabels what the network learned", async () => {
  const b = newBrain(5);
  await talk(b, ["i love sushi", "sushi is the best"]);
  const o = await b.chat("actually i don't like sushi anymore", { ts: T0 + 9000 });
  assert.ok(o.trace.find((s) => s.stage === "revise").summary.includes("supersede"));
  assert.equal(b.prefs.episodic.get("sushi").y, 0);
  assert.ok(b.prefs.replay.items.filter((i) => i.key === "sushi").every((i) => i.y === 0));
  assert.ok(!b.graph.edges.get("you|likes|thing:sushi").live && b.graph.edges.get("you|dislikes|thing:sushi").live);
});

test("forgetting erases the memory and every trace of it in the networks", async () => {
  const b = newBrain(6);
  await talk(b, ["i love hockey", "hockey is my favorite", "my dog's name is Mochi", "i love jazz"]);
  b.forget("hockey", T0 + 9999);
  assert.ok(!b.prefs.episodic.has("hockey"));
  assert.ok(b.prefs.replay.items.every((i) => i.key !== "hockey"));
  assert.ok(!b.voice.counts.has("hockey"));
  assert.ok(b.memory.eps.every((e) => !e.text.includes("hockey")));
  assert.ok(!b.graph.nodes.has("thing:hockey"));
  assert.ok(b.memory.active().some((x) => x.norm === "mochi"));
});

test("the guess game scores its guess, then learns", () => {
  const b = newBrain(7);
  for (const [i, v] of [["hiking", "love"], ["camping", "love"], ["kayaking", "love"], ["reality tv", "hate"], ["game shows", "hate"], ["soap operas", "meh"]]) b.teach(i, v, T0);
  assert.equal(b.guesses.length, 5);
  assert.ok(b.guess("fishing").p > b.guess("sitcoms").p);
  assert.ok(b.nextItem());
});

test("saving writes only what changed, and a reload is the same bot", async () => {
  const b = newBrain(8), store = new Map();
  const apply = (ops) => { for (const o of ops) { const t = store.get(o.table) || new Map(); store.set(o.table, t); if (o.value) t.set(o.key, o.value); else t.delete(o.key); } };
  await talk(b, ["i love hiking", "i can't stand traffic", "my sister Ava lives in Boston", "i love jazz"]);
  apply(b.drain());
  const one = (await b.chat("i love tacos", { ts: T0 + 99999 }), b.drain({ learners: false }));
  assert.ok(one.length < 15, `one message wrote ${one.length} records`);
  apply(one); apply(b.drain());
  const tables = Object.fromEntries([...store].map(([k, v]) => [k, [...v.values()]]));
  const c = Brain.fromTables(JSON.parse(JSON.stringify(tables)), enc, data);
  assert.equal(c.nUser, b.nUser); assert.equal(c.memory.active().length, b.memory.active().length); assert.equal(c.graph.nodes.size, b.graph.nodes.size);
  for (const item of ["climbing", "opera", "rush hour"]) assert.ok(Math.abs(c.prefs.score(enc.encode(item)) - b.prefs.score(enc.encode(item))) < 1e-4);
  const d = Brain.fromTables(b.exportAll().tables, enc, data);
  assert.equal(d.table("beliefs").total, b.table("beliefs").total);
});

test("tables and the graph are queryable", async () => {
  const b = newBrain(9);
  await talk(b, ["i love hiking and camping", "my dog's name is Mochi", "i work as a nurse"]);
  const t = b.table("beliefs", { q: "hik" });
  assert.equal(t.total, 1); assert.equal(t.rows[0][0], "hiking");
  const g = b.graphView();
  assert.ok(g.nodes.find((n) => n.id === "you") && g.edges.some((e) => e.rel === "dog"));
  assert.ok(g.edges.some((e) => e.rel === "mentioned with"));
  assert.equal(normPhrase("The Board Games"), "board games");
});

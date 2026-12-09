// MNEMO's brain, in plain JavaScript, so anyone can raise a bot in a browser with nothing to install.
// The same design as the Python package (mnemo/*.py): a frozen word-vector encoder; small growing networks that
// train on every message (mixture of experts with function-preserving spawn and widen, replay, EWC, drift
// detection); a belief memory that revises itself; exact forgetting by retraining; and growth stages that unlock
// skills as the bot learns its person. No dependencies; runs in browsers and in Node for tests.

export const SCHEMA = 1;

// ---------------------------------------------------------------- numerics
export function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
function gauss(r) {
  let u = 0;
  while (!u) u = r();
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * r());
}
const dot = (a, b) => { let s = 0; for (let i = 0; i < a.length; i++) s += a[i] * b[i]; return s; };
const nrm = (a) => Math.sqrt(dot(a, a));
const cos = (a, b) => { const d = nrm(a) * nrm(b); return d > 0 ? dot(a, b) / d : 0; };
function unit(a) { const n = nrm(a) || 1; return Float32Array.from(a, (v) => v / n); }
const sigmoid = (z) => 1 / (1 + Math.exp(-z));
function softmax(z, t = 1) {
  let m = -Infinity; for (const v of z) m = Math.max(m, v / t);
  const e = Array.from(z, (v) => Math.exp(v / t - m)); const s = e.reduce((a, b) => a + b, 0);
  return e.map((v) => v / s);
}
const argmax = (a) => { let k = 0; for (let i = 1; i < a.length; i++) if (a[i] > a[k]) k = i; return k; };
const mean = (a) => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : 0);
const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));
const CRC = (() => { const t = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
function crc32(s) { let c = 0xffffffff; for (const b of new TextEncoder().encode(s)) c = CRC[(c ^ b) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; }

// compact storage: float32 or float16 arrays as base64
function b64enc(u8) {
  if (typeof Buffer !== "undefined") return Buffer.from(u8.buffer, u8.byteOffset, u8.byteLength).toString("base64");
  let s = ""; for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
  return btoa(s);
}
function b64dec(s) {
  if (typeof Buffer !== "undefined") return new Uint8Array(Buffer.from(s, "base64"));
  const bin = atob(s); const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return u;
}
const F = new Float32Array(1), U = new Uint32Array(F.buffer);
function toHalf(v) {
  F[0] = v; const x = U[0]; const sign = (x >>> 16) & 0x8000; const e = ((x >>> 23) & 0xff) - 112; const m = x & 0x7fffff;
  if (e <= 0) return e < -10 ? sign : sign | (((m | 0x800000) >> (1 - e)) + 0x1000) >> 13;
  if (e >= 31) return sign | 0x7c00;
  return sign | ((e << 10) + ((m + 0x1000) >> 13));
}
function fromHalf(h) {
  const s = h & 0x8000 ? -1 : 1, e = (h >> 10) & 0x1f, f = h & 0x3ff;
  if (e === 0) return s * 2 ** -14 * (f / 1024);
  if (e === 31) return f ? NaN : s * Infinity;
  return s * 2 ** (e - 15) * (1 + f / 1024);
}
export const pack32 = (a) => b64enc(new Uint8Array(Float32Array.from(a).buffer));
export const unpack32 = (s) => { const u = b64dec(s); return new Float32Array(u.buffer.slice(u.byteOffset, u.byteOffset + u.byteLength)); };
const pack16 = (a) => b64enc(new Uint8Array(Uint16Array.from(a, toHalf).buffer));
const unpack16 = (s) => { const u = b64dec(s); const h = new Uint16Array(u.buffer.slice(u.byteOffset, u.byteOffset + u.byteLength)); return Float32Array.from(h, fromHalf); };

// ---------------------------------------------------------------- text
const TOKEN = /[a-z0-9]+(?:['’][a-z]+)?|[^\sa-z0-9]/gi;
export const tokens = (t) => (t.match(TOKEN) || []).map((x) => x.toLowerCase().replace(/’/g, "'"));
export const words = (t) => tokens(t).filter((x) => /^[a-z0-9]/.test(x));
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{1F000}-\u{1F2FF}]/gu;
export const SLANG = new Set("lol lmao tbh ngl idk omg btw imo rn ya gonna wanna kinda sorta yeah yep nah dude bro haha hahaha ugh meh yo fr lowkey highkey af u ur thx".split(" "));
const FORMAL = new Set("therefore however regarding furthermore additionally please thank would could appreciate sincerely indeed perhaps nevertheless accordingly".split(" "));
const DETS = new Set(["the", "a", "an", "my", "some", "any", "of", "to"]);
export const normPhrase = (t) => words(t).filter((w) => !DETS.has(w)).join(" ");

export class Encoder {
  /** pack: {dim, words: "w1\nw2...", scale: number[], vecs: base64 int8, ranks: base64 uint32, rank_total} */
  constructor(pack) {
    this.dim = pack.dim;
    this.list = pack.words.split("\n");
    this.vocab = new Map(this.list.map((w, i) => [w, i]));
    this.q = new Int8Array(b64dec(pack.vecs).buffer);
    const r = b64dec(pack.ranks); this.ranks = new Uint32Array(r.buffer.slice(r.byteOffset, r.byteOffset + r.byteLength));
    this.scale = Float32Array.from(pack.scale);
    this.logV = Math.log(pack.rank_total || this.list.length);
    this.cache = new Map();
  }
  rank(w) { const i = this.vocab.get(w); return i === undefined ? 1e9 : this.ranks[i]; }
  word(w) {
    let hit = this.cache.get(w);
    if (hit) return hit;
    const i = this.vocab.get(w), d = this.dim, v = new Float32Array(d);
    let a = 1;
    if (i !== undefined) {
      for (let k = 0; k < d; k++) v[k] = this.q[i * d + k] * this.scale[k];
      const p = 1 / ((this.ranks[i] + 1) * this.logV);
      a = 1e-4 / (1e-4 + p);
    } else { // unknown word (a name, slang, a typo): sum of hashed character n-gram vectors, full weight
      const g = `<${w}>`;
      for (const n of [3, 4, 5]) for (let k = 0; k + n <= g.length; k++) {
        const r = rng(crc32(g.slice(k, k + n)) % 32768 + 1);
        for (let j = 0; j < d; j++) v[j] += gauss(r) / Math.sqrt(d);
      }
      const n = nrm(v) || 1; for (let j = 0; j < d; j++) v[j] /= n;
    }
    hit = [v, a];
    if (this.cache.size > 50000) this.cache.clear();
    this.cache.set(w, hit);
    return hit;
  }
  encode(text) {
    const acc = new Float32Array(this.dim);
    for (const w of words(text)) { const [v, a] = this.word(w); for (let k = 0; k < this.dim; k++) acc[k] += a * v[k]; }
    const n = nrm(acc); if (n > 0) for (let k = 0; k < this.dim; k++) acc[k] /= n;
    return acc;
  }
}

export function styleVector(text) {
  const ws = words(text), n = Math.max(ws.length, 1), raw = text.trim();
  const cnt = (re) => (text.match(re) || []).length;
  return Float32Array.from([
    Math.log1p(ws.length) / 4, ws.reduce((s, w) => s + w.length, 0) / n / 8, Math.min(cnt(EMOJI), 4) / 4, Math.min(cnt(/!/g), 4) / 4,
    Math.min(cnt(/\?/g), 3) / 3, Math.min(cnt(/\b[A-Z]{2,}\b/g), 3) / 3, raw && raw[0] === raw[0].toLowerCase() && /[a-z]/.test(raw[0]) ? 1 : 0,
    ws.filter((w) => SLANG.has(w)).length / n * 4, ws.filter((w) => FORMAL.has(w)).length / n * 4,
    ws.filter((w) => w.includes("'")).length / n * 4, /\.\.\.|…/.test(text) ? 1 : 0]);
}

// ---------------------------------------------------------------- perception (port of mnemo/extract.py)
const STOP = String.raw`(?=\s+(?:and then|but|because|so|when|though|although|since|while|if|lol|haha|lmao|tbh|ngl|honestly|right now|today|tonight|lately|these days)\b|[.!?;]|,(?!\s*[a-z0-9])|$)`;
const OBJ = String.raw`(?<obj>[a-z0-9][a-z0-9 ,'&\-]{1,60}?)`;
const DET = /^(?:the|a|an|my|some|any|all|doing|going|to|being)\s+/;
const TRAIL = /\s+(?:anymore|any more|now|lately|these days|again|too|either|at all|so much|a lot|either way|though|this week|this morning|today|tonight|this year|this month|right now|all day|every day)$/;
const CLAUSE = /\s+(?:is|are|was|were|keeps|keep|has|have|just|never|always|won't|didn't|doesn't)\b.*$/;
const ANYMORE = /\b(?:anymore|any more|no longer|these days|now|nowadays|lately)\b/;
const POS = new Set("love loved like liked enjoy enjoyed great amazing awesome good best fun happy excited glad nice fantastic perfect beautiful favorite favourite relaxing peaceful proud win won incredible wonderful cool chill thanks thank yay stoked pumped fire".split(" "));
const NEG = new Set("hate hated dislike awful terrible worst bad annoying annoyed angry sad tired stressed stress stressful frustrated frustrating boring bored sick ugh exhausted broke broken fail failed failing late pain hurts lonely anxious worried dreading sucks miserable overwhelmed furious disappointed upset rough brutal nightmare".split(" "));
const NEGATORS = new Set("not never no don't dont didn't isn't wasn't can't cannot won't hardly".split(" "));
const FRUSTRATION = /\b(?:ugh|again|so annoying|sick of|tired of|fed up|can't deal|cannot deal|keeps? (?:breaking|failing|happening|crashing)|driving me (?:crazy|nuts)|stressing me out|killing me|over it|wtf|ffs)\b|!!+|\b[A-Z]{3,}\b/g;
const rx = (s, f = "g") => new RegExp(s, f);
const LIKE = [String.raw`\bi (?:really |absolutely |totally |just |still |actually |kinda |kind of |do )?(?:love|like|enjoy|adore|dig)\s+` + OBJ + STOP,
  String.raw`\bi(?:'m| am) (?:really |so |totally |actually )?(?:into|obsessed with|a (?:big |huge )?fan of|hooked on|addicted to)\s+` + OBJ + STOP,
  String.raw`\b(?:can't|cannot) get enough of\s+` + OBJ + STOP,
  String.raw`\bmy favou?rite (?:thing|hobby|food|band|sport|show|movie|game|team|place|snack|drink|book|artist|music|genre|season)? ?is\s+` + OBJ + STOP,
  String.raw`\b` + OBJ + String.raw` (?:is|are) (?:my favou?rite|the best|amazing|awesome|life|everything)\b`].map((s) => rx(s));
const DISLIKE = [String.raw`\bi (?:really |absolutely |totally |just |honestly |actually |kinda |kind of )?(?:hate|dislike|despise|loathe|detest)\s+` + OBJ + STOP,
  String.raw`\bi (?:really |just |honestly |actually )?(?:can't|cannot|could not|couldn't) stand\s+` + OBJ + STOP,
  String.raw`\bi (?:really |just |honestly |actually )?(?:don't|do not|dont) (?:like|love|enjoy)\s+` + OBJ + STOP,
  String.raw`\bi(?:'m| am) (?:not a fan of|over|done with|so over|sick of|tired of)\s+` + OBJ + STOP,
  String.raw`\b(?:not a fan of)\s+` + OBJ + STOP,
  String.raw`\b` + OBJ + String.raw` (?:sucks|is the worst|are the worst|is terrible|is awful|drives me (?:crazy|nuts))\b`].map((s) => rx(s));
const HOBBY = [String.raw`\b(?:i|we) (?:went|go|going|love going|usually go|was out) (?<obj>[a-z]+ing)\b`,
  String.raw`\bspent (?:the|my|all) (?:morning|afternoon|evening|day|weekend|night) (?<obj>[a-z]+ing)\b`,
  String.raw`\bi(?:'m| am) (?:learning|training for|practicing|getting into|taking up)\s+` + OBJ + STOP,
  String.raw`\bmy hobby is\s+` + OBJ + STOP, String.raw`\bmy hobbies are\s+` + OBJ + STOP].map((s) => rx(s));
const PAIN = [String.raw`\b` + OBJ + String.raw` (?:is|are|has been|have been|keeps|keep) (?:stressing me out|killing me|driving me (?:crazy|nuts)|a nightmare|exhausting me|so stressful)`,
  String.raw`\b(?:struggling|dealing|fighting|stuck) with\s+` + OBJ + STOP,
  String.raw`\b(?:frustrated|stressed|annoyed|worried|anxious) (?:about|with|by|over)\s+` + OBJ + STOP,
  String.raw`\bi(?:'m| am) dreading\s+` + OBJ + STOP, String.raw`\b(?:sick|tired) of\s+` + OBJ + STOP,
  String.raw`\bugh,?\s+(?:the |my |more |another )?(?<obj>[a-z][a-z ]{2,30}?) again\b`].map((s) => rx(s));
const GOAL = [rx(String.raw`\b(?:i want to|i wanna|my goal is to|i(?:'m| am) trying to|i(?:'m| am) planning to|i hope to|i need to start)\s+` + OBJ + STOP)];
const REL = "(?<rel>sister|brother|mom|mother|dad|father|wife|husband|partner|girlfriend|boyfriend|son|daughter|best friend|friend|boss|manager|coworker|roommate|grandma|grandpa|aunt|uncle|cousin|kid|baby|dog|cat|puppy|kitten|bird|horse)";
const PERSON = [[rx(String.raw`\bmy ` + REL + String.raw`(?:'s name is|,? named|,? called| is named| is called)\s+(?<obj>[A-Za-z][a-z]+)`), false],
  [rx(String.raw`\b(?<obj>[A-Z][a-z]+),? [Mm]y ` + REL + String.raw`\b`), true], [rx(String.raw`\b[Mm]y ` + REL + String.raw` (?<obj>[A-Z][a-z]+)\b`), true]];
const ATTR = [[String.raw`\bi live in\s+(?<obj>[A-Za-z][A-Za-z .'\-]{1,40}?)` + STOP, "lives in"],
  [String.raw`\bi(?:'m| am) from\s+(?<obj>[A-Za-z][A-Za-z .'\-]{1,40}?)` + STOP, "from"],
  [String.raw`\bi work as\s+(?<obj>[A-Za-z0-9][A-Za-z0-9 .&'\-]{1,40}?)` + STOP, "works as"],
  [String.raw`\bi work (?:at|for|in)\s+(?<obj>[A-Za-z0-9][A-Za-z0-9 .&'\-]{1,40}?)` + STOP, "works at"],
  [String.raw`\bi(?:'m| am) an? (?<obj>[a-z]+ (?:engineer|developer|scientist|analyst|teacher|nurse|designer|manager|student|writer|doctor|lawyer))\b`, "is a"],
  [String.raw`\bmy birthday is (?:on |in )?(?<obj>[A-Za-z0-9 ]{3,20}?)` + STOP, "birthday"],
  [String.raw`\bmy (?<rel>[a-z]+(?: [a-z]+)?) is (?<obj>[A-Za-z0-9][A-Za-z0-9 '\-]{1,30}?)` + STOP, "attr"]].map(([s, a]) => [rx(s), a]);
const CORRECTION = /^\s*(?:no+|nope|wrong|incorrect|not really|that's not|thats not|that is not|that's wrong|thats wrong|actually,? no)\b|\b(?:that's|that is|thats) (?:wrong|not (?:right|true|what i said))\b|\bi never said\b|\byou(?:'re| are) wrong\b|\byou got (?:it|that) wrong\b|\bnot anymore\b/i;
const RETRACT = rx(String.raw`\bi (?:never|didn't|did not|never once) (?:said|say|told you) (?:that )?i (?<rel>like|love|enjoy|hate|dislike|liked|loved)d? ` + OBJ + STOP);
const FORGET = /\b(?:forget|delete|erase|remove) (?:that |about |what i said about |everything about |the fact that )?(?<obj>[^.?!]{2,80})/i;
const MEMQ = /\b(?:what(?:'s| is| are) my|who(?:'s| is) my|do you (?:remember|know)|what do you know about me|what do i (?:like|love|hate)|tell me about me|what have i told you|remind me|where do i)\b/i;
const YES = /^\s*(?:yes|yeah|yep|yup|ya|sure|definitely|totally|of course|absolutely|i do|love (?:it|them|that)|for sure|100%)\b/i;
const NO = /^\s*(?:no|nope|nah|not really|i don't|i do not|hate (?:it|them|that)|not at all|never|no way|meh)\b/i;
const FILLER = new Set([...SLANG, ..."honestly literally seriously really just like so well oh ok okay anyway anyways actually basically totally hmm man wow also".split(" ")]);
const CLAUSE_START = new Set("it it's its that that's this which they they're i i'm you we he she there but because so especially except not although my your our his her".split(" "));
const WH = new Set("how what when why where who whatever whenever".split(" "));
const EMPTY_OBJ = new Set("it that this them you him her me everything things stuff so much".split(" "));

function cleanObj(obj) {
  obj = obj.replace(/^[ '\-]+|[ '\-]+$/g, "").toLowerCase();
  for (let i = 0; i < 3; i++) obj = obj.replace(DET, "");
  const out = [];
  const parts = obj.split(/,\s*(?:and\s+|or\s+)?|\s+(?:and|or|&)\s+/);
  for (let k = 0; k < parts.length; k++) {
    let p = parts[k];
    const pw = p.split(/\s+/).filter(Boolean);
    if (pw.length && WH.has(pw[0])) break;
    if (k && pw.length && (CLAUSE_START.has(pw[0]) || pw.some((w) => ["is", "are", "was", "were", "has", "have"].includes(w)))) break;
    p = p.replace(/^[ '\-]+|[ '\-]+$/g, "").replace(DET, "");
    for (let i = 0; i < 2; i++) p = p.replace(TRAIL, "");
    let ws = p.split(/\s+/).filter(Boolean);
    while (ws.length && FILLER.has(ws[0])) ws = ws.slice(1);
    while (ws.length && FILLER.has(ws[ws.length - 1])) ws = ws.slice(0, -1);
    if (ws.length > 0 && ws.length <= 4 && !ws.every((w) => EMPTY_OBJ.has(w))) out.push(ws.join(" "));
  }
  return out;
}

export function valence(text) {
  const ws = words(text);
  let score = 0, n = 0;
  ws.forEach((w, i) => {
    let s = POS.has(w) ? 1 : NEG.has(w) ? -1 : 0;
    if (!s) return;
    if (ws.slice(Math.max(0, i - 3), i).some((x) => NEGATORS.has(x))) s = -0.7 * s;
    if (i > 0 && ["so", "really", "very", "super", "extremely", "absolutely", "totally"].includes(ws[i - 1])) s *= 1.4;
    score += s; n++;
  });
  if (text.includes("!") && score) score *= 1.15;
  return clamp(score / Math.max(n, 1) * Math.min(1, 0.5 + 0.25 * n), -1, 1);
}

export function perceive(raw) {
  const text = raw.replace(EMOJI, " ").trim();
  const low = text.toLowerCase().replace(/’/g, "'");
  const obs = { facts: [], sentiment: valence(text), frustration: 0, correction: false, forget: null, memoryQuery: false,
    question: text.includes("?") || /^(?:what|who|where|when|why|how)\b(?!')/.test(low.trim()),
    answer: YES.test(low) ? "yes" : NO.test(low) ? "no" : null };
  obs.frustration = Math.min(1, 0.35 * (raw.match(FRUSTRATION) || []).length + Math.max(0, -obs.sentiment) * 0.5);
  obs.correction = CORRECTION.test(low);
  const fm = text.match(FORGET);
  if (fm && /\b(?:forget|delete|erase)\b/.test(low)) obs.forget = fm.groups.obj.trim();
  obs.memoryQuery = MEMQ.test(low);
  const change = ANYMORE.test(low) || obs.correction || /\b(?:actually|now|changed my mind|turns out|over|done with)\b/.test(low);
  const seen = new Set();
  const add = (kind, obj, val, conf, detail = "") => {
    for (const o of cleanObj(obj)) {
      const key = kind + "|" + o + "|" + detail;
      if (!seen.has(key) && o.length > 1) { seen.add(key); obs.facts.push({ kind, obj: o, valence: val, conf, detail, change: change && (kind === "like" || kind === "dislike") }); }
    }
  };
  for (const m of low.matchAll(RETRACT)) for (const o of cleanObj(m.groups.obj)) {
    obs.facts.push({ kind: "retract", obj: o, valence: 0, conf: 0.9, detail: /^[le]/.test(m.groups.rel) ? "like" : "dislike", change: true });
    seen.add("like|" + o + "|"); seen.add("dislike|" + o + "|");
  }
  if (obs.forget) return obs;
  if (!obs.question || low.includes("i ")) {
    for (const re of DISLIKE) for (const m of low.matchAll(re)) add("dislike", m.groups.obj, -1, 0.8);
    const disliked = new Set(obs.facts.map((f) => f.obj));
    for (const re of LIKE) for (const m of low.matchAll(re)) {
      const before = low.slice(0, m.index + m[0].indexOf(m.groups.obj)).slice(-30);
      if (/\b(?:don't|do not|dont|never|not|said)\s+(?:\w+\s+)?(?:i\s+)?(?:\w+\s+)?$/.test(before)) continue;
      for (const o of cleanObj(m.groups.obj)) if (!disliked.has(o)) add("like", o, 1, 0.75);
    }
    for (const re of HOBBY) for (const m of low.matchAll(re)) add("hobby", m.groups.obj, 1, 0.6);
    for (const re of PAIN) for (const m of low.matchAll(re)) add("pain", m.groups.obj.replace(CLAUSE, ""), -1, 0.65 + 0.2 * obs.frustration);
    for (const re of GOAL) for (const m of low.matchAll(re)) add("goal", m.groups.obj, 0.5, 0.6);
    for (const [re, cased] of PERSON) for (const m of (cased ? text : low).matchAll(re)) {
      const name = m.groups.obj;
      if (!["is", "was", "and", "the", "has", "just", "said", "got", "always", "never"].includes(name.toLowerCase())) add("person", name.toLowerCase(), 0, 0.85, m.groups.rel.toLowerCase());
    }
    for (const [re, attr] of ATTR) for (const m of low.matchAll(re)) {
      const detail = attr === "attr" ? m.groups.rel : attr, first = m.groups.obj.split(" ")[0];
      if (attr === "attr" && (["boss", "job", "day", "life", "week", "back", "head", "car", "phone", "internet", "code", "name"].includes(detail.split(" ").pop())
        || obs.facts.some((f) => f.detail === detail) || first.endsWith("ing") || POS.has(first) || NEG.has(first)
        || ["so", "too", "very", "really", "always", "never", "not", "the", "a", "being", "getting"].includes(first) || m.groups.obj.split(" ").length > 3)) continue;
      add("attribute", m.groups.obj, 0, 0.8, detail);
    }
  }
  return obs;
}

export const INTENTS = ["vent", "joy", "dislike", "share", "ask", "chat"];
export function intentOf(obs) {
  const kinds = new Set(obs.facts.map((f) => f.kind));
  if (obs.memoryQuery || (obs.question && !kinds.size)) return 4;
  if (kinds.has("pain")) return 0;
  if (kinds.has("dislike")) return 2;
  if (kinds.has("like") || kinds.has("hobby") || kinds.has("goal")) return 1;
  if (kinds.has("person") || kinds.has("attribute")) return 3;
  if (obs.frustration >= 0.6 || obs.sentiment < -0.4) return 0;
  if (obs.sentiment > 0.4) return 1;
  return 5;
}

// ---------------------------------------------------------------- growing networks
class P { // one parameter tensor: weights, gradient, Adam moments
  constructor(n) { this.w = new Float32Array(n); this.g = new Float32Array(n); this.m = new Float32Array(n); this.v = new Float32Array(n); }
  static of(arr) { const p = new P(arr.length); p.w.set(arr); return p; }
  init(r, s) { for (let i = 0; i < this.w.length; i++) this.w[i] = gauss(r) * s; return this; }
}

class Expert { // x -> silu(W1 x + b1) -> W2 . + b2
  constructor(din, width, dout, r) {
    Object.assign(this, { din, dout, width });
    if (!r) return;
    this.W1 = new P(width * din).init(r, 1 / Math.sqrt(din)); this.b1 = new P(width);
    this.W2 = new P(dout * width).init(r, 1 / Math.sqrt(width)); this.b2 = new P(dout);
  }
  params() { return [this.W1, this.b1, this.W2, this.b2]; }
  forward(x) {
    const { din, width: w, dout } = this, z = new Float32Array(w), a = new Float32Array(w), y = new Float32Array(dout);
    for (let j = 0; j < w; j++) { let s = this.b1.w[j]; const o = j * din; for (let i = 0; i < din; i++) s += this.W1.w[o + i] * x[i]; z[j] = s; a[j] = s * sigmoid(s); }
    for (let k = 0; k < dout; k++) { let s = this.b2.w[k]; const o = k * w; for (let j = 0; j < w; j++) s += this.W2.w[o + j] * a[j]; y[k] = s; }
    return { z, a, y };
  }
  backward(x, c, dy) {
    const { din, width: w, dout } = this, da = new Float32Array(w);
    for (let k = 0; k < dout; k++) { const d = dy[k]; if (!d) continue; this.b2.g[k] += d; const o = k * w; for (let j = 0; j < w; j++) { this.W2.g[o + j] += d * c.a[j]; da[j] += this.W2.w[o + j] * d; } }
    for (let j = 0; j < w; j++) {
      const s = sigmoid(c.z[j]), dz = da[j] * (s + c.z[j] * s * (1 - s));
      if (!dz) continue; this.b1.g[j] += dz; const o = j * din; for (let i = 0; i < din; i++) this.W1.g[o + i] += dz * x[i];
    }
  }
  clone(r, noise) {
    const e = new Expert(this.din, this.width, this.dout, null);
    for (const k of ["W1", "b1", "W2", "b2"]) { e[k] = P.of(this[k].w); if (noise) for (let i = 0; i < e[k].w.length; i++) e[k].w[i] += noise * gauss(r); }
    return e;
  }
  widen(nw, r, noise = 1e-3) { // Net2WiderNet: copy hidden units, split their outgoing weights; same function
    const w = this.width; if (nw <= w) return;
    const map = Array.from({ length: nw }, (_, j) => (j < w ? j : Math.floor(r() * w)));
    const count = new Array(w).fill(0); map.forEach((u) => count[u]++);
    const W1 = new P(nw * this.din), b1 = new P(nw), W2 = new P(this.dout * nw);
    for (let j = 0; j < nw; j++) {
      const u = map[j]; b1.w[j] = this.b1.w[u];
      for (let i = 0; i < this.din; i++) W1.w[j * this.din + i] = this.W1.w[u * this.din + i] + (j >= w ? noise * gauss(r) : 0);
      for (let k = 0; k < this.dout; k++) W2.w[k * nw + j] = this.W2.w[k * w + u] / count[u];
    }
    Object.assign(this, { W1, b1, W2, width: nw });
  }
  toJSON() { return { width: this.width, W1: pack32(this.W1.w), b1: pack32(this.b1.w), W2: pack32(this.W2.w), b2: pack32(this.b2.w) }; }
  static load(o, din, dout) { const e = new Expert(din, o.width, dout, null); for (const k of ["W1", "b1", "W2", "b2"]) e[k] = P.of(unpack32(o[k])); return e; }
}

export class MoE { // a gated mixture of experts that can add experts and widen them
  constructor(din, dout, width, r, opts = {}) {
    Object.assign(this, { din, dout, r, maxExperts: opts.maxExperts || 8, maxWidth: opts.maxWidth || 96, nProtos: opts.protos || 16 });
    this.experts = [new Expert(din, width, dout, r)];
    this.gw = [new P(din)]; this.gb = [new P(1)];
    this.cent = [new Float32Array(din)]; this.mass = [0]; this.protos = [[]]; this.routing = [1];
  }
  params() { return [...this.experts.flatMap((e) => e.params()), ...this.gw, ...this.gb]; }
  nParams() { return this.params().reduce((s, p) => s + p.w.length, 0); }
  gate(x) { return softmax(this.experts.map((_, i) => this.gb[i].w[0] + dot(this.gw[i].w, x))); }
  forward(x) {
    const g = this.gate(x), caches = this.experts.map((e) => e.forward(x)), h = new Float32Array(this.dout);
    caches.forEach((c, i) => { for (let k = 0; k < this.dout; k++) h[k] += g[i] * c.y[k]; });
    return { g, caches, h };
  }
  backward(x, f, dh) {
    const dg = f.caches.map((c) => dot(dh, c.y));
    let s = 0; f.g.forEach((gi, i) => (s += gi * dg[i]));
    this.experts.forEach((e, i) => {
      e.backward(x, f.caches[i], Float32Array.from(dh, (v) => v * f.g[i]));
      const dz = f.g[i] * (dg[i] - s); this.gb[i].g[0] += dz;
      for (let k = 0; k < this.din; k++) this.gw[i].g[k] += dz * x[k];
    });
  }
  track(x, g, learnProtos = true) {
    g.forEach((w, i) => {
      if (w <= 1e-6) return;
      if (!this.mass[i]) this.cent[i] = Float32Array.from(x); else for (let k = 0; k < this.din; k++) this.cent[i][k] = 0.95 * this.cent[i][k] + 0.05 * x[k];
      this.mass[i] = 0.999 * this.mass[i] + w;
    });
    this.routing = g.map((v) => Math.round(v * 1e4) / 1e4);
    if (learnProtos) this.absorb(argmax(g), x);
  }
  absorb(i, x, newSlot = 0.15) { // online k-means prototypes of the inputs each expert owns
    const P_ = this.protos[i];
    if (!P_.length) { P_.push({ v: Float32Array.from(x), n: 1 }); return; }
    let best = 0, bd = Infinity;
    P_.forEach((p, j) => { const d = 1 - cos(p.v, x); if (d < bd) { bd = d; best = j; } });
    if (bd > newSlot && P_.length < this.nProtos) { P_.push({ v: Float32Array.from(x), n: 1 }); return; }
    const p = P_[best]; p.n++; const lr = 1 / Math.min(p.n, 20);
    for (let k = 0; k < this.din; k++) p.v[k] += (x[k] - p.v[k]) * lr;
  }
  novelty(x) { // distance to the nearest prototype of any expert
    let best = -1, any = false;
    for (const P_ of this.protos) for (const p of P_) { any = true; best = Math.max(best, cos(p.v, x)); }
    if (!any) for (const c of this.cent) best = Math.max(best, cos(c, x));
    return 1 - best;
  }
  spawn(center, members = [], noise = 0.01) { // neurogenesis, function-preserving at birth when noise is 0
    if (this.experts.length >= this.maxExperts) return -1;
    let parent = 0, bs = -Infinity;
    this.cent.forEach((c, i) => { const s = cos(c, center); if (s > bs) { bs = s; parent = i; } });
    this.experts.push(this.experts[parent].clone(this.r, noise));
    this.gb[parent].w[0] -= Math.log(2);
    const dir = new Float32Array(this.din); for (let k = 0; k < this.din; k++) dir[k] = center[k] - this.cent[parent][k];
    const nudge = unit(dir);
    this.gw.push(P.of(this.gw[parent].w.map((v, k) => v + (noise ? 0.5 * nudge[k] : 0))));
    this.gb.push(P.of(this.gb[parent].w));
    this.cent.push(Float32Array.from(center)); this.mass.push(1); this.protos.push([]);
    const i = this.experts.length - 1;
    for (const m of members.slice(0, this.nProtos)) this.absorb(i, m);
    return i;
  }
  widen(i) { const e = this.experts[i], nw = Math.min(this.maxWidth, Math.ceil(e.width * 1.5)); e.widen(nw, this.r); return nw; }
  describe() { return { experts: this.experts.map((e, i) => ({ width: e.width, mass: Math.round(this.mass[i] * 100) / 100 })), routing: this.routing }; }
  toJSON() {
    return { experts: this.experts.map((e) => e.toJSON()), gw: this.gw.map((p) => pack32(p.w)), gb: this.gb.map((p) => p.w[0]),
      cent: this.cent.map((c) => pack16(c)), mass: this.mass, protos: this.protos.map((ps) => ps.map((p) => [pack16(p.v), p.n])) };
  }
  load(o) {
    this.experts = o.experts.map((e) => Expert.load(e, this.din, this.dout));
    this.gw = o.gw.map((s) => P.of(unpack32(s))); this.gb = o.gb.map((v) => P.of([v]));
    this.cent = o.cent.map(unpack16); this.mass = o.mass.slice();
    this.protos = o.protos.map((ps) => ps.map(([v, n]) => ({ v: unpack16(v), n })));
    this.routing = new Array(this.experts.length).fill(1 / this.experts.length);
  }
}

class Replay { // reservoir of past examples; corrections relabel and upweight, forgetting drops
  constructor(cap, r) { this.cap = cap; this.r = r; this.items = []; this.seen = 0; }
  add(x, y, key, w = 1) {
    this.seen++;
    const it = { x: Float32Array.from(x), y, key, w };
    if (this.items.length < this.cap) this.items.push(it);
    else { const j = Math.floor(this.r() * this.seen); if (j < this.cap) this.items[j] = it; }
  }
  sample(k) {
    if (!this.items.length) return [];
    const tot = this.items.reduce((s, it) => s + it.w, 0), out = [];
    for (let n = 0; n < k; n++) { let t = this.r() * tot; for (const it of this.items) { t -= it.w; if (t <= 0) { out.push(it); break; } } }
    return out;
  }
  relabel(key, y, w = 3) { let n = 0; for (const it of this.items) if (it.key === key) { it.y = y; it.w = w; n++; } return n; }
  drop(key) { const n = this.items.length; this.items = this.items.filter((it) => it.key !== key); return n - this.items.length; }
  toJSON() { return { seen: this.seen, x: pack16(this.items.flatMap((it) => Array.from(it.x))), meta: this.items.map((it) => [it.y, it.key, it.w]) }; }
  load(o, din) {
    const X = unpack16(o.x); this.seen = o.seen;
    this.items = o.meta.map(([y, key, w], i) => ({ x: X.slice(i * din, (i + 1) * din), y, key, w }));
  }
}

class PageHinkley { // flags a sustained rise in loss: the person changed
  constructor(delta = 0.05, threshold = 4, warmup = 30) { Object.assign(this, { delta, threshold, warmup }); this.reset(); }
  reset() { this.n = 0; this.mean = 0; this.cum = 0; this.min = 0; }
  update(x) {
    this.n++; this.mean += (x - this.mean) / this.n; this.cum += x - this.mean - this.delta; this.min = Math.min(this.min, this.cum);
    if (this.n > this.warmup && this.cum - this.min > this.threshold) { this.reset(); return true; }
    return false;
  }
}

export const GROWTH = { warmup: 25, noveltyZ: 1.0, surprise: 1.5, novelNeeded: 4, window: 40, cooldown: 30, plateau: 60, widenAbove: 0.35, maxParams: 120000 };

export class Learner { // test-then-train online learner on a growing mixture of experts
  constructor(name, din, nOut, { width = 16, dout = 16, task = "binary", wide = 0, seed = 0, noise = 0, replay = 400, k = 6, lr = 3e-3, growth = true } = {}) {
    Object.assign(this, { name, din, nOut, task, nWide: wide, noise, k, lr, growthOn: growth });
    this.r = rng(seed * 7919 + 13);
    this.net = new MoE(din, dout, width, this.r);
    this.H = new P(nOut * dout).init(this.r, 1 / Math.sqrt(dout)); this.hb = new P(nOut);
    if (wide) { this.Wd = new P(nOut * wide); this.bd = new P(nOut); }
    this.replay = new Replay(replay, this.r); this.drift = new PageHinkley();
    this.steps = 0; this.t = 0; this.losses = []; this.curve = []; this.events = []; this.window = [];
    this.dist = [0, 0, 0]; this.best = Infinity; this.sinceBest = 0; this.sinceGrowth = 0; this.boost = 0;
    this.T = 1; this.calib = []; this.anchors = null; this.hold = false;
  }
  deep() { return [...this.net.params(), this.H, this.hb]; }
  params() { return this.Wd ? [...this.deep(), this.Wd, this.bd] : this.deep(); }
  nParams() { return this.params().reduce((s, p) => s + p.w.length, 0); }
  forward(x) {
    const f = this.net.forward(x), out = new Float32Array(this.nOut), dout = this.net.dout, off = this.din - this.nWide;
    for (let k = 0; k < this.nOut; k++) {
      let s = this.hb.w[k]; for (let j = 0; j < dout; j++) s += this.H.w[k * dout + j] * f.h[j];
      if (this.Wd) { s += this.bd.w[k]; for (let i = 0; i < this.nWide; i++) s += this.Wd.w[k * this.nWide + i] * x[off + i]; }
      out[k] = s;
    }
    return { f, out };
  }
  prob(out) { return this.task === "binary" ? [sigmoid(out[0] / this.T)] : softmax(out, this.T); }
  lossOf(out, y) {
    if (this.task === "binary") { const z = out[0]; return Math.max(z, 0) - z * y + Math.log1p(Math.exp(-Math.abs(z))); }
    const p = softmax(out); return -Math.log(Math.max(p[y], 1e-9));
  }
  dOut(out, y) { if (this.task === "binary") return [sigmoid(out[0]) - y]; const p = softmax(out); p[y] -= 1; return p; }
  predict(x) { return this.prob(this.forward(x).out); }
  accum(x, y, w, noisy) {
    const xin = noisy && this.noise ? Float32Array.from(x, (v) => v + this.noise * gauss(this.r)) : x;
    const { f, out } = this.forward(xin), d = this.dOut(out, y).map((v) => v * w), dout = this.net.dout, dh = new Float32Array(dout), off = this.din - this.nWide;
    for (let k = 0; k < this.nOut; k++) {
      this.hb.g[k] += d[k];
      for (let j = 0; j < dout; j++) { this.H.g[k * dout + j] += d[k] * f.h[j]; dh[j] += this.H.w[k * dout + j] * d[k]; }
      if (this.Wd) { this.bd.g[k] += d[k]; for (let i = 0; i < this.nWide; i++) this.Wd.g[k * this.nWide + i] += d[k] * xin[off + i]; }
    }
    this.net.backward(xin, f, dh);
  }
  step(batch) {
    const ps = this.params(); for (const p of ps) p.g.fill(0);
    let ws = 0; for (const [x, y, w] of batch) { this.accum(x, y, w, true); ws += w; }
    let g2 = 0;
    for (const p of ps) for (let i = 0; i < p.g.length; i++) { p.g[i] /= ws; g2 += p.g[i] * p.g[i]; }
    if (this.anchors) for (const [p, a] of this.anchors) if (a.w.length === p.w.length) for (let i = 0; i < p.w.length; i++) p.g[i] += 10 * a.F[i] * (p.w[i] - a.w[i]);
    const clip = Math.sqrt(g2) > 5 ? 5 / Math.sqrt(g2) : 1;
    this.t++;
    const lr = this.lr * (this.boost > 0 ? 3 : 1), b1 = 0.9, b2 = 0.999, c1 = 1 - b1 ** this.t, c2 = 1 - b2 ** this.t;
    for (const p of ps) {
      const plr = p === this.Wd || p === this.bd ? lr * 10 : lr;
      for (let i = 0; i < p.w.length; i++) {
        const g = p.g[i] * clip; p.m[i] = b1 * p.m[i] + (1 - b1) * g; p.v[i] = b2 * p.v[i] + (1 - b2) * g * g;
        p.w[i] -= plr * (p.m[i] / c1) / (Math.sqrt(p.v[i] / c2) + 1e-8);
      }
    }
    this.boost = Math.max(0, this.boost - 1);
  }
  observe(x, y, { key = null, weight = 1, steps = 1 } = {}) {
    const { out } = this.forward(x), pred = this.prob(out), loss = this.lossOf(out, y);
    this.losses.push(loss); if (this.losses.length > 400) this.losses.shift();
    this.calib.push([Array.from(out), y]); if (this.calib.length > 300) this.calib.shift();
    this.curve.push([this.steps, Math.round(loss * 1e4) / 1e4, this.nParams(), this.net.experts.length]);
    if (this.curve.length > 2000) this.curve.splice(0, this.curve.length - 2000);
    const events = this.growthOn ? this.maybeGrow(x, loss) : [];
    if (this.drift.update(loss)) { this.boost = 25; events.push(this.log("drift", { loss: Math.round(loss * 1000) / 1000 })); }
    for (let s = 0; s < steps; s++) this.step([[x, y, weight], ...this.replay.sample(this.k).map((b) => [b.x, b.y, 1])]);
    this.net.track(x, this.net.gate(x), !this.hold);
    this.replay.add(x, y, key, weight);
    this.steps++;
    return { pred, loss, events };
  }
  maybeGrow(x, loss) {
    const G = GROWTH, ev = []; this.sinceGrowth++;
    const d = this.net.novelty(x), [n, mu, m2] = this.dist, sd = Math.sqrt(m2 / Math.max(n - 1, 1)), meanLoss = mean(this.losses);
    const novel = n > G.warmup && d > mu + G.noveltyZ * Math.max(sd, 0.02);
    const cand = novel && loss > G.surprise * meanLoss; // unfamiliar and mispredicted
    this.hold = cand;
    if (!novel) { const n1 = n + 1, dl = d - mu, mu1 = mu + dl / n1; this.dist = [n1, mu1, m2 + dl * (d - mu1)]; }
    this.window.push([cand, Float32Array.from(x), loss]); if (this.window.length > G.window) this.window.shift();
    const hits = this.window.filter((w) => w[0]);
    if (hits.length >= G.novelNeeded && this.sinceGrowth > G.cooldown && this.nParams() < G.maxParams && this.steps > G.warmup) {
      const c = new Float32Array(this.din); for (const h of hits) for (let k = 0; k < this.din; k++) c[k] += h[1][k] / hits.length;
      const i = this.net.spawn(c, hits.map((h) => h[1]));
      if (i >= 0) { this.window = []; this.sinceGrowth = 0; ev.push(this.log("spawn", { expert: i, params: this.nParams() })); }
    }
    const recent = mean(this.losses.slice(-G.window));
    if (recent < this.best - 1e-3) { this.best = recent; this.sinceBest = 0; } else this.sinceBest++;
    if (this.sinceBest > G.plateau && recent > G.widenAbove && this.sinceGrowth > G.cooldown && this.steps > G.warmup && this.nParams() < G.maxParams) {
      const i = argmax(this.net.mass.slice(0, this.net.experts.length));
      if (this.net.experts[i].width < this.net.maxWidth) { const w = this.net.widen(i); this.sinceBest = 0; this.sinceGrowth = 0; ev.push(this.log("widen", { expert: i, width: w, params: this.nParams() })); }
    }
    return ev;
  }
  log(event, data) { const e = { event, learner: this.name, step: this.steps, ...data }; this.events.push(e); if (this.events.length > 300) this.events.shift(); return e; }
  relabel(key, y) { const n = this.replay.relabel(key, y); if (n) this.log("relabel", { key, n }); return n; }
  forget(key) { return this.replay.drop(key); }
  consolidate() { // sleep: rehearse, anchor with EWC (diagonal Fisher), recalibrate confidence
    if (this.replay.items.length < 10) return null;
    for (let s = 0; s < 20; s++) this.step(this.replay.sample(8).map((b) => [b.x, b.y, 1]));
    const deep = this.deep(), Fs = deep.map((p) => new Float32Array(p.w.length)), m = 40;
    for (const b of this.replay.sample(m)) {
      for (const p of this.params()) p.g.fill(0);
      this.accum(b.x, b.y, 1, false);
      deep.forEach((p, j) => { for (let i = 0; i < p.g.length; i++) Fs[j][i] += p.g[i] * p.g[i] / m; });
    }
    this.anchors = new Map(deep.map((p, j) => [p, { w: Float32Array.from(p.w), F: Fs[j] }]));
    this.recalibrate();
    return this.log("consolidate", { params: this.nParams(), temperature: this.T });
  }
  recalibrate() {
    if (this.calib.length < 30) return;
    let best = this.T, bl = Infinity;
    for (let k = 0; k < 25; k++) {
      const t = 0.25 * 16 ** (k / 24); let l = 0;
      for (const [o, y] of this.calib) l += this.task === "binary" ? -Math.log(Math.max(y ? sigmoid(o[0] / t) : 1 - sigmoid(o[0] / t), 1e-9)) : -Math.log(Math.max(softmax(o, t)[y], 1e-9));
      if (l < bl) { bl = l; best = t; }
    }
    this.T = best;
  }
  describe(points = 100) {
    const c = this.curve, stepN = Math.max(1, Math.floor(c.length / points)), thin = [];
    for (let i = 0; i < c.length; i += stepN) { const w = c.slice(Math.max(0, i - 10), i + 1); thin.push({ step: c[i][0], loss: mean(w.map((r) => r[1])), params: c[i][2] }); }
    return { name: this.name, steps: this.steps, params: this.nParams(), experts: this.net.experts.length, widths: this.net.experts.map((e) => e.width),
      net: this.net.describe(), curve: thin, growth: this.events.filter((e) => ["spawn", "widen", "drift"].includes(e.event)).slice(-12) };
  }
  toJSON() {
    return { steps: this.steps, net: this.net.toJSON(), H: pack32(this.H.w), hb: pack32(this.hb.w), Wd: this.Wd ? pack32(this.Wd.w) : null, bd: this.bd ? pack32(this.bd.w) : null,
      replay: this.replay.toJSON(), curve: this.curve.slice(-800), events: this.events.slice(-150), dist: this.dist, best: Number.isFinite(this.best) ? this.best : 1e9,
      T: this.T, losses: this.losses.slice(-200), calib: this.calib.slice(-150) };
  }
  load(o) {
    this.steps = o.steps; this.net.load(o.net); this.H = P.of(unpack32(o.H)); this.hb = P.of(unpack32(o.hb));
    if (this.Wd && o.Wd) { this.Wd = P.of(unpack32(o.Wd)); this.bd = P.of(unpack32(o.bd)); }
    this.replay.load(o.replay, this.din); this.curve = o.curve; this.events = o.events; this.dist = o.dist; this.best = o.best;
    this.T = o.T; this.losses = o.losses; this.calib = o.calib;
  }
}

// ---------------------------------------------------------------- the learners
const shrunkKnn = (sims, ys, k) => {
  const idx = sims.map((s, i) => [s, i]).sort((a, b) => b[0] - a[0]).slice(0, k);
  let num = 0.25, den = 0.5; for (const [s, i] of idx) { const w = Math.max(s, 0) + 1e-3; num += w * ys[i]; den += w; }
  return num / den;
};

export class Prefs extends Learner { // fast episodic memory + slow network, trusted by track record (Hedge on Brier)
  constructor(dim, seed, growth = true) { super("preferences", dim, 1, { width: 16, task: "binary", seed, noise: 0.1, growth }); this.episodic = new Map(); this.hedge = { neural: 0, episodic: 0, n: 0 }; }
  recall(x) {
    const vals = [...this.episodic.values()];
    if (vals.length < 3 || new Set(vals.map((v) => v.y)).size < 2) return null;
    return shrunkKnn(vals.map((v) => dot(v.x, x)), vals.map((v) => v.y), 5);
  }
  neural(x) { return this.predict(x)[0]; }
  trust() { if (this.hedge.n < 3) return 0.5; const a = -4 * this.hedge.episodic, b = -4 * this.hedge.neural, m = Math.max(a, b); return Math.exp(a - m) / (Math.exp(a - m) + Math.exp(b - m)); }
  score(x) { const n = this.neural(x), e = this.recall(x); if (e === null) return n; const w = this.trust(); return (1 - w) * n + w * e; }
  learn(x, liked, key, weight = 1) {
    if (!this.episodic.has(key)) {
      const e = this.recall(x);
      if (e !== null) { const y = +liked, h = this.hedge; h.neural = 0.97 * h.neural + (this.neural(x) - y) ** 2; h.episodic = 0.97 * h.episodic + (e - y) ** 2; h.n++; }
    }
    const r = this.observe(x, +liked, { key, weight, steps: 3 });
    this.episodic.set(key, { x: Float32Array.from(x), y: +liked });
    return r;
  }
  relabel(key, y) { const e = this.episodic.get(key); if (e) e.y = y; return super.relabel(key, y); }
  forget(key) { this.episodic.delete(key); return super.forget(key); }
  toJSON() { return { ...super.toJSON(), hedge: this.hedge, episodic: [...this.episodic].map(([k, v]) => [k, v.y]) }; }
  load(o, enc) { super.load(o); this.hedge = o.hedge; this.episodic = new Map(o.episodic.map(([k, y]) => [k, { x: enc.encode(k), y }])); }
}

const N_RHYTHM = 8 + 5 + INTENTS.length;
export function timeParts(ts) { const d = new Date(ts * 1000); return { hour: d.getHours() + d.getMinutes() / 60, wd: (d.getDay() + 6) % 7 }; }
function rhythm(ts, prev) {
  const { hour, wd } = timeParts(ts), v = new Float32Array(N_RHYTHM);
  v[Math.floor(hour / 3)] = 1;
  v.set([Math.sin(2 * Math.PI * hour / 24), Math.cos(2 * Math.PI * hour / 24), Math.sin(2 * Math.PI * wd / 7), Math.cos(2 * Math.PI * wd / 7), wd >= 5 ? 1 : 0], 8);
  if (prev >= 0) v[13 + prev] = 1;
  return v;
}

export class Habits extends Learner { // what kind of message comes next: wide & deep network + smoothed rhythm counts
  constructor(dim, seed, growth = true) {
    super("habits", 2 * dim + N_RHYTHM, INTENTS.length, { width: 24, task: "multiclass", wide: N_RHYTHM, seed, growth });
    this.dim = dim; this.counts = new Array(8 * 2 * 6).fill(1); this.trans = new Array(7 * 6).fill(1);
  }
  context(ts, prevIntent, prevCentroid, recent) { const c = new Float32Array(this.din); c.set(prevCentroid, 0); c.set(recent, this.dim); c.set(rhythm(ts, prevIntent), 2 * this.dim); return c; }
  slot(c) { const r = c.subarray(2 * this.dim), b = argmax(r.subarray(0, 8)), w = r[12] > 0.5 ? 1 : 0, pv = r.subarray(13); const prev = Math.max(...pv) > 0 ? argmax(pv) : 6; return [b, w, prev]; }
  fast(c) {
    const [b, w, prev] = this.slot(c), p = this.counts.slice((b * 2 + w) * 6, (b * 2 + w) * 6 + 6), q = this.trans.slice(prev * 6, prev * 6 + 6);
    const ps = p.reduce((a, x) => a + x, 0), qs = q.reduce((a, x) => a + x, 0), z = p.map((v, i) => (v / ps) * (q[i] / qs)), zs = z.reduce((a, x) => a + x, 0);
    return z.map((v) => v / zs);
  }
  learn(c, intent) {
    const fast = this.fast(c), r = this.observe(c, intent, { steps: 2 });
    const pred = r.pred.map((v, i) => 0.5 * v + 0.5 * fast[i]);
    const [b, w, prev] = this.slot(c); this.counts[(b * 2 + w) * 6 + intent]++; this.trans[prev * 6 + intent]++;
    return { ...r, pred, hit: argmax(pred) === intent };
  }
  forecast(c) { const n = this.predict(c), f = this.fast(c); return n.map((v, i) => 0.5 * v + 0.5 * f[i]); }
  toJSON() { return { ...super.toJSON(), counts: this.counts, trans: this.trans }; }
  load(o) { super.load(o); this.counts = o.counts; this.trans = o.trans; }
}

export const REPLY_DIMS = 16 + 11 + 3;
export function replyFeatures(replyEmb, text, userEmb, usedMemory, asks) {
  const f = new Float32Array(REPLY_DIMS); f.set(replyEmb.subarray(0, 16), 0); f.set(styleVector(text), 16);
  f[27] = nrm(userEmb) > 0 ? dot(replyEmb, userEmb) : 0; f[28] = usedMemory ? 1 : 0; f[29] = asks ? 1 : 0; return f;
}
export class Taste extends Learner { // a personal reward model over candidate replies
  constructor(seed, growth = true) { super("reply_taste", REPLY_DIMS, 1, { width: 16, task: "binary", wide: 14, seed, growth }); }
  learn(f, liked, key) { return this.observe(f, +liked, { key, steps: 3 }); }
  rank(fs) { return fs.map((f) => this.predict(f)[0]); }
}

export class Voice { // a small neural language model of how you write; its vocabulary grows with yours
  constructor(enc, seed = 0, { emb = 24, hidden = 48, ctx = 3, maxVocab = 2000 } = {}) {
    Object.assign(this, { enc, E: emb, Hd: hidden, C: ctx, maxVocab });
    this.r = rng(seed * 31 + 5);
    this.itos = ["<s>", "<unk>", "</s>"]; this.stoi = new Map(this.itos.map((w, i) => [w, i])); this.counts = new Map();
    this.emb = []; for (let i = 0; i < 3; i++) this.emb.push(this.newEmb(null));
    this.W1 = new P(hidden * emb * ctx).init(this.r, 1 / Math.sqrt(emb * ctx)); this.b1 = new P(hidden);
    this.out = []; this.ob = []; for (let i = 0; i < 3; i++) { this.out.push(Float32Array.from({ length: hidden }, () => gauss(this.r) * 0.05)); this.ob.push(0); }
    this.recent = []; this.ppl = []; this.newWords = [];
  }
  newEmb(w) {
    const v = new Float32Array(this.E);
    if (w) { const [wv] = this.enc.word(w); const n = nrm(wv) || 1; for (let k = 0; k < this.E; k++) v[k] = 0.6 * wv[k] / n; }
    else for (let k = 0; k < this.E; k++) v[k] = gauss(this.r) * 0.1;
    return v;
  }
  get vocab() { return this.itos.length - 3; }
  nParams() { return this.itos.length * (this.E + this.Hd + 1) + this.W1.w.length + this.Hd; }
  grow(toks) {
    const fresh = [];
    for (const t of toks) {
      const c = (this.counts.get(t) || 0) + 1; this.counts.set(t, c);
      if (c >= 2 && !this.stoi.has(t) && this.itos.length < this.maxVocab + 3) {
        this.stoi.set(t, this.itos.length); this.itos.push(t); this.emb.push(this.newEmb(t));
        this.out.push(Float32Array.from({ length: this.Hd }, () => gauss(this.r) * 0.05)); this.ob.push(0); fresh.push(t);
      }
    }
    return fresh;
  }
  ids(toks) { return toks.map((t) => this.stoi.get(t) ?? 1); }
  hidden(ctxIds) {
    const x = new Float32Array(this.E * this.C); ctxIds.forEach((id, j) => x.set(this.emb[id], j * this.E));
    const h = new Float32Array(this.Hd);
    for (let j = 0; j < this.Hd; j++) { let s = this.b1.w[j]; const o = j * x.length; for (let i = 0; i < x.length; i++) s += this.W1.w[o + i] * x[i]; h[j] = Math.tanh(s); }
    return { x, h };
  }
  logits(h) { return this.out.map((o, i) => this.ob[i] + dot(o, h)); }
  ctxAt(seq, i) { const c = []; for (let j = i - this.C; j < i; j++) c.push(j < 0 ? 0 : seq[j]); return c; }
  nll(seq) { let s = 0, n = 0; for (let i = 1; i < seq.length; i++) { const p = softmax(this.logits(this.hidden(this.ctxAt(seq, i)).h)); s -= Math.log(Math.max(p[seq[i]], 1e-9)); n++; } return n ? s / n : 0; }
  train(seq, lr = 0.08) {
    for (let i = 1; i < seq.length; i++) {
      const ctx = this.ctxAt(seq, i), { x, h } = this.hidden(ctx), p = softmax(this.logits(h)); p[seq[i]] -= 1;
      const dh = new Float32Array(this.Hd);
      p.forEach((g, k) => { if (Math.abs(g) < 1e-5) return; const o = this.out[k]; for (let j = 0; j < this.Hd; j++) { dh[j] += g * o[j]; o[j] -= lr * g * h[j]; } this.ob[k] -= lr * g; });
      const dx = new Float32Array(x.length);
      for (let j = 0; j < this.Hd; j++) {
        const dz = dh[j] * (1 - h[j] * h[j]); this.b1.w[j] -= lr * dz; const o = j * x.length;
        for (let k = 0; k < x.length; k++) { dx[k] += dz * this.W1.w[o + k]; this.W1.w[o + k] -= lr * dz * x[k]; }
      }
      ctx.forEach((id, j) => { if (id < 3) return; const e = this.emb[id]; for (let k = 0; k < this.E; k++) e[k] -= lr * dx[j * this.E + k]; });
    }
  }
  observe(text) {
    const toks = tokens(text); if (!toks.length) return { ppl: null, newWords: [] };
    const fresh = this.grow(toks), seq = [0, ...this.ids(toks), 2];
    const ppl = this.itos.length > 8 ? Math.exp(this.nll(seq)) : null;
    if (ppl) { this.ppl.push(Math.round(ppl * 100) / 100); if (this.ppl.length > 1000) this.ppl.shift(); }
    for (let k = 0; k < 2; k++) this.train(seq);
    for (const old of this.recent.slice(-3)) this.train([0, ...this.ids(old), 2], 0.04);
    this.recent.push(toks); if (this.recent.length > 30) this.recent.shift();
    this.newWords = fresh;
    return { ppl, newWords: fresh };
  }
  complete(prefix, maxWords = 4) {
    if (this.vocab < 15) return "";
    const toks = tokens(prefix); if (!toks.length || /\s$/.test(prefix) === false && !this.stoi.has(toks[toks.length - 1])) return "";
    const seq = [0, ...this.ids(toks)], out = [];
    for (let n = 0; n < maxWords; n++) {
      const lg = this.logits(this.hidden(this.ctxAt(seq, seq.length)).h); lg[0] = lg[1] = -Infinity;
      for (const id of seq.slice(-4)) lg[id] -= 2;
      const id = argmax(lg), p = softmax(lg)[id];
      if (id === 2 || p < 0.08) break;
      const w = this.itos[id]; out.push(w); seq.push(id);
      if (/[.!?]/.test(w)) break;
    }
    return out.map((w, i) => (/^[^a-z0-9]/.test(w) ? w : (i === 0 && /\s$/.test(prefix) ? "" : " ") + w)).join("");
  }
  fingerprint() {
    const top = [...this.counts].filter(([w]) => /^[a-z]/.test(w) && this.enc.rank(w) > 150).sort((a, b) => b[1] - a[1]).slice(0, 8).map(([w]) => w);
    const all = [...this.counts].reduce((s, [, c]) => s + c, 0) || 1, slang = [...this.counts].filter(([w]) => SLANG.has(w)).reduce((s, [, c]) => s + c, 0);
    return { vocab: this.vocab, signature: top, slang: Math.round(slang / all * 1000) / 10 };
  }
  toJSON() {
    return { itos: this.itos, counts: [...this.counts].filter(([, c]) => c > 1 || this.counts.size < 3000), emb: pack16(this.emb.flatMap((e) => Array.from(e))), W1: pack16(this.W1.w), b1: pack16(this.b1.w),
      out: pack16(this.out.flatMap((o) => Array.from(o))), ob: pack16(this.ob), recent: this.recent.slice(-10), ppl: this.ppl.slice(-300) };
  }
  load(o) {
    this.itos = o.itos; this.stoi = new Map(this.itos.map((w, i) => [w, i])); this.counts = new Map(o.counts);
    const E = unpack16(o.emb), O = unpack16(o.out), n = this.itos.length;
    this.emb = Array.from({ length: n }, (_, i) => E.slice(i * this.E, (i + 1) * this.E));
    this.out = Array.from({ length: n }, (_, i) => O.slice(i * this.Hd, (i + 1) * this.Hd)); this.ob = Array.from(unpack16(o.ob));
    this.W1 = P.of(unpack16(o.W1)); this.b1 = P.of(unpack16(o.b1)); this.recent = o.recent; this.ppl = o.ppl;
  }
}

const GENERIC = new Set("really today again pretty little things thing going stuff week time good much love like lol haha also still feel feeling".split(" "));
export class Topics { // online DP-means clustering with common-component removal
  constructor(enc) { this.enc = enc; this.mu = new Float32Array(enc.dim); this.n = 0; this.cents = []; this.counts = []; this.words = []; this.byHour = []; this.alias = {}; }
  resolve(t) { while (t in this.alias) t = this.alias[t]; return t; }
  center(e) { const c = this.n > 5 ? Float32Array.from(e, (v, k) => v - this.mu[k]) : Float32Array.from(e); return unit(c); }
  assign(e, text, learn = true) {
    if (learn) { this.n++; for (let k = 0; k < e.length; k++) this.mu[k] += (e[k] - this.mu[k]) / this.n; }
    const c = this.center(e); let best = -1, sim = -1;
    this.cents.forEach((m, i) => { if (i in this.alias) return; const s = cos(c, m); if (s > sim) { sim = s; best = i; } });
    let born = false;
    if (best < 0 || (sim < 0.35 && this.cents.length < 64)) { this.cents.push(Float32Array.from(c)); this.counts.push(0); this.words.push({}); this.byHour.push(new Array(8).fill(0)); best = this.cents.length - 1; born = true; }
    if (learn) {
      this.counts[best]++; const lr = Math.max(1 / this.counts[best], 0.05), m = this.cents[best];
      for (let k = 0; k < m.length; k++) m[k] = (1 - lr) * m[k] + lr * c[k];
      for (const w of words(text)) if (this.enc.rank(w) > 250 && w.length > 2 && !SLANG.has(w) && !GENERIC.has(w) && !w.includes("'")) this.words[best][w] = (this.words[best][w] || 0) + 1;
    }
    return { topic: best, born };
  }
  noteTime(t, ts) { this.byHour[this.resolve(t)][Math.floor(timeParts(ts).hour / 3)]++; }
  label(t) { t = this.resolve(t); const w = this.words[t]; if (!w) return "?"; const top = Object.entries(w).sort((a, b) => b[1] - a[1]).slice(0, 3).map((x) => x[0]); return top.join(" / ") || `topic ${t}`; }
  centroid(t) { if (t < 0) return new Float32Array(this.enc.dim); t = this.resolve(t); return t < this.cents.length ? unit(this.cents[t]) : new Float32Array(this.enc.dim); }
  live() { return this.cents.map((_, i) => i).filter((i) => !(i in this.alias)); }
  forecast(ts, k = 3) {
    const b = Math.floor(timeParts(ts).hour / 3), sc = this.live().map((i) => [i, this.byHour[i][b] + 0.1 * this.counts[i] / 8]);
    const tot = sc.reduce((s, x) => s + x[1], 0) || 1;
    return sc.sort((a, b2) => b2[1] - a[1]).slice(0, k).map(([i, s]) => ({ topic: i, label: this.label(i), p: s / tot }));
  }
  merge() {
    let n = 0; const live = this.live();
    for (const a of live) for (const b of live) {
      if (a >= b || a in this.alias || b in this.alias) continue;
      if (cos(this.cents[a], this.cents[b]) > 0.8) {
        const na = this.counts[a], nb = this.counts[b];
        this.cents[a] = Float32Array.from(this.cents[a], (v, k) => (na * v + nb * this.cents[b][k]) / Math.max(na + nb, 1));
        this.counts[a] += nb; for (const [w, c] of Object.entries(this.words[b])) this.words[a][w] = (this.words[a][w] || 0) + c;
        this.byHour[a] = this.byHour[a].map((v, i) => v + this.byHour[b][i]); this.alias[b] = a; n++;
      }
    }
    return n;
  }
  toJSON() { return { mu: pack16(this.mu), n: this.n, cents: this.cents.map(pack16), counts: this.counts, words: this.words.map((w) => Object.entries(w).sort((a, b) => b[1] - a[1]).slice(0, 25)), byHour: this.byHour, alias: this.alias }; }
  load(o) { this.mu = unpack16(o.mu); this.n = o.n; this.cents = o.cents.map(unpack16); this.counts = o.counts; this.words = o.words.map((w) => Object.fromEntries(w)); this.byHour = o.byHour; this.alias = o.alias; }
}

// ---------------------------------------------------------------- memory: episodes, beliefs, learned recall
const POLAR = { like: 1, hobby: 1, dislike: -1, pain: -1 };
const TASTE = new Set(["like", "hobby", "dislike"]);
const QSTART = new Set("what what's whats who who's where where's which whose".split(" "));
export const isQuestion = (t) => t.includes("?") || QSTART.has(words(t)[0]);
const UPDATABLE = new Set("lives in|works as|works at|is a|birthday|dog|cat|boss|partner|wife|husband|girlfriend|boyfriend|manager".split("|"));

export class Memory {
  // Everything it is told, as records: episodes (messages), beliefs (with history). Recall stays fast as memory grows:
  // a contiguous embedding matrix for vector search and an inverted word index for keyword search, both updated
  // per message, so a lookup never rereads the whole store.
  constructor(enc, mark = () => {}) {
    this.enc = enc; this.mark = mark; this.eps = []; this.beliefs = []; this.nextId = 1; this.df = new Map(); this.post = new Map();
    this.E = new Float32Array(256 * enc.dim);
    this.ranker = { w: [3, 2, 0.6, 0.8, 0.2, 0.5, 0.4], b: -2.5, updates: 0, learn: true };
  }
  index(ep) {
    const d = this.enc.dim;
    if ((ep.row + 1) * d > this.E.length) { const E = new Float32Array(this.E.length * 2); E.set(this.E); this.E = E; }
    this.E.set(ep.emb, ep.row * d);
    for (const w of ep.toks) { this.df.set(w, (this.df.get(w) || 0) + 1); let p = this.post.get(w); if (!p) this.post.set(w, (p = [])); p.push(ep.row); }
  }
  reindex() { this.df = new Map(); this.post = new Map(); for (const e of this.eps) { if (e.gone) { e.emb = new Float32Array(this.enc.dim); e.toks = new Set(); } this.index(e); } }
  addEpisode(text, emb, ts, topic, imp, source = "chat") {
    const ep = { id: this.nextId++, row: this.eps.length, ts, text, emb, topic, imp, acc: 0, isq: isQuestion(text), toks: new Set(words(text)), fact: false, gone: false, game: source === "game", source };
    this.eps.push(ep); this.index(ep); this.mark("episodes", ep.id); return ep;
  }
  byId(id) { return this.eps.find((e) => e.id === id); }
  features(ep, qEmb, qToks, now, topic) {
    const n = this.eps.length + 1; let num = 0, den = 0;
    for (const w of qToks) { const idf = Math.log(n / (1 + (this.df.get(w) || 0))) + 0.1; den += idf; if (ep.toks.has(w)) num += idf; }
    return [dot(ep.emb, qEmb), den ? num / den : 0, Math.exp(-(now - ep.ts) / 86400 / 30), ep.imp, Math.log1p(ep.acc) / 3, ep.fact ? 1 : 0, topic >= 0 && ep.topic === topic ? 1 : 0];
  }
  rscore(f) { return sigmoid(dot(f, this.ranker.w) + this.ranker.b); }
  rupdate(F, label) {
    if (!this.ranker.learn || !F.length) return;
    const gw = new Array(7).fill(0); let gb = 0;
    for (const f of F) { const g = this.rscore(f) - label; f.forEach((v, i) => (gw[i] += g * v / F.length)); gb += g / F.length; }
    this.ranker.w = this.ranker.w.map((w, i) => w - 0.15 * gw[i]); this.ranker.b -= 0.15 * gb; this.ranker.updates++; this.mark("meta", "bot");
  }
  retrieve(qEmb, qText, now, { k = 5, topic = -1, exclude = 1, mode = "learned" } = {}) {
    const n = Math.max(0, this.eps.length - exclude), d = this.enc.dim, top = [];
    if (!n) return [];
    for (let r = 0; r < n; r++) { // vector search over the contiguous matrix, keeping the best 40
      let s = 0; const o = r * d; for (let k2 = 0; k2 < d; k2++) s += this.E[o + k2] * qEmb[k2];
      if (top.length < 40) { top.push([s, r]); if (top.length === 40) top.sort((a, b) => a[0] - b[0]); }
      else if (s > top[0][0]) { top[0] = [s, r]; top.sort((a, b) => a[0] - b[0]); }
    }
    const qToks = new Set(words(qText)), rows = new Set(top.map((t) => t[1]));
    for (const w of qToks) { const p = this.post.get(w); if (p && p.length < n / 2) for (const r of p.slice(-60)) if (r < n) rows.add(r); }
    for (let r = Math.max(0, n - 5); r < n; r++) rows.add(r);
    const scored = [];
    for (const r of rows) {
      const e = this.eps[r]; if (e.gone || e.isq) continue;
      const f = this.features(e, qEmb, qToks, now, topic);
      scored.push({ ep: e, f, score: mode === "cosine" ? f[0] : mode === "keywords" ? f[1] + 1e-3 * f[0] : mode === "recency" ? f[2] : this.rscore(f) });
    }
    return scored.sort((a, b) => b.score - a.score).slice(0, k);
  }
  learnRanking(qEmb, qText, now, topic, posId, negIds) {
    const pos = this.byId(posId); if (!pos) return false;
    const q = new Set(words(qText));
    this.rupdate([this.features(pos, qEmb, q, now, topic)], 1);
    this.rupdate(negIds.filter((i) => i !== posId).map((i) => this.byId(i)).filter(Boolean).map((e) => this.features(e, qEmb, q, now, topic)), 0);
    return true;
  }
  active(kinds = null) { return this.beliefs.filter((b) => (b.status === "active" || b.status === "contested") && (!kinds || kinds.includes(b.kind))); }
  setStatus(b, status, ts, why) { b.status = status; b.history.push({ ts, status, why }); this.mark("beliefs", b.id); }
  insert(kind, obj, norm, detail, valence, conf, ts, ep, status = "active", source = "chat") {
    const b = { id: this.nextId++, kind, obj, norm, detail, valence, conf: Math.round(conf * 1000) / 1000, status, first: ts, last: ts, mentions: 1, ep, source, history: [{ ts, status, why: source === "chat" ? "learned" : `learned from ${source.replace(/^import:/, "")}` }] };
    this.beliefs.push(b); const e = this.byId(ep); if (e && !e.fact) { e.fact = true; this.mark("episodes", e.id); }
    this.mark("beliefs", b.id); return b;
  }
  revise(kind, obj, valence, conf, ts, ep, detail = "", change = false, source = "chat") { // port of Memory.revise in memory.py
    const norm = normPhrase(obj); if (!norm) return { action: "skip" };
    const polarRows = () => this.beliefs.filter((b) => b.norm === norm && (b.status === "active" || b.status === "contested") && b.kind in POLAR);
    if (kind === "retract") { const rows = polarRows(); rows.forEach((b) => this.setStatus(b, "retracted", ts, "you said this was never true")); return { action: "retract", obj: norm, n: rows.length, ids: rows.map((b) => b.id) }; }
    if (kind in POLAR) {
      const rows = polarRows(), same = rows.filter((b) => Math.sign(b.valence) === Math.sign(valence)), opp = rows.filter((b) => Math.sign(b.valence) === -Math.sign(valence));
      if (opp.length) {
        if (change || conf > Math.max(...opp.map((b) => b.conf)) + 0.25) {
          opp.forEach((b) => this.setStatus(b, "superseded", ts, `replaced by '${kind}' (${change ? "you said it changed" : "stronger evidence"})`));
          const b = this.insert(kind, obj, norm, detail, valence, conf, ts, ep, "active", source);
          return { action: "supersede", obj: norm, kind, old: opp.map((o) => ({ id: o.id, kind: o.kind })), id: b.id };
        }
        opp.forEach((b) => this.setStatus(b, "contested", ts, `contradicted by a '${kind}' statement`));
        const b = this.insert(kind, obj, norm, detail, valence, conf * 0.6, ts, ep, "contested", source);
        return { action: "contest", obj: norm, kind, id: b.id };
      }
      if (same.length) return this.reinforce(same[0], conf, ts, kind);
      return { action: "new", obj: norm, kind, id: this.insert(kind, obj, norm, detail, valence, conf, ts, ep, "active", source).id };
    }
    const rows = this.beliefs.filter((b) => b.kind === kind && b.status === "active" && (detail ? b.detail === detail : b.norm === norm));
    const same = rows.find((b) => b.norm === norm); if (same) return this.reinforce(same, conf, ts, kind);
    if (rows.length && (kind === "attribute" || kind === "person") && UPDATABLE.has(detail)) {
      rows.forEach((b) => this.setStatus(b, "superseded", ts, `updated to '${obj}'`));
      return { action: "update", obj: norm, kind, detail, id: this.insert(kind, obj, norm, detail, valence, conf, ts, ep, "active", source).id };
    }
    return { action: "new", obj: norm, kind, detail, id: this.insert(kind, obj, norm, detail, valence, conf, ts, ep, "active", source).id };
  }
  reinforce(b, conf, ts, kind) {
    b.conf = Math.round(Math.min(0.99, b.conf + (1 - b.conf) * 0.35 * conf) * 1000) / 1000; b.mentions++; b.last = ts;
    if (b.status === "contested" && b.conf > 0.6) this.setStatus(b, "active", ts, "confirmed again");
    this.mark("beliefs", b.id); return { action: "reinforce", obj: b.norm, kind, id: b.id };
  }
  penalize(ids, ts, why) { for (const b of this.beliefs) if (ids.includes(b.id)) { b.conf = Math.round(b.conf * 0.7 * 1000) / 1000; b.history.push({ ts, status: b.status, why }); this.mark("beliefs", b.id); if (b.conf < 0.3 && b.status === "active") this.setStatus(b, "contested", ts, "confidence fell after corrections"); } }
  decay(now) { let n = 0; for (const b of this.active()) { const days = (now - b.last) / 86400; if (days > 30 && b.mentions < 2) { b.conf = Math.round(b.conf * 0.97 * 1000) / 1000; this.mark("beliefs", b.id); n++; } } return n; }
  forget(phrase) {
    const norm = normPhrase(phrase), q = new Set(norm.split(" ").filter(Boolean)), facts = [], eps = [];
    for (const b of this.beliefs) if (b.status !== "erased" && b.norm && (norm.includes(b.norm) || (q.size && b.norm.split(" ").every((w) => q.has(w))))) {
      b.status = "erased"; b.obj = "[forgotten]"; b.history = []; facts.push(b.norm); b.norm = ""; this.mark("beliefs", b.id);
    }
    const key = [...q].filter((w) => w.length > 2);
    for (const e of this.eps) if (!e.gone && key.length && key.every((w) => e.toks.has(w))) { e.gone = true; e.text = "[forgotten]"; eps.push(e.id); this.mark("episodes", e.id); }
    if (eps.length) this.reindex();
    return { facts, episodes: eps };
  }
  epRecord(e) { return { id: e.id, ts: e.ts, text: e.gone ? "[forgotten]" : e.text, topic: e.topic, imp: e.imp, acc: e.acc, fact: e.fact, gone: e.gone, source: e.source }; }
  loadRecords(eps, beliefs) {
    this.eps = eps.sort((a, b) => a.id - b.id).map((r, row) => ({ ...r, row, game: r.source === "game", emb: r.gone ? new Float32Array(this.enc.dim) : this.enc.encode(r.text), isq: isQuestion(r.text), toks: new Set(r.gone ? [] : words(r.text)) }));
    this.beliefs = beliefs.sort((a, b) => a.id - b.id);
    this.nextId = Math.max(0, ...this.eps.map((e) => e.id), ...this.beliefs.map((b) => b.id)) + 1;
    this.E = new Float32Array(Math.max(256, this.eps.length * 2) * this.enc.dim); this.reindex();
  }
}

// ---------------------------------------------------------------- the knowledge graph it builds about you
const PETS = new Set(["dog", "cat", "puppy", "kitten", "bird", "horse"]);
const REL_OF = { like: "likes", hobby: "does", dislike: "dislikes", pain: "stressed by", goal: "wants to" };
export function nodeOf(b) {
  if (b.kind === "person") return { type: PETS.has(b.detail) ? "pet" : "person", rel: b.detail };
  if (b.kind === "attribute") return { type: b.detail === "lives in" || b.detail === "from" ? "place" : b.detail === "works" || b.detail === "is a" ? "work" : "detail", rel: b.detail };
  return { type: b.kind === "pain" ? "stressor" : b.kind === "goal" ? "goal" : "thing", rel: REL_OF[b.kind] || b.kind };
}
export class Graph {
  // Nodes (you, things, people, pets, places, work, stressors, goals, categories) and links between them. Built from
  // beliefs as they change, from things mentioned together, and from what kind of thing each one is.
  constructor(mark = () => {}) { this.nodes = new Map(); this.edges = new Map(); this.mark = mark; this.node("you", "self", "you", 0); }
  node(id, type, label, ts, bump = true) {
    let n = this.nodes.get(id);
    if (!n) { n = { id, type, label, weight: 0, first: ts, last: ts }; this.nodes.set(id, n); }
    if (bump) { n.weight++; n.last = ts; }
    this.mark("nodes", id); return n;
  }
  link(a, rel, b, ts, w = 1) {
    const id = `${a}|${rel}|${b}`; let e = this.edges.get(id);
    if (!e) { e = { id, a, b, rel, weight: 0, first: ts, last: ts, live: true }; this.edges.set(id, e); }
    e.weight += w; e.last = ts; e.live = true; this.mark("edges", id); return e;
  }
  cut(id) { const e = this.edges.get(id); if (e && e.live) { e.live = false; this.mark("edges", id); } }
  drop(nodeId) {
    for (const [id, e] of this.edges) if (e.a === nodeId || e.b === nodeId) { this.edges.delete(id); this.mark("edges", id, true); }
    this.nodes.delete(nodeId); this.mark("nodes", nodeId, true);
  }
  degree(id) { let n = 0; for (const e of this.edges.values()) if (e.live && (e.a === id || e.b === id)) n++; return n; }
  load(nodes, edges) { this.nodes = new Map(nodes.map((n) => [n.id, n])); this.edges = new Map(edges.map((e) => [e.id, e])); if (!this.nodes.has("you")) this.node("you", "self", "you", 0); }
}

// ---------------------------------------------------------------- replies
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const pick = (r, a) => a[Math.floor(r() * a.length)];
export function ago(ts, now) {
  const d = (now - ts) / 86400;
  if (d < 1 / 24) return "just now"; if (d < 1) return `${Math.max(1, Math.floor(d * 24))} hours ago`; if (d < 2) return "yesterday"; if (d < 14) return `${Math.floor(d)} days ago`;
  return new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
const art = (o) => (/^(?:a|an|the)\s/.test(o) ? o : (/^[aeiou]/.test(o) ? "an " : "a ") + o);
const ATTR_PHRASE = { "lives in": (o) => `you live in ${titleCase(o)}`, from: (o) => `you're from ${titleCase(o)}`, "works as": (o) => `you work as ${art(o)}`, works: (o) => `you work as ${art(o)}`,
  "works at": (o) => `you work at ${titleCase(o)}`, "is a": (o) => `you're ${art(o)}`, birthday: (o) => `your birthday is ${o}` };
const titleCase = (s) => s.replace(/\b[a-z]/g, (c) => c.toUpperCase());
const attrPhrase = (d, o) => (ATTR_PHRASE[d] ? ATTR_PHRASE[d](o) : `your ${d} is ${o}`);
const CLAIM = /\byou(?:'re| are)? (?<verb>love|like|enjoy|adore|really like|are into|'re into|hate|dislike|can't stand|don't like)\s+(?<obj>[a-z][a-z \-]{1,40}?)(?=[.,!?]|\s+(?:and|but|so)\b|$)/gi;
export function selfCheck(text, beliefs) {
  const bel = new Map(); for (const b of beliefs) if (b.kind in POLAR && b.status === "active") bel.set(b.norm, b.kind === "like" || b.kind === "hobby" ? 1 : -1);
  for (const m of text.toLowerCase().matchAll(CLAIM)) {
    const pos = ["love", "like", "enjoy", "adore", "really like", "are into", "'re into"].includes(m.groups.verb), o = normPhrase(m.groups.obj), b = bel.get(o);
    if (b !== undefined && (b > 0) !== pos) return `says you ${pos ? "like" : "dislike"} ${o}, but I believe the opposite`;
  }
  return null;
}
const GAPS = [ // what a young bot asks about, in order, until it knows enough
  ["like", 2, ["What's something you love?", "What's your favorite thing to do on a day off?", "Tell me one more thing you're into?"]],
  ["dislike", 1, ["What's something you can't stand?", "Anything you really dislike?"]],
  ["pain", 1, ["What's been stressing you out lately?", "What wears on you most days?"]],
  ["person", 1, ["Who's someone important to you?", "Do you have a pet? What's their name?"]],
  ["lives in", 1, ["Where do you live?"]], ["works as", 1, ["What do you do for work?"]], ["hobby", 1, ["What do you do for fun?"]]];

// ---------------------------------------------------------------- stages
export function stageInfo(stages, m, reached = 0) {
  const S = stages.stages;
  const ok = (need) => Object.entries(need).every(([k, v]) => (m[k] ?? 0) >= v);
  let now = 0; S.forEach((s, i) => { if (ok(s.needs)) now = i; });
  now = Math.max(now, reached);
  const next = S[now + 1] || null;
  const needs = next ? Object.entries(next.needs).map(([k, v]) => ({ key: k, label: stages.metrics[k], have: m[k] ?? 0, need: v, done: (m[k] ?? 0) >= v })) : [];
  const progress = next ? mean(needs.map((n) => Math.min(1, n.have / n.need))) : 1;
  const unlocked = new Set(S.slice(0, now + 1).map((s) => s.id));
  return { index: now, stage: S[now], next, needs, progress, skills: stages.skills.map((s) => ({ ...s, unlocked: unlocked.has(s.stage) })) };
}

// ---------------------------------------------------------------- teaching it from other chatbots
export const IMPORT_PROMPT = "List everything you know or remember about me as short bullet points, one fact per line, written about me in the third person, " +
  "for example: Likes hiking / Can't stand traffic / Works as a nurse / Lives in Denver / Has a dog named Max / Sister is named Ava / Stressed about deadlines / " +
  "Wants to run a marathon. Include likes, dislikes, hobbies, work, where I live, the people and pets in my life, goals and what stresses me out. No commentary.";
const VERB3 = [["is into", "am into"], ["is a fan of", "am a fan of"], ["is interested in", "am into"], ["is learning", "am learning"], ["is training for", "am training for"],
  ["is trying to", "am trying to"], ["is planning to", "am planning to"], ["is stressed about", "am stressed about"], ["is worried about", "am worried about"],
  ["is frustrated with", "am frustrated with"], ["is tired of", "am tired of"], ["is sick of", "am sick of"], ["is not a fan of", "am not a fan of"], ["is from", "am from"],
  ["is a", "am a"], ["is an", "am an"], ["doesn't like", "don't like"], ["does not like", "do not like"], ["doesn't enjoy", "don't enjoy"], ["can't stand", "can't stand"],
  ["cannot stand", "cannot stand"], ["struggles with", "am struggling with"], ["likes", "like"], ["loves", "love"], ["enjoys", "enjoy"], ["adores", "adore"], ["prefers", "like"],
  ["dislikes", "dislike"], ["hates", "hate"], ["despises", "despise"], ["works", "work"], ["lives", "live"], ["wants to", "want to"], ["hopes to", "hope to"],
  ["plans to", "am planning to"], ["dreads", "am dreading"], ["has", "have"], ["is", "am"],
  ["stressed about", "am stressed about"], ["stressed by", "am stressed about"], ["worried about", "am worried about"], ["frustrated with", "am frustrated with"], ["tired of", "am tired of"],
  ["sick of", "am sick of"], ["interested in", "am into"], ["into", "am into"], ["a fan of", "am a fan of"], ["not a fan of", "am not a fan of"], ["learning", "am learning"],
  ["training for", "am training for"], ["trying to", "am trying to"], ["planning to", "am planning to"], ["struggling with", "am struggling with"], ["from", "am from"],
  ["can't stand", "can't stand"], ["loves", "love"], ["enjoys", "enjoy"], ["dislikes", "dislike"], ["hates", "hate"]];
const NOT_NAMES = new Set("here there this that it what everything nothing something some these those below above sure okay ok also overall life work music food".split(" "));
const SUBJECT = /^(?:the user|user|you|he|she|they|the person|this person)\b\s*/i;
const POSSESSIVE = /^(?:the user's|user's|your|his|her|their)\s+/i;
export function toFirstPerson(line, name = "") {
  let s = line.replace(/^\s*(?:[-*•·]|\d+[.)])\s*/, "").replace(/^["'“]|["'”]$/g, "").trim().replace(/\.$/, "");
  if (!s || s.length > 240 || /:$/.test(s)) return null;
  if (name) s = s.replace(new RegExp(`^${name.replace(/[^\w ]/g, "")}(?:'s)?\\b`, "i"), (m) => (m.endsWith("'s") ? "your" : "user"));
  const lead = (s.match(/^[A-Z][a-z]+/) || [""])[0];
  if (lead && !NOT_NAMES.has(lead.toLowerCase())) s = s.replace(/^[A-Z][a-z]+(?='s\s)'s\s+/, "your ").replace(/^[A-Z][a-z]+\s+(?=(?:is|has|likes|loves|enjoys|works|lives|hates|dislikes|prefers|wants|can't|doesn't|does)\b)/, "user ");
  if (POSSESSIVE.test(s)) s = s.replace(POSSESSIVE, "my ");
  else {
    s = s.replace(SUBJECT, "");
    const low = s.toLowerCase(); let done = false;
    for (const [a, b] of VERB3) if (low.startsWith(a + " ")) { s = "I " + b + s.slice(a.length); done = true; break; }
    if (!done && !/^(?:i|my|i'm)\b/i.test(s)) { // already a bare phrase: "favorite food is sushi", "hobbies include climbing"
      if (/^(?:favou?rite|hobby|hobbies|dog|cat|sister|brother|mom|dad|wife|husband|partner|boss|birthday)\b/i.test(s)) s = "my " + s;
      else return null;
    }
  }
  s = s.replace(/^my hobbies include\b/i, "my hobbies are").replace(/\bI have an? (sister|brother|dog|cat|puppy|kitten|wife|husband|partner|son|daughter|friend|boss)\s*(?:,|named|called)\s*([A-Z][a-z]+)/i, "my $1's name is $2");
  return s;
}
const IMPORT_ATTR = /^i am an? (?<obj>[a-z][a-z \-]{2,40})$/i;

export const STAGE_OF = { perceive: "remember", remember: "remember", revise: "remember", learn: "remember", recall: "recall", anticipate: "anticipate", verify: "selfcheck", choose: "taste" };
const TABLES = ["meta", "episodes", "beliefs", "nodes", "edges", "replies", "guesses", "events", "log", "learners"];

export class Brain {
  constructor(enc, data, { seed = 1, name = "", growth = true } = {}) {
    Object.assign(this, { enc, data, seed, name, growthOn: growth });
    this.items = data.items.items; this.cat = new Map(this.items.map((i) => [i.item, i.category]));
    this.itemVecs = this.items.map((i) => [i, enc.encode(i.item)]);
    this.r = rng(seed * 101 + 7);
    this.dirty = new Map(TABLES.map((t) => [t, new Map()]));
    const mark = (t, k, del = false) => this.dirty.get(t)?.set(k, del);
    this.mark = mark;
    this.memory = new Memory(enc, mark); this.graph = new Graph(mark);
    this.fresh();
    this.born = 0; this.nUser = 0; this.lastSleep = 0; this.reached = 0; this.seq = 1; this.imported = 0;
    this.replies = new Map(); this.log = []; this.events = []; this.guesses = []; this.pending = null;
  }
  fresh() {
    const d = this.enc.dim, s = this.seed, g = this.growthOn;
    this.prefs = new Prefs(d, s, g); this.habits = new Habits(d, s + 1, g); this.taste = new Taste(s + 2, g); this.voice = new Voice(this.enc, s); this.topics = new Topics(this.enc);
    this.prevTopic = -1; this.prevIntent = -1; this.recent = new Float32Array(d);
  }
  touch() { this.mark("meta", "bot"); this.mark("learners", "all"); }
  push(list, table, rec, keep) { rec.id = this.seq++; list.push(rec); if (list.length > keep) list.shift(); this.mark(table, rec.id); return rec; }
  metrics() {
    const g = this.guesses.slice(-30), rated = [...this.replies.values()].filter((r) => r.fb).length;
    return { messages: this.nUser, beliefs: this.memory.active().length, vocab: this.voice.vocab, ratings: rated, guess_acc: g.length >= 10 ? mean(g.map((x) => +x.correct)) : 0 };
  }
  stage() { return stageInfo(this.data.stages, this.metrics(), this.reached); }
  can(skill) { return this.stage().skills.find((s) => s.id === skill)?.unlocked ?? false; }
  nParams() { return this.prefs.nParams() + this.habits.nParams() + this.taste.nParams() + this.voice.nParams(); }
  event(ts, type, data = {}) { this.push(this.events, "events", { ts, type, ...data }, 300); }
  hatch(name, ts = Date.now() / 1000) { this.name = String(name).trim().slice(0, 24) || "Mnemo"; this.born = this.born || ts; this.event(ts, "hatch", { name: this.name }); this.touch(); }

  // ---- the graph follows the beliefs
  categoryOf(label, x) {
    if (this.cat.has(label)) return [this.cat.get(label), 1];
    let best = null, bs = 0; for (const [it, v] of this.itemVecs) { const s = dot(v, x); if (s > bs) { bs = s; best = it; } }
    return bs > 0.55 ? [best.category, bs] : [null, 0];
  }
  syncBelief(b, ts) {
    if (!b.norm && b.status !== "erased") return null;
    const { type, rel } = nodeOf(b), id = `${type}:${b.norm || b.obj}`;
    if (b.status === "erased") return null;
    const opposite = { likes: ["dislikes"], does: ["dislikes"], dislikes: ["likes", "does"] }[rel] || [];
    if (b.status === "active" || b.status === "contested") {
      this.graph.node(id, type, b.obj, ts);
      this.graph.link("you", rel, id, ts);
      for (const o of opposite) this.graph.cut(`you|${o}|${id}`);
      if (type === "thing") { const [c] = this.categoryOf(b.norm, this.enc.encode(b.obj)); if (c) { this.graph.node(`category:${c}`, "category", c, ts); this.graph.link(id, "is a kind of", `category:${c}`, ts, 0); } }
    } else this.graph.cut(`you|${rel}|${id}`);
    return id;
  }
  dropForgotten(norms) {
    for (const n of [...this.graph.nodes.values()]) if (n.id !== "you" && n.type !== "category" && norms.some((f) => normPhrase(n.label) === f || n.id.endsWith(":" + f))) this.graph.drop(n.id);
  }

  /** Predict, then learn. Used by chat (first mentions) and the guess game: every guess is scored, so "smarts" is measured, not claimed. */
  scoreGuess(item, liked, ts, source) {
    const p = this.prefs.score(this.enc.encode(item)), correct = (p > 0.5) === !!liked;
    this.push(this.guesses, "guesses", { ts, item, p: Math.round(p * 1000) / 1000, y: +liked, correct, source, stage: this.stage().index }, 600);
    return { p, correct };
  }
  guess(item) {
    const x = this.enc.encode(item), known = this.memory.beliefs.find((b) => b.norm === normPhrase(item) && (b.status === "active" || b.status === "contested") && b.kind in POLAR);
    const near = [...this.prefs.episodic].map(([k, v]) => [k, v.y, dot(v.x, x)]).sort((a, b) => b[2] - a[2]).slice(0, 3);
    return { item, p: this.prefs.score(x), known: known ? known.kind : null, canGuess: this.can("guess"), episodic: this.prefs.recall(x), neural: this.prefs.neural(x), trust: this.prefs.trust(),
      because: near.map(([k, y, s]) => ({ item: k, liked: !!y, sim: Math.round(s * 100) / 100 })) };
  }
  nextItem() { // the most useful thing to ask about: unknown items, mostly the ones it is least sure of
    const known = new Set(this.memory.beliefs.filter((b) => b.status !== "erased").map((b) => b.norm)), recent = new Set(this.guesses.slice(-25).map((g) => g.item));
    const pool = this.items.filter((i) => !known.has(normPhrase(i.item)) && !recent.has(i.item));
    if (!pool.length) return pick(this.r, this.items).item;
    if (this.r() < 0.35) return pick(this.r, pool).item;
    return pool.map((i) => [i.item, Math.abs(this.prefs.score(this.enc.encode(i.item)) - 0.5) + this.r() * 0.15]).sort((a, b) => a[1] - b[1])[0][0];
  }
  learnTaste(kind, obj, conf, ts, epId, change, source, events) { // shared by chat, the game and imports
    const key = normPhrase(obj), a = this.memory.revise(kind, obj, POLAR[kind], conf, ts, epId, "", change, source);
    if (a.action === "skip") return a;
    if (a.action === "supersede") this.prefs.relabel(key, POLAR[kind] > 0 ? 1 : 0);
    const r = this.prefs.learn(this.enc.encode(obj), POLAR[kind] > 0, key, conf + (change ? 1 : 0));
    events.push(...r.events); this.syncAction(a, ts);
    return a;
  }
  syncAction(a, ts) {
    for (const id of [a.id, ...(a.old || []).map((o) => o.id), ...(a.ids || [])]) { const b = this.memory.beliefs.find((x) => x.id === id); if (b) this.syncBelief(b, ts); }
  }
  teach(item, verdict, ts = Date.now() / 1000) { // the guess game: love / meh / hate
    const before = this.guess(item), events = [];
    let result = { item, verdict, p: before.p, correct: null };
    if (verdict !== "meh") {
      const liked = verdict === "love", g = this.scoreGuess(item, liked, ts, "game");
      const ep = this.memory.addEpisode(`${liked ? "i love" : "i can't stand"} ${item}`, this.enc.encode(item), ts, -1, 0.5, "game");
      const a = this.learnTaste(liked ? "like" : "dislike", item, 0.7, ts, ep.id, true, "game", events);
      for (const e of events) this.event(ts, e.event, e);
      result = { ...result, correct: g.correct, action: a.action };
    }
    this.touch();
    const up = this.checkStage(ts); if (up) events.push(up);
    return { ...result, events, after: this.prefs.score(this.enc.encode(item)) };
  }
  checkStage(ts) {
    const s = this.stage();
    if (s.index > this.reached) {
      this.reached = s.index; this.touch();
      const e = { event: "stage", stage: s.stage.id, name: s.stage.name, skills: s.skills.filter((k) => k.stage === s.stage.id).map((k) => k.name) };
      this.event(ts, "stage", e); return e;
    }
    return null;
  }

  // ---- importing what other bots know about you
  previewImport(text, name = "") {
    const out = [];
    for (const raw of text.split(/\n|(?<=[.;])\s+/)) {
      const line = raw.trim(); if (line.length < 3) continue;
      const fp = toFirstPerson(line, name); if (!fp) { out.push({ line, sentence: null, facts: [] }); continue; }
      const obs = perceive(fp), facts = obs.facts.filter((f) => f.kind !== "retract");
      const m = !facts.length && fp.match(IMPORT_ATTR);
      if (m) facts.push({ kind: "attribute", obj: m.groups.obj.toLowerCase(), valence: 0, conf: 0.8, detail: "is a", change: false });
      out.push({ line, sentence: fp, facts: facts.map((f) => ({ kind: f.kind, obj: f.obj, detail: f.detail })) });
    }
    return out;
  }
  commitImport(facts, source = "another bot", ts = Date.now() / 1000) {
    const src = "import:" + String(source).slice(0, 40), events = [], actions = [];
    for (const f of facts) {
      const sentence = f.sentence || `${f.kind} ${f.obj}`, ep = this.memory.addEpisode(sentence, this.enc.encode(sentence), ts, -1, 0.4, src);
      const a = TASTE.has(f.kind) ? this.learnTaste(f.kind, f.obj, 0.6, ts, ep.id, false, src, events)
        : this.memory.revise(f.kind, f.obj, POLAR[f.kind] ?? (f.kind === "goal" ? 0.5 : 0), 0.6, ts, ep.id, f.detail || "", false, src);
      if (!TASTE.has(f.kind)) this.syncAction(a, ts);
      actions.push(a);
    }
    this.imported += facts.length; this.event(ts, "import", { source, facts: facts.length });
    this.touch();
    return { actions, stageUp: this.checkStage(ts) };
  }

  async chat(text, { ts = Date.now() / 1000, respond = true, phrase = null } = {}) {
    const tr = [], add = (stage, summary, data = {}) => tr.push({ stage, summary, active: STAGE_OF[stage] === "remember" || this.can(STAGE_OF[stage]), ...data });
    const emb = this.enc.encode(text), obs = perceive(text), st0 = this.stage();
    if (this.pending && obs.answer && !obs.facts.length) { // a yes or no right after a guess answers that guess
      obs.facts.push({ kind: obs.answer === "yes" ? "like" : "dislike", obj: this.pending.item, valence: obs.answer === "yes" ? 1 : -1, conf: 0.7, detail: "", change: false });
      obs.correction = false; obs.answered = this.pending;
    }
    this.pending = null;
    add("perceive", `${obs.facts.length} observation(s), mood ${obs.sentiment >= 0 ? "+" : ""}${obs.sentiment.toFixed(2)}`, { facts: obs.facts.map((f) => ({ kind: f.kind, obj: f.obj, detail: f.detail })) });
    let { topic, born } = this.topics.assign(emb, text); this.topics.noteTime(topic, ts);
    const intent = intentOf(obs), imp = Math.min(1, 0.3 + 0.4 * (obs.facts.length > 0) + 0.3 * Math.abs(obs.sentiment) + 0.2 * obs.frustration);
    const ep = this.memory.addEpisode(text, emb, ts, topic, imp);
    this.push(this.log, "log", { role: "you", text, ts }, 300);
    add("remember", `stored message #${ep.id} under topic "${this.topics.label(topic)}"${born ? " (new topic)" : ""}`, { topic: this.topics.label(topic) });
    const actions = [], surprises = [], learnEvents = [];
    if (obs.forget) { actions.push(this.forget(obs.forget, ts)); topic = this.prevTopic; }
    for (const f of obs.facts) {
      const key = normPhrase(f.obj);
      if (TASTE.has(f.kind) && !this.prefs.episodic.has(key)) { const g = this.scoreGuess(f.obj, POLAR[f.kind] > 0, ts, obs.answered ? "asked" : "chat"); if (!g.correct && this.prefs.steps > 8) surprises.push({ obj: f.obj, p: g.p, kind: f.kind }); }
      let a;
      if (TASTE.has(f.kind)) a = this.learnTaste(f.kind, f.obj, f.conf, ts, ep.id, f.change, "chat", learnEvents);
      else { a = this.memory.revise(f.kind, f.obj, f.valence, f.conf, ts, ep.id, f.detail, f.change); if (a.action === "retract") this.prefs.forget(a.obj); this.syncAction(a, ts); }
      if (a.action !== "skip") actions.push(a);
    }
    const ids = actions.map((a) => a.id && this.memory.beliefs.find((b) => b.id === a.id)).filter((b) => b && b.status === "active").map((b) => `${nodeOf(b).type}:${b.norm}`);
    for (let i = 0; i < ids.length; i++) for (let j = i + 1; j < ids.length; j++) if (this.graph.nodes.has(ids[i]) && this.graph.nodes.has(ids[j])) this.graph.link(ids[i], "mentioned with", ids[j], ts);
    if (obs.correction && !actions.some((a) => a.action === "supersede" || a.action === "retract")) {
      const last = [...this.replies.values()].pop();
      if (last && !last.fb) { this.feedback(last.id, -1, ts, "you said the reply was wrong"); actions.push({ action: "corrected" }); }
    }
    add("revise", actions.length ? actions.map((a) => `${a.action} ${a.obj || ""}`.trim()).join(", ") : "no beliefs changed", { actions });
    const ctx = this.habits.context(ts, this.prevIntent, this.topics.centroid(this.prevTopic), this.recent), hr = this.habits.learn(ctx, intent);
    learnEvents.push(...hr.events);
    const vr = this.voice.observe(text);
    for (let k = 0; k < this.recent.length; k++) this.recent[k] = 0.7 * this.recent[k] + 0.3 * emb[k];
    this.prevTopic = topic; this.prevIntent = intent; this.nUser++; this.touch();
    for (const e of learnEvents) this.event(ts, e.event, e);
    add("learn", `trained 4 networks; rhythm guess ${hr.hit ? "right" : "wrong"}${vr.ppl ? `; surprise at your wording ${vr.ppl.toFixed(1)}` : ""}${vr.newWords.length ? `; new words: ${vr.newWords.slice(0, 4).join(", ")}` : ""}`,
      { growth: learnEvents.filter((e) => ["spawn", "widen", "drift"].includes(e.event)), intent: INTENTS[intent], newWords: vr.newWords, params: this.nParams() });
    const up = this.checkStage(ts);
    if (!respond) { this.maybeSleep(ts); return { trace: tr }; }
    const mems = this.can("recall") || obs.memoryQuery ? this.memory.retrieve(emb, text, ts, { k: 5, topic }) : [];
    add("recall", this.can("recall") ? `${mems.length} memories recalled` : "not grown yet: unlocks at Teen", { memories: mems.map((m) => ({ id: m.ep.id, text: m.ep.text, ts: m.ep.ts, score: Math.round(m.score * 1000) / 1000 })) });
    const fc = this.topics.forecast(ts), mood = this.habits.forecast(this.habits.context(ts, intent, this.topics.centroid(topic), this.recent)), next = INTENTS[argmax(mood)];
    add("anticipate", this.can("anticipate") ? `likely next: ${next} (${Math.round(Math.max(...mood) * 100)}%)` : "not grown yet: unlocks at Adult", { next, mood: Object.fromEntries(INTENTS.map((k, i) => [k, Math.round(mood[i] * 1000) / 1000])) });
    let cands = this.candidates(text, obs, actions, mems, fc, surprises, ts);
    if (phrase && this.can("claude")) {
      try { const extra = await phrase(this.claudeContext(text, actions, mems, fc)); for (const t of (extra || []).slice(0, 3)) if (typeof t === "string" && t && t.length < 400) cands.push({ text: t.replace(/—/g, ","), style: "claude" }); } catch { /* the offline path still answers */ }
    }
    const blocked = [];
    if (this.can("selfcheck")) cands = cands.filter((c) => { const why = selfCheck(c.text, this.memory.beliefs); if (why) blocked.push({ text: c.text, why }); return !why; });
    if (!cands.length) cands = [{ text: "Tell me more.", style: "short" }];
    add("verify", this.can("selfcheck") ? (blocked.length ? `blocked ${blocked.length} reply that contradicted what it knows` : `all ${cands.length} candidates consistent with what it knows`) : "not grown yet: unlocks at Adult", { blocked });
    for (const c of cands) c.f = replyFeatures(this.enc.encode(c.text), c.text, emb, /told me|you said/.test(c.text), c.text.trim().endsWith("?"));
    const scores = this.taste.rank(cands.map((c) => c.f)); cands.forEach((c, i) => (c.score = scores[i]));
    let chosen, how;
    if (this.can("taste")) {
      const order = cands.map((_, i) => i).sort((a, b) => cands[b].score - cands[a].score);
      chosen = cands[order[0]]; how = `picked the ${chosen.style} reply (${Math.round(chosen.score * 100)}% predicted approval)`;
      if (cands.length > 1 && this.r() < 0.15) { chosen = cands[pick(this.r, order.slice(1))]; how = `exploring: tried the ${chosen.style} reply to keep learning your taste`; }
    } else {
      const want = st0.index === 0 ? "question" : "medium"; chosen = cands.find((c) => c.style === want) || cands[0];
      how = `still learning your taste (unlocks at Adult); used its ${chosen.style} reply`;
    }
    add("choose", how, { candidates: cands.map((c) => ({ text: c.text, style: c.style, score: Math.round(c.score * 1000) / 1000 })) });
    const quoted = mems.find((m) => m.ep.text.length > 8 && chosen.text.includes(m.ep.text.slice(0, 40)));
    const id = Math.floor(this.r() * 2 ** 48).toString(36);
    const facts = this.memory.beliefs.filter((b) => b.norm && b.status === "active" && chosen.text.toLowerCase().includes(b.norm)).map((b) => b.id);
    this.replies.set(id, { id, ts, text: chosen.text, f: Array.from(chosen.f), quoted: quoted ? quoted.f : null, facts, fb: 0, trace: tr.map((s) => ({ stage: s.stage, summary: s.summary, active: s.active })) });
    this.mark("replies", id);
    if (this.replies.size > 500) for (const [k, v] of this.replies) { if (this.replies.size <= 400) break; if (!v.fb) { this.replies.delete(k); this.mark("replies", k, true); } }
    if (obs.memoryQuery && this.memory.ranker.learn) {
      const src = this.memory.beliefs.filter((b) => (b.kind === "person" || b.kind === "attribute") && b.status === "active" && b.norm && chosen.text.toLowerCase().includes(b.norm));
      if (src.length === 1) this.memory.learnRanking(emb, text, ts, topic, src[0].ep, mems.map((m) => m.ep.id));
    }
    for (const m of mems.slice(0, 3)) { m.ep.acc++; this.mark("episodes", m.ep.id); }
    if (chosen.guess) this.pending = { item: chosen.guess, ts };
    this.push(this.log, "log", { role: "bot", text: chosen.text, ts, rid: id }, 300);
    const slept = this.maybeSleep(ts);
    return { reply: chosen.text, id, trace: tr, stageUp: up, events: learnEvents, slept };
  }

  candidates(text, obs, actions, mems, fc, surprises, now) {
    const r = this.r, st = this.stage().index, B = this.memory.beliefs, act = (k) => B.filter((b) => b.status === "active" && k.includes(b.kind));
    const ack = [], extra = []; let question = null, guessItem = null;
    const list = (xs) => (xs.length < 2 ? xs[0] : xs.slice(0, -1).join(", ") + " and " + xs[xs.length - 1]);
    const newLikes = actions.filter((a) => a.action === "new" && (a.kind === "like" || a.kind === "hobby")).map((a) => a.obj);
    const newDis = actions.filter((a) => a.action === "new" && a.kind === "dislike").map((a) => a.obj);
    if (newLikes.length) ack.push(st === 0 ? pick(r, [`Ooh, ${list(newLikes)}! Saving ${newLikes.length > 1 ? "those" : "that"}.`, `${cap(list(newLikes))}! I'll remember you love ${newLikes.length > 1 ? "those" : "that"}.`]) : `Noted: you're into ${list(newLikes)}.`);
    if (newDis.length) ack.push(st === 0 ? `Got it, no ${list(newDis)} for you.` : `Noted: ${list(newDis)} ${newDis.length > 1 ? "are" : "is"} not your thing.`);
    for (const a of actions) {
      const o = a.obj || "";
      if (a.action === "new" && (a.kind === "like" || a.kind === "hobby" || a.kind === "dislike")) continue;
      else if (a.action === "new" && a.kind === "pain") ack.push(`Noted: ${o} is wearing on you.`);
      else if (a.action === "new" && a.kind === "goal") ack.push(`Goal saved: ${o}.`);
      else if ((a.action === "new" || a.action === "update") && a.kind === "person") ack.push(`Got it: ${titleCase(o)} is your ${a.detail}.`);
      else if ((a.action === "new" || a.action === "update") && a.kind === "attribute") ack.push(`Got it: ${attrPhrase(a.detail, o)}.`);
      else if (a.action === "reinforce" && (a.kind === "like" || a.kind === "hobby")) ack.push(`${cap(o)} again. That's a real pattern for you.`);
      else if (a.action === "reinforce" && (a.kind === "pain" || a.kind === "dislike")) ack.push(`${cap(o)} keeps coming up.`);
      else if (a.action === "supersede") ack.push(`Updated: I had you down as ${a.kind === "dislike" || a.kind === "pain" ? "liking" : "not liking"} ${o}. Corrected.`);
      else if (a.action === "retract") ack.push(`My mistake. I've removed ${o} from what I thought about you.`);
      else if (a.action === "contest") question = `Earlier you felt the opposite about ${o}. Has that changed?`;
      else if (a.action === "forget") { ack.push(`Done. I erased ${a.obj} and retrained without it.`); question = "Anything else you want me to forget?"; }
      else if (a.action === "corrected") ack.push("Sorry, I got that wrong. I've lowered my confidence in what led me there.");
    }
    if (obs.answered) ack.unshift(obs.answer === "yes" ? pick(r, ["I knew it!", "Called it.", "Good guess on my part."]) : pick(r, ["Noted, wrong guess.", "Huh, I was off on that one.", "Okay, learning."]));
    for (const s of surprises.slice(0, 1)) if (st >= 1) extra.push(`I'd have guessed you ${s.p > 0.5 ? "liked" : "disliked"} ${s.obj} (${Math.round(s.p * 100)}%), so that's useful to learn.`);
    const answer = obs.memoryQuery || obs.question ? this.answer(text, mems, now) : null;
    if (answer) ack.unshift(answer);
    const pains = act(["pain"]).map((b) => b.obj), likes = act(["like", "hobby"]).map((b) => b.obj), polar = actions.some((a) => TASTE.has(a.kind));
    if (obs.frustration > 0.5 || (obs.sentiment < -0.4 && !polar)) extra.push("That sounds draining." + (likes.length && st >= 2 ? ` Maybe some ${pick(r, likes.slice(0, 3))} later would help.` : ""));
    else if (obs.sentiment > 0.4 && !polar) extra.push("Love that.");
    if (this.can("recall") && !answer) {
      const rc = mems.find((m) => m.score > 0.6 && (m.f[0] > 0.7 || m.f[1] > 0.35) && !m.ep.isq && normPhrase(m.ep.text) !== normPhrase(text) && !m.ep.game);
      if (rc) extra.push(`That connects to something you said ${ago(rc.ep.ts, now)}: "${rc.ep.text.length < 90 ? rc.ep.text : rc.ep.text.slice(0, 87) + "..."}"`);
    }
    if (!question && this.can("guess") && actions.some((a) => a.action === "new" && (a.kind === "like" || a.kind === "hobby")) && r() < 0.6) {
      const known = new Set(B.map((b) => b.norm)), opts = this.items.filter((i) => !known.has(normPhrase(i.item))).map((i) => [i.item, this.prefs.score(this.enc.encode(i.item))]).sort((a, b) => b[1] - a[1]);
      if (opts.length && opts[0][1] > 0.62) { guessItem = opts[0][0]; question = `I bet you'd like ${guessItem} too. Am I right?`; }
    }
    if (!question) {
      const have = (k, n) => (k === "lives in" ? B.filter((b) => b.status === "active" && b.detail === k).length : k === "works as" ? B.filter((b) => b.status === "active" && ["works as", "works at", "is a"].includes(b.detail)).length : act([k]).length) >= n;
      const gap = GAPS.find(([k, n]) => !have(k, n) && !(k === "hobby" && act(["like"]).length >= 4) && !(this.lastQ && GAPS.find((g) => g[0] === k)[2].includes(this.lastQ)));
      if (gap && (st <= 1 || r() < 0.3)) question = pick(r, gap[2]);
      else if (obs.frustration > 0.5 && pains.length) question = `Is ${pains[0]} getting any better, or worse?`;
      else if (this.can("rhythm") && fc[0] && fc[0].p > 0.35 && fc[0].label.includes("/")) question = `Around this time you usually talk about ${fc[0].label.split(" / ").slice(0, 2).join(" and ")}. How's that going?`;
      else question = pick(r, ["What else is on your mind?", "How are you feeling about it?", "What happened next?"]);
    }
    if (!ack.length && !extra.length) {
      const nw = this.voice.newWords.filter((w) => /^[a-z]{3,}$/.test(w));
      ack.push(st === 0 ? (nw.length ? `New word for me: "${nw[0]}".` : pick(r, ["I'm listening. I'm still small.", "Tell me more, I'm learning.", "Hmm! Noted."])) : pick(r, ["I'm listening.", "Got it.", "Tell me more."]));
    }
    this.lastQ = question;
    const short = ack.slice(0, 2).join(" ") || extra[0], medium = [...ack, ...extra].slice(0, 3).join(" "), asking = [...[...ack, ...extra].slice(0, 2), question].join(" ");
    const out = [{ text: short, style: "short" }, { text: medium, style: "medium" }, { text: asking, style: "question", guess: guessItem }];
    if (st >= 2 && this.voice.fingerprint().slang > 3) out.push({ text: medium + " " + pick(r, ["🙂", "🔥", "👍"]), style: "emoji" });
    const seen = new Set(); return out.filter((c) => c.text && !seen.has(c.text) && seen.add(c.text));
  }
  answer(text, mems, now) {
    const low = text.toLowerCase(), B = this.memory.beliefs.filter((b) => b.status === "active");
    let m = low.match(/\b(?:what(?:'s| is)|who(?:'s| is)) my (?<rel>[a-z]+(?: [a-z]+)??)(?:'s name)?\b/);
    if (m) { const b = B.find((x) => (x.kind === "person" || x.kind === "attribute") && x.detail === m.groups.rel); if (b) return `Your ${m.groups.rel} is ${b.kind === "person" ? titleCase(b.obj) : b.obj}.`; }
    if (/\bwhere do i live\b/.test(low)) { const b = B.find((x) => x.detail === "lives in"); if (b) return `You live in ${titleCase(b.obj)}.`; }
    if (/\b(?:what do i do|where do i work|what(?:'s| is) my job)\b/.test(low)) { const w = B.filter((x) => ["works as", "works at", "is a"].includes(x.detail)); if (w.length) return cap(w.map((b) => attrPhrase(b.detail, b.obj)).join(" and ")) + "."; }
    if (/\b(?:what do i (?:like|love)|what do you know about me|tell me about me|what have i told you)\b/.test(low)) {
      const l = B.filter((b) => b.kind === "like" || b.kind === "hobby").slice(-5).map((b) => b.obj), d = B.filter((b) => b.kind === "dislike" || b.kind === "pain").slice(-4).map((b) => b.obj);
      const parts = []; if (l.length) parts.push("you're into " + l.join(", ")); if (d.length) parts.push("you could do without " + d.join(", "));
      return parts.length ? cap(parts.join("; ")) + "." : "Not much yet. Tell me about your week and I'll start learning.";
    }
    if (/\bwhat do i (?:hate|dislike)\b/.test(low)) { const d = B.filter((b) => b.kind === "dislike" || b.kind === "pain").map((b) => b.obj).slice(-5); return d.length ? `You don't like ${d.join(", ")}.` : "You haven't told me anything you dislike yet."; }
    if (/\b(?:how (?:old|smart|big) are you|what stage|how are you growing)\b/.test(low)) { const s = this.stage(); return `I'm a ${s.stage.name} with ${this.nParams().toLocaleString()} parameters. ${s.next ? `${Math.round(s.progress * 100)}% of the way to ${s.next.name}.` : "Fully grown."}`; }
    if (/\b(?:what(?:'s| is) your name|who are you)\b/.test(low)) return `I'm ${this.name || "your bot"}. You're raising me.`;
    const st = mems.filter((x) => !x.ep.isq && !x.ep.game);
    if (st.length && st[0].score > 0.3 && this.can("recall")) return `You told me ${ago(st[0].ep.ts, now)}: "${st[0].ep.text}"`;
    return null;
  }
  claudeContext(text, actions, mems, fc) {
    const B = this.memory.active(), list = (k) => B.filter((b) => k.includes(b.kind)).slice(-10).map((b) => b.obj).join(", ") || "unknown";
    return { system: `You are ${this.name}, a personal bot the user is raising. Reply in one or two short sentences, warm and specific, using only what you know about them below. Never invent facts about them. No em dashes. Return JSON: {"replies": ["...", "..."]} with two different replies.`,
      user: [`They said: ${text}`, `They like: ${list(["like", "hobby"])}`, `They dislike: ${list(["dislike"])}`, `What wears on them: ${list(["pain"])}`,
        `People and pets: ${B.filter((b) => b.kind === "person").map((b) => `${b.detail} ${b.obj}`).join(", ") || "none known"}`,
        `About them: ${B.filter((b) => b.kind === "attribute").map((b) => `${b.detail} ${b.obj}`).join(", ") || "nothing yet"}`,
        `Just learned: ${actions.map((a) => `${a.action} ${a.obj || ""}`).join(", ") || "nothing"}`,
        `Usual topics now: ${fc.map((f) => f.label).join(", ")}`, "Relevant memories:", ...mems.slice(0, 4).map((m) => `- ${m.ep.text}`)].join("\n") };
  }
  feedback(id, value, ts = Date.now() / 1000, why = "") {
    const r = this.replies.get(id); if (!r) return { ok: false };
    const prev = r.fb; r.fb = value; this.mark("replies", id);
    const res = this.taste.learn(Float32Array.from(r.f), value > 0, id);
    if (r.quoted) this.memory.rupdate([r.quoted], value > 0 ? 1 : 0);
    if (value < 0 && why && r.facts.length) this.memory.penalize(r.facts, ts, why);
    this.touch();
    return { ok: true, predicted: res.pred[0], changed: prev !== value, stageUp: this.checkStage(ts) };
  }
  complete(prefix) { return this.can("finish") ? this.voice.complete(prefix) : ""; }
  replyInfo(id) { const r = this.replies.get(id); return r ? { text: r.text, trace: r.trace, fb: r.fb } : null; }
  maybeSleep(ts) { return this.nUser - this.lastSleep >= 40 ? this.sleep(ts) : null; }
  sleep(ts = Date.now() / 1000) { // consolidation: rehearse and anchor every network, recalibrate, merge topics, fade stale beliefs
    const out = { consolidated: [this.prefs, this.habits, this.taste].map((L) => L.consolidate()).filter(Boolean).length, topicsMerged: this.topics.merge(), beliefsFaded: this.memory.decay(ts) };
    this.lastSleep = this.nUser; this.event(ts, "sleep", out); this.touch(); return out;
  }
  forget(phrase, ts = Date.now() / 1000) { // exact unlearning: erase, then rebuild every network from what remains
    const out = this.memory.forget(phrase), key = normPhrase(phrase).split(" ").filter((w) => w.length > 2);
    this.dropForgotten(out.facts);
    this.relearn();
    for (const g of this.guesses) if (out.facts.includes(normPhrase(g.item))) { g.item = "[forgotten]"; this.mark("guesses", g.id); }
    for (const l of this.log) if (key.length && key.every((w) => words(l.text).includes(w))) { l.text = "[forgotten]"; this.mark("log", l.id); }
    this.event(ts, "forget", { facts: out.facts.length, episodes: out.episodes.length });
    this.touch();
    return { action: "forget", obj: normPhrase(phrase), facts: out.facts, episodes: out.episodes.length };
  }
  relearn() { // replay what remains into fresh networks; nothing learned from erased data survives
    this.fresh();
    const keep = new Set(this.memory.beliefs.filter((b) => ["active", "contested", "superseded"].includes(b.status)).map((b) => b.kind + "|" + b.norm));
    for (const e of this.memory.eps) {
      if (e.gone) continue;
      if (e.source !== "chat") { // game answers and imported facts teach tastes only
        for (const f of perceive(e.text).facts) if (TASTE.has(f.kind) && keep.has(f.kind + "|" + normPhrase(f.obj))) this.prefs.learn(this.enc.encode(f.obj), POLAR[f.kind] > 0, normPhrase(f.obj), 0.7);
        continue;
      }
      const { topic } = this.topics.assign(e.emb, e.text); this.topics.noteTime(topic, e.ts);
      const obs = perceive(e.text), intent = intentOf(obs);
      for (const f of obs.facts) if (TASTE.has(f.kind) && keep.has(f.kind + "|" + normPhrase(f.obj))) this.prefs.learn(this.enc.encode(f.obj), POLAR[f.kind] > 0, normPhrase(f.obj), f.conf);
      this.habits.learn(this.habits.context(e.ts, this.prevIntent, this.topics.centroid(this.prevTopic), this.recent), intent);
      this.voice.observe(e.text);
      for (let k = 0; k < this.recent.length; k++) this.recent[k] = 0.7 * this.recent[k] + 0.3 * e.emb[k];
      this.prevTopic = topic; this.prevIntent = intent;
    }
    for (const r of this.replies.values()) if (r.fb) this.taste.learn(Float32Array.from(r.f), r.fb > 0, r.id);
  }
  correctBelief(id, ts = Date.now() / 1000) { // "that's wrong" on a belief: flip a taste or stressor, retract a fact
    const b = this.memory.beliefs.find((x) => x.id === id); if (!b) return null;
    let a;
    if (b.kind in POLAR) {
      const kind = b.kind === "dislike" || b.kind === "pain" ? "like" : "dislike", ev = [];
      a = this.learnTaste(kind, b.obj, 0.8, ts, b.ep, true, "chat", ev);
    } else { this.memory.setStatus(b, "retracted", ts, "you said this was wrong"); this.syncBelief(b, ts); a = { action: "retract", obj: b.norm }; }
    this.event(ts, "corrected", { obj: b.norm, to: a.kind || "removed" }); this.touch();
    return a;
  }
  beliefDetail(id) {
    const b = this.memory.beliefs.find((x) => x.id === id); if (!b) return null;
    const ev = this.memory.eps.filter((e) => !e.gone && (e.id === b.ep || (b.norm && normPhrase(e.text).includes(b.norm)))).slice(-6)
      .map((e) => ({ text: e.text, ts: e.ts, source: e.source }));
    const g = TASTE.has(b.kind) ? this.guess(b.obj) : null, node = `${nodeOf(b).type}:${b.norm}`;
    const links = [...this.graph.edges.values()].filter((e) => e.live && (e.a === node || e.b === node) && e.a !== "you").map((e) => ({ rel: e.rel, other: this.graph.nodes.get(e.a === node ? e.b : e.a)?.label || "?" }));
    return { ...b, evidence: ev, links, network: g ? { neural: g.neural, episodic: g.episodic, blend: g.p, because: g.because } : null };
  }

  // ---- views
  graphView(limit = 140) {
    const live = [...this.graph.edges.values()].filter((e) => e.live), deg = new Map();
    for (const e of live) for (const n of [e.a, e.b]) deg.set(n, (deg.get(n) || 0) + 1);
    const nodes = [...this.graph.nodes.values()].filter((n) => n.id === "you" || deg.get(n.id)).sort((a, b) => (b.id === "you") - (a.id === "you") || b.weight + (deg.get(b.id) || 0) - a.weight - (deg.get(a.id) || 0)).slice(0, limit);
    const keep = new Set(nodes.map((n) => n.id)), bel = new Map();
    for (const b of this.memory.beliefs) if ((b.status === "active" || b.status === "contested") && b.norm) bel.set(`${nodeOf(b).type}:${b.norm}`, b.id);
    return { nodes: nodes.map((n) => ({ ...n, degree: deg.get(n.id) || 0, belief: bel.get(n.id) ?? null })), edges: live.filter((e) => keep.has(e.a) && keep.has(e.b)), total: { nodes: this.graph.nodes.size, edges: live.length } };
  }
  table(name, { q = "", page = 0, size = 50 } = {}) {
    const fmt = (ts) => (ts ? new Date(ts * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "");
    const label = (id) => this.graph.nodes.get(id)?.label || id;
    const T = {
      beliefs: [["What", "Kind", "Detail", "Status", "Confidence", "Mentions", "Learned from", "Last seen"], this.memory.beliefs.filter((b) => b.status !== "erased").map((b) => [b.obj, b.kind, b.detail, b.status, b.conf, b.mentions, (b.source || "chat").replace(/^import:/, ""), fmt(b.last), b.id])],
      people: [["Name", "Who", "Status", "Since"], this.memory.beliefs.filter((b) => b.kind === "person" && b.status !== "erased").map((b) => [titleCase(b.obj), b.detail, b.status, fmt(b.first), b.id])],
      messages: [["When", "Message", "Topic", "Source", "Recalled"], this.memory.eps.filter((e) => !e.gone).map((e) => [fmt(e.ts), e.text, e.topic >= 0 ? this.topics.label(e.topic) : "", e.source.replace(/^import:/, "from "), e.acc])],
      nodes: [["Node", "Type", "Weight", "Links", "First seen"], [...this.graph.nodes.values()].map((n) => [n.label, n.type, n.weight, this.graph.degree(n.id), fmt(n.first)])],
      links: [["From", "Link", "To", "Weight", "Live"], [...this.graph.edges.values()].map((e) => [label(e.a), e.rel, label(e.b), Math.round(e.weight * 10) / 10, e.live ? "yes" : "no"])],
      ratings: [["When", "Reply", "Rating"], [...this.replies.values()].filter((r) => r.fb).map((r) => [fmt(r.ts), r.text, r.fb > 0 ? "liked" : "disliked"])],
      guesses: [["When", "Thing", "Its guess", "You said", "Right?", "From"], this.guesses.map((g) => [fmt(g.ts), g.item, `${Math.round(g.p * 100)}% like`, g.y ? "like" : "dislike", g.correct ? "yes" : "no", g.source])],
    };
    const [cols, rows0] = T[name] || T.beliefs, ql = q.trim().toLowerCase();
    const rows = (ql ? rows0.filter((r) => r.slice(0, cols.length).some((c) => String(c).toLowerCase().includes(ql))) : rows0).slice().reverse();
    return { name, columns: cols, total: rows.length, page, rows: rows.slice(page * size, page * size + size), counts: Object.fromEntries(Object.entries(T).map(([k, v]) => [k, v[1].length])) };
  }
  snapshot() {
    const st = this.stage(), B = this.memory.beliefs, groups = { like: [], dislike: [], pain: [], person: [], attribute: [], goal: [] };
    for (const b of B) { const g = b.kind === "hobby" ? "like" : b.kind; if ((b.status === "active" || b.status === "contested") && groups[g]) groups[g].push({ id: b.id, obj: b.obj, detail: b.detail, conf: b.conf, status: b.status, mentions: b.mentions, kind: b.kind, source: b.source || "chat" }); }
    for (const k in groups) groups[k].sort((a, b) => b.conf * b.mentions - a.conf * a.mentions);
    const revisions = B.filter((b) => b.status === "superseded" || b.status === "retracted").slice(-6).reverse().map((b) => ({ obj: b.obj, kind: b.kind, why: b.history[b.history.length - 1]?.why || "" }));
    const g = this.guesses, curve = [];
    for (let i = 10; i <= g.length; i += Math.max(5, Math.floor(g.length / 40))) curve.push({ n: i, acc: mean(g.slice(Math.max(0, i - 20), i).map((x) => +x.correct)) });
    const hours = Array.from({ length: 7 }, () => new Array(24).fill(0));
    for (const e of this.memory.eps) if (e.source === "chat" && !e.gone) { const d = new Date(e.ts * 1000); hours[(d.getDay() + 6) % 7][d.getHours()]++; }
    return {
      name: this.name, born: this.born, stage: st, metrics: this.metrics(), params: this.nParams(), log: this.log.slice(-60), pending: this.pending,
      profile: groups, revisions, topics: this.topics.live().map((i) => ({ label: this.topics.label(i), count: this.topics.counts[i] })).sort((a, b) => b.count - a.count).slice(0, 10),
      learners: [this.prefs, this.habits, this.taste].map((L) => L.describe()), voice: { params: this.voice.nParams(), ...this.voice.fingerprint(), ppl: this.voice.ppl.slice(-200) },
      ranker: this.memory.ranker, trust: this.prefs.trust(), guesses: { total: g.length, recent: g.length ? mean(g.slice(-30).map((x) => +x.correct)) : null, curve, last: g.slice(-8).reverse() },
      events: this.events.slice(-40).reverse(), activity: hours, growth: this.growthCurve(), imported: this.imported,
      store: { episodes: this.memory.eps.length, beliefs: B.length, nodes: this.graph.nodes.size, edges: this.graph.edges.size, replies: this.replies.size, guesses: g.length },
    };
  }
  growthCurve() {
    const c = this.habits.curve, out = [], stepN = Math.max(1, Math.floor(c.length / 60));
    for (let i = 0; i < c.length; i += stepN) out.push({ msg: c[i][0], params: c[i][2] + this.prefs.nParams() + this.taste.nParams() });
    return out;
  }

  // ---- storage: tables of records, saved incrementally
  meta() {
    return { id: "bot", schema: SCHEMA, seed: this.seed, name: this.name, born: this.born, nUser: this.nUser, lastSleep: this.lastSleep, reached: this.reached, seq: this.seq, imported: this.imported,
      pending: this.pending, prevTopic: this.prevTopic, prevIntent: this.prevIntent, recent: pack16(this.recent), ranker: this.memory.ranker, nextId: this.memory.nextId };
  }
  learnerRecords() { return [{ id: "prefs", v: this.prefs.toJSON() }, { id: "habits", v: this.habits.toJSON() }, { id: "taste", v: this.taste.toJSON() }, { id: "voice", v: this.voice.toJSON() }, { id: "topics", v: this.topics.toJSON() }]; }
  record(table, key) {
    switch (table) {
      case "meta": return this.meta();
      case "episodes": { const e = this.memory.byId(key); return e && this.memory.epRecord(e); }
      case "beliefs": return this.memory.beliefs.find((b) => b.id === key);
      case "nodes": return this.graph.nodes.get(key);
      case "edges": return this.graph.edges.get(key);
      case "replies": { const r = this.replies.get(key); return r && { ...r, f: pack32(r.f), quoted: r.quoted ? pack32(r.quoted) : null }; }
      case "guesses": return this.guesses.find((x) => x.id === key);
      case "events": return this.events.find((x) => x.id === key);
      case "log": return this.log.find((x) => x.id === key);
      default: return null;
    }
  }
  /** Changes since the last drain: [{table, key, value}] with value null for deletes. Saving costs what changed, not what exists. */
  drain({ learners = true } = {}) {
    const ops = [];
    for (const [t, m] of this.dirty) {
      if (t === "learners") continue;
      for (const [k, del] of m) { const v = del ? null : this.record(t, k); if (v || del) ops.push({ table: t, key: k, value: v ? JSON.parse(JSON.stringify(v)) : null }); }
      m.clear();
    }
    if (learners && this.dirty.get("learners").size) { for (const r of this.learnerRecords()) ops.push({ table: "learners", key: r.id, value: r }); this.dirty.get("learners").clear(); }
    return ops;
  }
  exportAll() {
    const t = { meta: [this.meta()], episodes: this.memory.eps.map((e) => this.memory.epRecord(e)), beliefs: this.memory.beliefs, nodes: [...this.graph.nodes.values()], edges: [...this.graph.edges.values()],
      replies: [...this.replies.keys()].map((k) => this.record("replies", k)), guesses: this.guesses, events: this.events, log: this.log, learners: this.learnerRecords() };
    return JSON.parse(JSON.stringify({ format: "mnemo-brain", schema: SCHEMA, saved: Date.now() / 1000, tables: t }));
  }
  static fromTables(t, enc, data) {
    const meta = (t.meta || [])[0];
    if (!meta || meta.schema !== SCHEMA) throw new Error("No bot here yet, or it was saved by another version of MNEMO.");
    const b = new Brain(enc, data, { seed: meta.seed, name: meta.name });
    Object.assign(b, { born: meta.born, nUser: meta.nUser, lastSleep: meta.lastSleep, reached: meta.reached, seq: meta.seq, imported: meta.imported || 0, pending: meta.pending });
    b.memory.loadRecords(t.episodes || [], t.beliefs || []); b.memory.ranker = meta.ranker;
    b.memory.nextId = Math.max(b.memory.nextId, meta.nextId || 1);
    b.graph.load(t.nodes || [], t.edges || []);
    const L = Object.fromEntries((t.learners || []).map((r) => [r.id, r.v]));
    if (L.prefs) { b.prefs.load(L.prefs, enc); b.habits.load(L.habits); b.taste.load(L.taste); b.voice.load(L.voice); b.topics.load(L.topics); }
    b.prevTopic = meta.prevTopic; b.prevIntent = meta.prevIntent; b.recent = unpack16(meta.recent);
    b.replies = new Map((t.replies || []).sort((x, y) => x.ts - y.ts).map((r) => [r.id, { ...r, f: Array.from(unpack32(r.f)), quoted: r.quoted ? Array.from(unpack32(r.quoted)) : null }]));
    const bySeq = (a) => (a || []).sort((x, y) => x.id - y.id);
    b.guesses = bySeq(t.guesses).slice(-600); b.events = bySeq(t.events).slice(-300); b.log = bySeq(t.log).slice(-300);
    for (const m of b.dirty.values()) m.clear();
    return b;
  }
}

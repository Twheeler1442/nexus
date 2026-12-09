// Where a bot lives. The brain hands over changed records after every message (Brain.drain); a store keeps them as
// tables of records, one record per message, belief, node, link, rating and guess, plus the network weights.
// Saving costs what changed, never what exists, so it stays fast as the bot grows.
//   - Your Claude account, when this page runs as a Claude artifact (private to you, follows you across devices)
//   - IndexedDB, the browser's own database (GitHub Pages, a local file server): this browser only
//   - Memory only, if neither is available (export the brain to keep it)

export const TABLES = ["meta", "episodes", "beliefs", "nodes", "edges", "replies", "guesses", "events", "log", "learners"];
const CHUNK = 180000; // characters per document part, under the 256 KB document cap
const withTimeout = (p, ms) => Promise.race([p, new Promise((r) => setTimeout(() => r(null), ms))]);

class IdbStore {
  constructor(db) { this.db = db; this.kind = "browser"; this.label = "Saved in this browser's database"; }
  static open() {
    return new Promise((res) => {
      try {
        const req = indexedDB.open("mnemo", 1);
        req.onupgradeneeded = () => { for (const t of TABLES) if (!req.result.objectStoreNames.contains(t)) req.result.createObjectStore(t); };
        req.onsuccess = () => res(new IdbStore(req.result));
        req.onerror = () => res(null);
        req.onblocked = () => res(null);
      } catch { res(null); }
    });
  }
  async load() {
    const tx = this.db.transaction(TABLES, "readonly"), out = {};
    await Promise.all(TABLES.map((t) => new Promise((r) => { const q = tx.objectStore(t).getAll(); q.onsuccess = () => { out[t] = q.result; r(); }; q.onerror = () => { out[t] = []; r(); }; })));
    return out.meta && out.meta.length ? out : null;
  }
  apply(ops) {
    if (!ops.length) return Promise.resolve();
    return new Promise((res, rej) => {
      const tx = this.db.transaction(TABLES, "readwrite");
      for (const o of ops) { const s = tx.objectStore(o.table); if (o.value) s.put(o.value, String(o.key)); else s.delete(String(o.key)); }
      tx.oncomplete = () => res(); tx.onerror = () => rej(tx.error);
    });
  }
  clear() { return new Promise((res) => { const tx = this.db.transaction(TABLES, "readwrite"); for (const t of TABLES) tx.objectStore(t).clear(); tx.oncomplete = () => res(); tx.onerror = () => res(); }); }
}

class ClaudeStore {
  // The artifact's private per-person database: data/users/<id>/lists/<table>/<bucket>. Documents are capped (256 KB
  // each, 25,000 per artifact), so records are packed into buckets (by id for growing tables, by hash for the rest)
  // and big records (network weights) are split into parts. Writes are coalesced and go out one at a time.
  constructor(db, uid) { this.db = db; this.base = `data/users/${uid}/lists`; this.kind = "account"; this.label = "Saved to your Claude account"; this.mirror = new Map(); this.dirty = new Map(); this.timer = null; this.chain = Promise.resolve(); }
  col(t) { return this.db.collection(`${this.base}/${t}`); }
  static seg(k) { return String(k).replace(/[^A-Za-z0-9_\-.:@+]/g, (c) => "~" + c.charCodeAt(0).toString(16)).slice(0, 180) || "_"; }
  static bucket(t, k) {
    if (t === "learners" || t === "meta") return ClaudeStore.seg(k);
    if (typeof k === "number") return "n" + Math.floor(k / 100);
    let h = 0; for (const c of String(k)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return "h" + (h % 64);
  }
  async load() {
    const out = {};
    for (const t of TABLES) {
      const snap = await this.col(t).get(), parts = new Map(), heads = [], m = new Map();
      for (const d of snap.docs) { const v = d.data(); if (v.part !== undefined) { const p = parts.get(v.of) || []; p[v.part] = v.s; parts.set(v.of, p); } else heads.push([d.id, v]); }
      out[t] = [];
      for (const [id, v] of heads) {
        const recs = JSON.parse(v.chunks ? (parts.get(id) || []).join("") : v.j), bm = new Map();
        for (const [k, rec] of recs) { bm.set(k, rec); out[t].push(rec); }
        m.set(id, bm);
      }
      this.mirror.set(t, m);
    }
    return out.meta && out.meta.length ? out : null;
  }
  apply(ops) {
    for (const o of ops) {
      const b = ClaudeStore.bucket(o.table, o.key), m = this.mirror.get(o.table) || new Map(); this.mirror.set(o.table, m);
      const bm = m.get(b) || new Map(); m.set(b, bm);
      if (o.value) bm.set(o.key, o.value); else bm.delete(o.key);
      const d = this.dirty.get(o.table) || new Set(); d.add(b); this.dirty.set(o.table, d);
    }
    clearTimeout(this.timer); this.timer = setTimeout(() => this.flush(), 1200);
    return Promise.resolve();
  }
  flush() {
    const work = [...this.dirty].flatMap(([t, bs]) => [...bs].map((b) => [t, b])); this.dirty = new Map();
    this.chain = this.chain.then(async () => {
      for (const [t, b] of work) {
        const recs = [...(this.mirror.get(t)?.get(b) || new Map())], c = this.col(t);
        if (!recs.length) { await c.doc(b).delete(); continue; }
        const j = JSON.stringify(recs);
        if (j.length <= CHUNK) { await c.doc(b).set({ j }); continue; }
        const n = Math.ceil(j.length / CHUNK);
        for (let i = 0; i < n; i++) await c.doc(`${b}.p${i}`).set({ part: i, of: b, s: j.slice(i * CHUNK, (i + 1) * CHUNK) });
        await c.doc(b).set({ chunks: n });
      }
    }).catch((e) => { this.error = e; console.warn("save failed", e); });
    return this.chain;
  }
  async clear() { for (const t of TABLES) { const snap = await this.col(t).get(); for (const d of snap.docs) await this.col(t).doc(d.id).delete(); } this.mirror = new Map(); }
}

class MemoryStore {
  constructor() { this.kind = "memory"; this.label = "Not saved: export your bot to keep it"; this.t = new Map(); }
  async load() { return null; }
  async apply(ops) { for (const o of ops) { const m = this.t.get(o.table) || new Map(); this.t.set(o.table, m); if (o.value) m.set(o.key, o.value); else m.delete(o.key); } }
  async clear() { this.t.clear(); }
}

export async function openStore() {
  if (window.claude && typeof window.claude.use === "function") {
    const [db, user] = await withTimeout(Promise.all([window.claude.use("db"), window.claude.use("user")]), 8000) || [];
    if (db && user) {
      try { const uid = await user.id(); if (uid) return new ClaudeStore(db, uid); } catch { /* fall through */ }
    }
  }
  return (await IdbStore.open()) || new MemoryStore();
}

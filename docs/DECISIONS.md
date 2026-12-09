# Decisions

Each entry: what was decided, why, and what it costs.

**Fork MNEMO into a new repository instead of rewriting it in place.** The specification changes the product's premise (no training, pretrained models only), so MNEMO stays a finished, separate project and NEXUS starts from its history. Reused: the rule extractor (now only a source of candidates), the local sentence encoder (now the vector half of hybrid search), the three.js vendor copy, the import idea (now a review queue). Removed: growth stages, the guessing game and its "Love it" and "Meh" buttons, network training, raising.

**Plain HTTP adapters, no vendor SDKs.** Five SDKs would pin versions and hide the wire format; one `httpx` client and roughly 150 lines per protocol covers OpenAI and everything compatible with it, Anthropic and Gemini, and lets the tests replay recorded server-sent events byte for byte. Cost: new provider features need a few lines here rather than an SDK upgrade.

**Drop a rejected parameter once and retry.** Reasoning models refuse `temperature`, OpenAI renamed `max_tokens`, providers differ on penalties. Rather than a compatibility matrix that goes stale, an adapter that receives "unsupported parameter X" removes X, retries once and records it, so a saved parameter profile works across models and the Model lab shows what was dropped.

**Never show private reasoning.** Anthropic thinking deltas and Gemini thought parts are skipped by the adapters; only answers are streamed, stored or shown. The interface visualizes orchestration events, which NEXUS observes directly, not model internals, which it cannot.

**SQLite for everything, with FTS5 and a small local embedding instead of a vector database.** One file is easy to back up, encrypt, restore, inspect and export. For one person's profile, memories and documents (thousands to tens of thousands of chunks), BM25 plus a 96-dimension embedding held in memory per type is fast and needs no service. pgvector or Qdrant can come later behind the same `SearchIndex` interface.

**Capture proposes; you confirm.** The rule extractor is precise but narrow, and a model extractor would send every message to a provider a second time. Either way a person's profile should not change because a sentence matched a pattern, so the default capture mode proposes and the review queue decides. Contradictions become proposals that name the fact they would replace. Sensitive topics are not captured at all unless you opt in, and then they are local-only by default.

**Policy is code that runs before the request exists.** Asking a model not to repeat something is not a control. The context builder withholds items before the packet is assembled, logs the decision for every candidate, and the tests assert against the HTTP body that left.

**Unknown prices are assumed expensive.** Discovered models often come without prices. Treating them as free would let a budget be exceeded silently; assuming a high price (configurable, default $15 in and $75 out per million tokens) means a budget can only be hit early, never late. Providers that report their own cost (Perplexity) are trusted for that call.

**A labelled test fixture instead of demo data.** The specification forbids simulated activity. The fixture is a provider that is plainly not a model: its answers begin "[Test fixture, not a model]", its events are flagged and drawn hollow, it is off by default, and it lets someone try routing, retrieval, privacy checks, budgets and the visuals without a key. It is also what the test suite uses.

**The brain comes from the MNI ICBM 152 template, not FreeSurfer's fsaverage.** fsaverage's licence is listed as unknown in the distribution NEXUS could access; the ICBM 2009 templates carry a short permissive notice. The template is an average of 152 brains, so its folds are slightly smoother than one person's, but they are real anatomy at 1 mm. Deep structures are template isosurfaces inside anatomical boxes, labelled approximate; an atlas would be more exact but the common ones carry non-commercial terms.

**The face comes from MediaPipe's canonical model.** It is Apache-2.0, anatomically proportioned and comes with landmark indices for eyes, lips and brows, which is what morph targets need. It is a face mask, so the back of the head is a labelled stylised shell.

**Morphs blended on the CPU.** Seven targets over seven thousand vertices is about fifty thousand multiply-adds a frame. Doing it in JavaScript lets the surface, its points and the 468-vertex wireframe share one position buffer, and avoids custom shader chunks that break between three.js releases.

**Vanilla ES modules, no build step.** The specification suggests React and React Three Fiber; nothing here needs a virtual DOM, and a buildless interface installs with `pip` alone and can be read file by file. Cost: hand-written DOM helpers (`ui.js`) instead of components.

**The SQL console is read-only.** Typed editors keep version history, sources and permissions consistent; a free-form `UPDATE` would bypass them. The console uses a separate read-only connection with an authorizer that refuses writes, `ATTACH` and multiple statements, so the guarantee does not depend on parsing SQL.

**Natural-language SQL sends table names only.** The model sees the schema, never rows, and the generated query is shown for review before it runs.

**Events never contain content.** Events are stored for replay and may be kept for months; message text and document text live in their own tables with their own deletion rules. A redaction filter drops any key that looks like a secret or carries text.

**Bounded everything.** Council is at most 2N+1 calls with one critique round; collaboration at most six; agents at most five steps after approval; retries at most two; fallback at most three providers. Every mode is checked against the call cap before it starts.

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

**The browser editions run the real backend on WebAssembly instead of a JavaScript port.** A port would mean two implementations of the context policy, routing, budgets and the schema, drifting apart, and the privacy tests would cover only one. Pyodide runs CPython 3.14 with numpy, pydantic, cryptography and FastAPI in a Web Worker, so the same package serves the browser, and the existing tests exercise the same code the browser runs. Cost: a first visit downloads about 45 MB, and work in the worker is slower than native Python.

**The interface calls FastAPI in-process through ASGI rather than a JavaScript API layer.** The page's fetch and WebSocket go through small shims into the ASGI app, so validation, errors, uploads and the event stream behave identically and the interface code has one path. The token and Host checks still run; the bridge supplies both.

**Storage in IndexedDB with a rollback journal.** Emscripten's IndexedDB filesystem syncs whole files, so WAL side files could leave a half-written database in storage; the browser editions use SQLite's rollback journal and sync within 1.2 seconds of a write and on page hide.

**Keys in the browser need a passphrase to persist.** Anything in browser storage can be read by scripts on the same origin (on GitHub Pages, every project page of the same account). Keys are kept in memory for the tab until a passphrase is set, then encrypted with a PBKDF2-derived Fernet key; the passphrase is never stored, so it cannot be recovered, and a lost passphrase means re-entering keys.

**Report a refused provider instead of proxying it.** A CORS proxy would put a NEXUS server, and the user's keys, in the middle. The browser edition calls providers directly; one that refuses calls from pages is reported as blocked with the way around it (the local edition or OpenRouter).

**Claude through claude.ai as its own provider.** Inside claude.ai the page may not reach other hosts, but it may ask Claude through the `sample` capability on the viewer's plan. Treating it as a provider keeps routing, the context policy, events and the cost ledger unchanged; its cost is recorded as zero with the source "none", not as free tokens.

**Self-hosted Pyodide for the website, CDN for the artifact.** GitHub Pages serves the runtime from the same origin (no third party sees visits; the CSP allows only the site itself). claude.ai pages may load Pyodide from its CDN, which keeps the artifact small.

**Bloom with a sanitising pass.** Additive holograms can produce a stray NaN in a float render target, which a bloom blur spreads over the whole frame; a pass before the bloom drops NaN and infinite values, and a pass after it turns light into alpha so the canvas stays transparent over the stage grid.

**A high-detail brain only where it pays.** The 380,000-face mesh (8 MB) loads on desktops with 8 or more cores and 8 GB or more of memory at high quality; others get the 180,000-face mesh. Point brightness is scaled so both look the same.

**`nexus app` opens a Chromium app window instead of bundling a browser engine.** Electron or a webview wrapper would add hundreds of megabytes and a second build per platform; Chrome, Edge, Brave or Chromium in app mode gives a window without browser chrome, and the default browser is the fallback.

**Chat subscriptions through a relay, not browser automation or Electron.** Driving chatgpt.com or gemini.google.com with Playwright, an extension or an embedded browser would let NEXUS use subscriptions without keys, but the consumer terms of those services rule out scripted access, accounts that do it get flagged, the scripts break with each redesign, and Google refuses sign-in inside embedded browsers. NEXUS does everything except the two actions that would be scripted: it builds the message (instructions plus only the context the privacy rules allow), opens the chat in your own browser, where you are already signed in, and waits for the reply you paste. Everything downstream (councils, critique, synthesis, memory, events, the ledger) treats that reply like any model answer.

**Chat sessions are never picked silently.** A relay waits on a person, so automatic routing skips it whenever another model is connected, and a council prefers a member that answers by itself for its synthesis.

**OpenRouter's PKCE sign-in as the no-copy key.** It is the one widely used provider whose sign-in hands an app its own key, so "Connect with OpenRouter" gives every automatic feature without pasting anything; the code is single-use and the key goes straight into the secret store.

**Tiers come from labels and prices, not model names.** Four tiers (local, light, advanced, frontier) give routing a sense of "big enough, not bigger". A model's tier is worked out from where it runs, its own fast or cheap capability label and its list price per million output tokens (advanced up to $15, frontier above that or unknown), so a model NEXUS has never heard of still lands somewhere sensible and you move it by editing its capabilities or price. Tier fit is one more visible weight in the score rather than a hard filter: a stronger model than needed is still allowed, just scored a little lower, and a weaker one lower still.

**A budget limit switches to free models instead of failing.** When a call would cross the per-task, daily or monthly dollar limit, NEXUS re-ranks your free options (Ollama, your chat sessions, the claude.ai edition's Claude) and carries on there, with a `budget.fallback` event and a note on the task. The per-task call cap is different: it bounds work, not money, so it is never dodged by switching models. With nothing free connected, the task stops and says what to connect.

**Prices are checked, dated and yours to overwrite.** The seeded list prices were checked on 9 December 2026 against the providers' pricing pages (standard tier, short prompts, no caching or batch discounts; Gemini 3.8 Flash is on introductory pricing until 31 December 2026, and DeepSeek is priced at its peak-hour rate). A newer catalog price replaces an older catalog price on start-up; a price you typed is never touched.

**Debate is council with a rebuttal round, still bounded.** After answering and critiquing each other, every member reads the critiques of its own answer and either changes it (saying what changed) or holds its position (saying why), and the synthesis reports who changed their mind. It is seven calls with two models; the council shrinks to fit the per-task call cap instead of failing when a smaller council would fit.

**A session manager without automation.** "Open each chat in its own window that keeps its sign-in" starts each chat in an app window with a browser profile of its own under the NEXUS folder, so you sign in once per chat and stay signed in, apart from your everyday browser. That is the useful part of an Electron wrapper (separate, persistent, side-by-side sessions) without embedding the sites, which some refuse, and without scripting them.

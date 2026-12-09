# NEXUS

**A personal intelligence environment you can open in a browser or run on your own computer.** Pretrained frontier models (GPT, Claude, Gemini, Perplexity and any OpenAI-compatible provider) supply the intelligence. NEXUS supplies the rest: one assistant identity across all of them, a profile of you in real tables you control, memory, documents, research with sources, routing, budgets, and a holographic command center that shows only what is actually happening.

![NEXUS in the browser: the holographic head with its high-detail anatomical brain, the telemetry ring of measured events, and every execution stage of the last answer on the right](docs/img/hero.png)

> Screenshots use the labelled **test fixture**, which stands in for a model when no key is set. Everything around it (routing, retrieval, privacy checks, budgets, events, the visuals) ran for real; fixture answers say so and fixture dots are drawn hollow.

## Three ways to run it, one codebase

| | In a browser | On your computer | Inside claude.ai |
|---|---|---|---|
| **Start** | Open the site ([twheeler1442.github.io/nexus](https://twheeler1442.github.io/nexus/) once Pages is on) | `curl -fsSL https://github.com/Twheeler1442/nexus/raw/main/install.sh \| sh` (macOS, Linux) or `irm https://github.com/Twheeler1442/nexus/raw/main/install.ps1 \| iex` (Windows) | Open the NEXUS artifact |
| **Backend** | The same Python package, running in a Web Worker on WebAssembly (Pyodide) | FastAPI server on 127.0.0.1 | Same as the browser |
| **Your data** | IndexedDB in that browser | `~/.nexus` (SQLite, files, backups) | IndexedDB in that browser |
| **Keys** | Passphrase vault (PBKDF2 + Fernet), never stored in clear | OS keychain or encrypted file | None needed |
| **Models** | Providers that accept calls from web pages, with your keys | Every provider, plus local Ollama models | Claude through the page, on your Claude plan |
| **Window** | A tab (or "Install app" from the browser menu) | Its own app window (`nexus app`), Start menu, Applications, desktop launcher | Installable as a desktop app from the Claude desktop app |

There is no separate "web version": `scripts/build_web.py` packs the Python package itself (minus the interface) into a bundle the browser runs. The interface calls the FastAPI app in-process through ASGI, so routes, the context policy, routing, budgets and events behave identically, and a plain backup moves your profile, memory and history between copies (Privacy > Move NEXUS to another copy). Details: [docs/WEB.md](docs/WEB.md).

| | |
|---|---|
| ![The boot sequence, a real log of each step: WebAssembly runtime, packages, code, storage, database](docs/img/boot.png) | ![The key vault in the browser edition's Model lab](docs/img/vault.png) |
| **Boot**: every line is a step that just finished, timed from page open: the CPython 3.14 runtime, compiled packages, NEXUS's own modules, your stored database, migrations and the index. | **Key vault**: in the browser, keys last for the tab until you set a passphrase; then they are encrypted with a key derived from it, and a new tab asks to unlock. |

### On your computer, by hand

```bash
pip install -e .                          # Python 3.10+; no GPU, no local models needed
python -m nexus app --fixture             # starts the server and opens NEXUS in its own window
python -m nexus serve --open              # or as a tab in your browser
```

Then open the **Model lab**, paste a key for any provider, press **Test connection** (it lists the provider's models for free, or makes one tiny billed call for Perplexity), and turn the fixture off. Docker: `docker compose up` (published on 127.0.0.1 only; `docker compose exec nexus nexus token` prints the API token). `make web` builds and serves the browser edition locally; `make test`, `make lint`, `make assets` (rebuild the meshes), `python -m nexus doctor`.

## Chatbots with or without API keys

Every model can be reached three ways, and you can mix them in one council:

| Connection | Needs | How it works |
|---|---|---|
| **Your chat subscription** (ChatGPT, Claude, Gemini, Perplexity, Grok, DeepSeek) | Nothing but being signed in | NEXUS prepares the message with the assistant's instructions and only the context your privacy rules allow. A dock asks you to copy it, opens the chat (on your computer, in its own window beside NEXUS), and takes the reply you paste back. From there it is an ordinary answer: remembered, critiqued, synthesised, shown in the observatory, $0 in the ledger. |
| **API key** | A key, pasted once | Fully automatic, streamed, every mode including research and agents. |
| **No-key alternatives** | Varies | Claude through the claude.ai edition, local models through Ollama, and **Connect with OpenRouter**, which signs you in and returns a key without copying one (OpenRouter also lists free models). |

The Model lab opens with **How each AI connects**: one row per AI (ChatGPT, Claude, Gemini, Perplexity, Grok, DeepSeek, Mistral, open models) and one column per way in (API key, your chat, OpenRouter, local), each with its live status. Two switches sit under it: **Prefer free and local models when they can do the job**, and, on your computer, **Open each chat in its own window that keeps its sign-in**, a small session manager that gives every chat a browser profile of its own so you sign in once and stay signed in, apart from your everyday browser.

![A request waiting on the user's ChatGPT chat: copy the prepared message, paste the reply back](docs/img/relay.png)

**Learn about me.** Pick the mode (or Profile, Capture) and a connection, and NEXUS asks it what it knows about you, one fact per line. Only the question leaves; the reply becomes proposed facts in Profile, Review, each with the line it came from. Your chat subscriptions with memory know you best.

**Save this.** "Add all of this to memory", "remember that ...", "save this to my profile": NEXUS writes each line to the memory table at once, proposes any "Key: value" lines as profile facts for review, and tells the model what it saved so it confirms instead of claiming it cannot remember.

NEXUS never types into or reads from the chat sites by itself. Their consumer terms rule out scripted use, accounts that do it get flagged, and the scripts break whenever a site changes, so the copy and the paste stay yours. Automatic routing uses a chat subscription only when nothing else is connected; pick one in Manual or Council mode, and in a council a member that answers by itself writes the synthesis.

## What it does

| Area | What you get | How it is kept honest |
|---|---|---|
| **Models** | OpenAI, Anthropic, Gemini, Perplexity, OpenRouter, DeepSeek, Mistral, xAI, Ollama and any OpenAI-compatible endpoint, streamed through one adapter interface (plain HTTP, no vendor SDKs) | A provider shows "connected" only after a real test answered. Rejected parameters are dropped once and recorded |
| **Modes** | Instant, intelligent routing, manual, collaborative (plan, parallel subtasks, synthesis), council (independent answers, one critique round, synthesis that keeps disagreements), debate (council plus a rebuttal round, then a synthesis that says who changed their mind), deep research, agent (plan, approval, steps), side-by-side compare | Every mode has a fixed call budget checked before any money is spent; no unbounded model-to-model loops |
| **Your picks** | A model list beside the mode selector (Automatic, or any connected model), a primary and secondary for all requests or per kind, and the model each agent uses | Pinned models still pass the budget check; a failing primary falls back to the secondary, then by score |
| **Routing** | Each request is classified (code, web, review, documents, planning, long context, general), given a wanted tier (a short simple question starts local, everyday chat light, code and research advanced, "prove", "architecture" or "edge cases" frontier), and every usable model scored on capability, tier fit, measured reliability, cost, measured latency, the role you gave each provider and your own benchmark scores | The full score table is stored with the decision and shown in the Model lab preview |
| **Profile** | Characteristics, people, places, goals and projects in a normalized schema with sources, version history, sensitivity, local-only flags and per-provider permission rules; a review queue; a knowledge graph | Nothing said in chat becomes a fact until you confirm it. Sensitive topics are not captured unless you opt in. A contradiction never overwrites a confirmed fact |
| **Privacy** | Each call gets a minimal context packet; local-only items never reach a remote model, sensitive ones need an allow rule; "What was used for this answer?" lists everything considered, sent or withheld, and why | Enforced in code before the request is built; tests inspect the outgoing HTTP body to prove it |
| **Memory and documents** | Memories you ask for, PDF, Word, Excel (every sheet), CSV, JSON, HTML and text with page, sheet range or section locators; spreadsheets become SQL tables; hybrid keyword and local-embedding search | Scanned pages are reported unread (no OCR configured), Excel formulas are read as cached values and the note says so |
| **Research** | Perplexity finds sources, NEXUS stores each one and fetches a passage from the page itself (SSRF-guarded), then an analysis model answers with citations | Findings stay separate from model summaries; you verify, reject or add them to memory |
| **Costs** | Per-task, daily ($2) and monthly ($20) budgets, call caps and a concurrency limit; four intelligence tiers (local, light, advanced, frontier) in the routing score; a fall back to your free and local models when a limit would be crossed; a Costs tab with spend by model, tier, task and call, the monthly pace, and a calculator that prices any usage pattern on every model | Calls are priced before they run; unknown prices are assumed high, not free; every cost says whether it was reported or estimated; list prices were checked on 9 December 2026 and a price you type always wins |
| **Interface** | Ten view modes, bloom, a high-detail brain, a telemetry ring, an inspector, trace replay, presets, voice with lip sync, reduced motion, a phone layout | Dots move only when an event reports a transfer; the ring's ticks are events per second; the legend states the scale and names the decorative motion |

## The holographic command center

<p align="center"><img src="docs/img/trace.gif" width="604" alt="One request crossing the neural observatory: dots leave the orchestrator for the search index, profile and documents, then the model, and come back"></p>

| | |
|---|---|
| ![Exploded anatomical brain with contour lines along every fold](docs/img/exploded.png) | ![The face on its projector base](docs/img/face.png) |
| **Brain**: real cortical folds, cerebellum and brainstem extracted from the MNI ICBM 152 average-brain template, about 380,000 faces on capable machines (180,000 otherwise), engraved with contour lines of fold depth; deep structures segmented from the same template inside anatomical boxes. Regions light only when an event maps to them (planning in prefrontal, memory in hippocampus, language in temporal, data in parietal). | **Face**: Google's MediaPipe canonical face, opened at the eyes and mouth, subdivided to 7,000 vertices, with depth contours, morph targets for jaw, lips, smile, blinks and brows, and a projector base. ElevenLabs character timings (or browser word timings) drive the visemes. Expressions show interface state, not feelings. |
| ![Neural observatory](docs/img/observatory.png) | ![What was used for this answer](docs/img/context.png) |
| **Observatory**: a cluster per module and provider, trunks between modules that talk, dots in the event's category colour travelling in the observed direction, count growing with the log of the payload. Click any cluster for its events, tokens, latency and cost. | **Context**: everything NEXUS considered for an answer. Here a sensitive health item was withheld because no rule allows it; local-only items are withheld from every remote provider. |

**Regions tab**: every brain region with the NEXUS work mapped to it, its activity now and what last lit it. Pick one to hold it lit and dim the rest (shown as a selection, never as activity). **Read aloud** speaks each answer and brings the head into view so its lips move with the words. **Brain solidity** in Appearance sets how see-through the brain is.

![The Regions tab with the hippocampus selected on the brain](docs/img/regions.png)

Modes: Face, Head (transparent head with the brain inside), Brain, Split, Observatory, Cooperation, Diagnostic (section view, labels), Exploded, Knowledge graph, Immersive.

## Workspaces

| | |
|---|---|
| ![Profile record with source, permissions and history](docs/img/profile.png) | ![Database studio running SQL on an imported CSV](docs/img/database.png) |
| ![Model lab](docs/img/lab.png) | ![Privacy dashboard](docs/img/privacy.png) |

Command, Profile, Memory and documents, Research, Model lab, Agents, Database studio, Events and traces, Privacy, Settings. ![Phone layout](docs/img/mobile.png)

## Architecture

```mermaid
flowchart LR
  UI[Interface<br/>three.js, vanilla ES modules] -- REST + token --> API[FastAPI]
  API -- WebSocket: events + streamed text --> UI
  API --> ORCH[Orchestrator<br/>modes, budgets, retries, fallback]
  ORCH --> ROUTER[Router<br/>scored ranking]
  ORCH --> CTX[Context builder<br/>policy before every call]
  CTX --> IDX[(Hybrid index<br/>FTS5 + local embedding)]
  CTX --> DB[(SQLite<br/>profile, memory, documents, research,<br/>calls, context usage, events)]
  ORCH --> PROV[Provider adapters<br/>OpenAI, Anthropic, Gemini, Perplexity,<br/>OpenAI-compatible, Ollama, fixture]
  PROV -- HTTPS --> CLOUD((Provider APIs))
  ORCH --> BUS[Event bus] --> DB
  SECRETS[(OS keychain or<br/>encrypted file)] --> PROV
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The browser editions: [docs/WEB.md](docs/WEB.md). Why it is built this way: [docs/DECISIONS.md](docs/DECISIONS.md). Data protection: [docs/PRIVACY.md](docs/PRIVACY.md). A two-minute demo: [docs/DEMO.md](docs/DEMO.md).

## Is it real?

**79 tests**, all offline, plus a headless-Chrome run of the browser editions (boot, a chat, persistence across a reload, the claude.ai path with a stand-in for the page's Claude). Provider adapters are exercised against recorded wire formats (server-sent events with usage, thinking blocks, Gemini thought parts, Perplexity citations and reported cost, 401 and 429 errors, network failures), and the acceptance criteria from the specification are tests:

| Acceptance criterion | Test |
|---|---|
| Local-only attributes are excluded from remote requests | `test_privacy.py::test_local_only_attribute_never_reaches_a_remote_provider` reads the outgoing request body |
| Sensitive data needs explicit permission | `test_sensitive_needs_an_explicit_allow_for_that_provider` |
| Characteristic persists after restart; linked to a project; provenance | `test_profile.py` (restart, context links with foreign keys, version history) |
| Route a task; bounded collaboration | `test_orchestrator.py` (role-based routing with stored score table, fallback after retries, council makes exactly 7 calls, call cap blocks before spending) |
| Cancellation, limits, error recovery | cancel mid-stream, per-task budget block, non-retryable fallback |
| Live research with working sources | research run stores findings, fetches excerpts, cites them, records Perplexity's reported cost |
| Import CSV and multi-sheet Excel, parse PDFs, export | `test_documents.py` (SQL over imported tables, cached Excel values noted, scanned page reported unread) and the export zip |
| Approved workflow | agent plan waits for approval, then runs its steps |
| Backup and restore | encrypted backup, restore test, restore with a safety copy; a plain backup moves between copies (`test_editions.py`) |
| Keyless chatbots | a chat session answers through the relay with local-only items withheld at $0, routing uses chat sessions only when named or when nothing else is connected, a council mixes an API model and a chat, skipping does not retry, OpenRouter connects from a one-time code (`test_relay.py`) |
| Browser editions | the passphrase vault, a locked vault reported as locked, Claude through the page withholding local-only items at zero cost, and the in-process ASGI bridge serving the API and event socket (`test_editions.py`) |

What needs your keys to verify: live calls to each provider (and, in the browser, whether each provider accepts calls from web pages), ElevenLabs speech and transcription. Everything else runs here. Full register: [docs/STATUS.md](docs/STATUS.md) (42 implemented, 4 partial, 1 not configured (OCR), 5 planned: code sandbox, workflow builder and integrations, evaluation datasets, more file formats, external databases).

## Repository

```
nexus/              the package: server, orchestrator, routing and budgets, providers/, context and memory, profile,
                    documents, research, voice, events, ops (SQL console, backups, export, privacy), db and migrations,
                    browser.py (the WebAssembly bridge), launch.py (app window)
nexus/web/          the interface: js/scene.js (view), brain.js, face.js, network.js, graph3d.js, hud.js, command.js, voice.js,
                    runtime.js and worker.js (the browser backend), editions.js, ws/ (workspaces)
nexus/web/assets/   brain.bin (from MNI ICBM 152), face.bin (from MediaPipe), built by scripts/
scripts/            build_web.py (browser editions), build_brain_mesh.py, build_face_mesh.py
install.sh, .ps1    one-line installers with launchers
tests/              79 tests, recorded provider wire formats in conftest.py
docs/               ARCHITECTURE, WEB, DECISIONS, PRIVACY, DEMO, STATUS
third_party/        source face models and licence texts
```

## History and limits

NEXUS grew out of MNEMO, a small neural network that learned a user from scratch (still in this repository's history and in its own repo). The specification changed the premise: the intelligence already exists, so NEXUS stopped training anything and became the environment around pretrained models. MNEMO's extractor and local encoder carried over, and `nexus migrate-mnemo` (or Profile > Capture > Import) brings a MNEMO bot's beliefs into the review queue.

Limits: in the browser, a provider that does not accept calls from web pages cannot be used (NEXUS says so when you test it), research cannot read most source pages, and data lives in one browser until you move it; the claude.ai edition reaches only Claude. The candidate-fact extractor is rule-based (precise, not exhaustive); OCR, a code sandbox, the workflow builder and external database connectors are not built yet; Agent mode's steps are model calls without external tools; brain regions are a labelled visual metaphor for module activity, not a claim about how models compute. MIT licensed; third-party notices in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

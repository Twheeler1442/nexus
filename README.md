# NEXUS

**A personal intelligence environment that runs on your own computer.** Pretrained frontier models (GPT, Claude, Gemini, Perplexity and any OpenAI-compatible provider) supply the intelligence. NEXUS supplies the rest: one assistant identity across all of them, a profile of you in real tables you control, memory, documents, research with sources, routing, budgets, and a holographic command center that shows only what is actually happening.

![NEXUS answering a question: the routed call, the context packet and every execution stage on the right, the holographic head with its anatomical brain lighting where the work happens](docs/img/hero.png)

<p align="center"><img src="docs/img/trace.gif" width="604" alt="One request crossing the neural observatory: dots leave the orchestrator for the search index, profile and documents, then the model, and come back"></p>

> Screenshots use the labelled **test fixture**, which stands in for a model when no key is set. Everything around it (routing, retrieval, privacy checks, budgets, events, the visuals) ran for real; fixture answers say so and fixture dots are drawn hollow.

## Try it

```bash
pip install -e .                 # Python 3.10+; no GPU, no local models needed
python -m nexus serve --fixture --open    # runs end to end before you add any key
```

Then open the **Model lab**, paste a key for any provider, press **Test connection** (it lists the provider's models for free, or makes one tiny billed call for Perplexity), and turn the fixture off. Data lives in `~/.nexus`. Docker: `docker compose up` (published on 127.0.0.1 only; `docker compose exec nexus nexus token` prints the API token). `make test`, `make lint`, `make assets` (rebuild the meshes), `python -m nexus doctor`.

## What it does

| Area | What you get | How it is kept honest |
|---|---|---|
| **Models** | OpenAI, Anthropic, Gemini, Perplexity, OpenRouter, DeepSeek, Mistral, xAI, Ollama and any OpenAI-compatible endpoint, streamed through one adapter interface (plain HTTP, no vendor SDKs) | A provider shows "connected" only after a real test answered. Rejected parameters are dropped once and recorded |
| **Modes** | Instant, intelligent routing, manual, collaborative (plan, parallel subtasks, synthesis), council (independent answers, one critique round, synthesis that keeps disagreements), deep research, agent (plan, approval, steps), side-by-side compare | Every mode has a fixed call budget checked before any money is spent; no unbounded model-to-model loops |
| **Routing** | Each request is classified (code, web, review, documents, planning, long context, general) and every usable model scored on capability, measured reliability, cost, measured latency, the role you gave each provider and your own benchmark scores | The full score table is stored with the decision and shown in the Model lab preview |
| **Profile** | Characteristics, people, places, goals and projects in a normalized schema with sources, version history, sensitivity, local-only flags and per-provider permission rules; a review queue; a knowledge graph | Nothing said in chat becomes a fact until you confirm it. Sensitive topics are not captured unless you opt in. A contradiction never overwrites a confirmed fact |
| **Privacy** | Each call gets a minimal context packet; local-only items never reach a remote model, sensitive ones need an allow rule; "What was used for this answer?" lists everything considered, sent or withheld, and why | Enforced in code before the request is built; tests inspect the outgoing HTTP body to prove it |
| **Memory and documents** | Memories you ask for, PDF, Word, Excel (every sheet), CSV, JSON, HTML and text with page, sheet range or section locators; spreadsheets become SQL tables; hybrid keyword and local-embedding search | Scanned pages are reported unread (no OCR configured), Excel formulas are read as cached values and the note says so |
| **Research** | Perplexity finds sources, NEXUS stores each one and fetches a passage from the page itself (SSRF-guarded), then an analysis model answers with citations | Findings stay separate from model summaries; you verify, reject or add them to memory |
| **Costs** | Per-task, daily and monthly budgets, call caps and a concurrency limit | Calls are priced before they run; unknown prices are assumed high, not free; every cost says whether it was reported or estimated |
| **Interface** | Ten view modes, an inspector, trace replay, presets, voice with lip sync, reduced motion, a phone layout | Dots move only when an event reports a transfer; the legend states the scale and names the one decorative motion |

## The holographic command center

| | |
|---|---|
| ![Exploded anatomical brain with region labels](docs/img/exploded.png) | ![The face speaking](docs/img/face.png) |
| **Brain**: real cortical folds, cerebellum and brainstem extracted from the MNI ICBM 152 average-brain template; deep structures segmented from the same template inside anatomical boxes. Regions light only when an event maps to them (planning in prefrontal, memory in hippocampus, language in temporal, data in parietal). | **Face**: Google's MediaPipe canonical face, opened at the eyes and mouth, subdivided to 7,000 vertices, with morph targets for jaw, lips, smile, blinks and brows. ElevenLabs character timings (or browser word timings) drive the visemes. Expressions show interface state, not feelings. |
| ![Neural observatory](docs/img/observatory.png) | ![What was used for this answer](docs/img/context.png) |
| **Observatory**: a cluster per module and provider, trunks between modules that talk, dots in the event's category colour travelling in the observed direction, count growing with the log of the payload. Click any cluster for its events, tokens, latency and cost. | **Context**: everything NEXUS considered for an answer. Here a sensitive health item was withheld because no rule allows it; local-only items are withheld from every remote provider. |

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

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Why it is built this way: [docs/DECISIONS.md](docs/DECISIONS.md). Data protection: [docs/PRIVACY.md](docs/PRIVACY.md). A two-minute demo: [docs/DEMO.md](docs/DEMO.md).

## Is it real?

**64 tests**, all offline. Provider adapters are exercised against recorded wire formats (server-sent events with usage, thinking blocks, Gemini thought parts, Perplexity citations and reported cost, 401 and 429 errors, network failures), and the acceptance criteria from the specification are tests:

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
| Backup and restore | encrypted backup, restore test, restore with a safety copy |

What needs your keys to verify: live calls to each provider, ElevenLabs speech and transcription. Everything else runs here. Full register: [docs/STATUS.md](docs/STATUS.md) (35 implemented, 2 partial, 1 not configured (OCR), 5 planned: code sandbox, workflow builder and integrations, evaluation datasets, more file formats, external databases).

## Repository

```
nexus/              the package: server, orchestrator, routing and budgets, providers/, context and memory, profile,
                    documents, research, voice, events, ops (SQL console, backups, export, privacy), db and migrations
nexus/web/          the interface: js/scene.js (view), brain.js, face.js, network.js, graph3d.js, command.js, voice.js, ws/ (workspaces)
nexus/web/assets/   brain.bin (from MNI ICBM 152), face.bin (from MediaPipe), built by scripts/
tests/              64 tests, recorded provider wire formats in conftest.py
docs/               ARCHITECTURE, DECISIONS, PRIVACY, DEMO, STATUS
third_party/        source face models and licence texts
```

## History and limits

NEXUS grew out of MNEMO, a small neural network that learned a user from scratch (still in this repository's history and in its own repo). The specification changed the premise: the intelligence already exists, so NEXUS stopped training anything and became the environment around pretrained models. MNEMO's extractor and local encoder carried over, and `nexus migrate-mnemo` (or Profile > Capture > Import) brings a MNEMO bot's beliefs into the review queue.

Limits: the candidate-fact extractor is rule-based (precise, not exhaustive); OCR, a code sandbox, the workflow builder and external database connectors are not built yet; Agent mode's steps are model calls without external tools; brain regions are a labelled visual metaphor for module activity, not a claim about how models compute. MIT licensed; third-party notices in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

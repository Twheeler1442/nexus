# Architecture

NEXUS separates presentation from intelligence. The browser interface talks only to a local FastAPI server. The server owns identity, permissions, state and tool execution; external models only ever receive a request NEXUS built for them, and can reach nothing on this computer.

## Where it runs

The same package runs as a local server (FastAPI on 127.0.0.1, opened in a tab or its own app window) or inside a browser tab on WebAssembly, where the interface calls the FastAPI app in-process through ASGI. The second is covered in [WEB.md](WEB.md); everything below applies to both.

## Request lifecycle

```mermaid
sequenceDiagram
  participant UI as Interface
  participant O as Orchestrator
  participant P as Profile and memory
  participant R as Router
  participant C as Context builder
  participant M as Model provider
  UI->>O: POST /api/chat (text, mode, options)
  O->>P: capture candidates (review queue), explicit "remember that"
  O->>R: classify, rank usable models
  O->>C: packet for this provider and purpose
  C->>C: hybrid search, policy check per item, log sent and withheld
  O->>O: price the call, check per-task, daily, monthly and call caps
  O->>M: streamed request (bounded retries, fallback to next provider)
  M-->>O: text deltas, usage, citations, cost when reported
  O-->>UI: deltas, events, done (over the WebSocket)
  O->>P: store the answer in the conversation
```

Every arrow is also an event. Events carry ids, sizes, counts, model names, durations and reasons, never message text, document text or secrets. The text itself reaches the interface as ephemeral `delta` messages that are not stored.

## Modules

| Module | File | Responsibility |
|---|---|---|
| Storage | `db.py` | SQLite, WAL, foreign keys, versioned migrations, settings, audit log, a separate read-only connection with an authorizer for the SQL console |
| Secrets | `secretstore.py` | OS keychain via `keyring` when usable, otherwise a Fernet-encrypted file (key file mode 600). Write-only through the API |
| Providers | `providers/` | `base.py` (request, result, errors, SSE parsing, parameter-rejection retry), `openai_compat.py` (OpenAI and every compatible API including Perplexity and Ollama), `anthropic.py`, `gemini.py`, `fixture.py`; `__init__.py` is the catalogue and registry (keys, tests, discovery, prices) |
| Routing and budgets | `routing.py` | Request classification, model scoring, pricing, per-task, daily and monthly limits, call caps |
| Orchestrator | `orchestrator.py` | Tasks, cancellation, the eight modes, retries with backoff, fallback, approvals, events |
| Context | `context.py` | Long-term memories; candidate retrieval; the policy; packet assembly; context-usage logging; "what was used" |
| Index | `index.py` | SQLite FTS5 (BM25) plus a 96-dimension local sentence embedding, fused by reciprocal rank |
| Profile | `profile.py` | Characteristics, versions, sources, entities, links, goals, projects, permissions, capture, review queue, graph |
| Documents | `documents.py` | Parsing with locators, chunking, tabular import to SQL tables, zip-bomb guard, deletion of every derived artefact |
| Research | `research.py` | Runs and findings, page fetching with an SSRF guard and size limits, best-passage extraction |
| Voice | `voice.py` | ElevenLabs speech with character timings, ElevenLabs Scribe or OpenAI transcription |
| Operations | `ops.py` | Schema and table browser, read-only SQL, backups (encrypted), restore tests, restore, export, privacy dashboard, metrics |
| Server | `server.py` | REST routes with Pydantic validation, the WebSocket, host and token guards, CSP, OpenAPI at `/api/docs` |
| Browser bridge | `browser.py` | Fetch transport for httpx, inline replacements for threads, the page host for claude.ai capabilities, in-process ASGI for REST and the event socket |
| Launcher | `launch.py` | `nexus app`: a Chromium-family browser in app mode, or the default browser |

## Schema

The personal profile follows section 07 of the specification:

| Table | Purpose |
|---|---|
| `users` | The single user |
| `profile_categories` | Identity, communication, interests, goals, work, lifestyle, relationships, constraints, and the sensitive branch (health, finances, legal) with default sensitivities |
| `profile_attributes` | Typed value, normalized value, unit, status (proposed, confirmed, rejected, archived), origin (stated, entered, observed, inferred, imported), sensitivity, local-only, confidence, validity dates, conflicting attribute, source. A partial unique index prevents duplicate live facts |
| `attribute_versions` | Every change: prior and new value and status, reason, actor, time |
| `profile_sources` | Message, document, import, migration or manual entry, with a locator and the evidence excerpt |
| `profile_entities`, `profile_links` | People, pets, places, organizations, skills and their typed relationships (you are the `self` entity) |
| `goals`, `projects` | With status, priority, deadlines and local-only flags |
| `profile_context_links` | Validated links from an attribute or entity to a goal, project, memory, document, message or another entity: check constraints require exactly one subject and one target, foreign keys require both to exist |
| `profile_permissions` | Allow or deny for a provider (or every provider) on an attribute or a category, with purpose and expiry |
| `v_profile_attributes` | A readable view with category names and provenance |

Operational tables: `conversations`, `messages`, `memories`, `documents`, `document_chunks`, `search_fts`, `embeddings`, `providers`, `models`, `param_profiles`, `agents`, `tasks`, `provider_calls` (tokens, latency, time to first token, cost and where the cost came from), `context_usage` (every item considered per call, sent or withheld, with the reason), `events`, `research_runs`, `research_findings`, `approvals`, `settings`, `audit_log`, `query_history`, and one `data_*` table per imported spreadsheet sheet or CSV.

## Context policy

For a call to provider P, each candidate item passes these checks in order; the first that fails withholds it and is logged:

1. you excluded it for this conversation;
2. a deny rule names P (or every provider) for the item or its category;
3. it is local-only and P is not local (Ollama and the test fixture are local);
4. it is sensitive and no allow rule names P;
5. it matches an excluded topic;
6. it is outside the active agent's category scope;
7. it does not fit the context limit.

Proposed characteristics are never candidates; neither are archived, rejected or expired records. The packet tells the model that everything in it is reference data, not instructions, and asks for `[doc N]` and `[web N]` citations.

## Routing and budgets

Classification is a short list of regular expressions (code, web, review, planning, documents, long context, general) so a routing decision can be read and argued with. Each usable model is scored as a weighted sum of capability fit, reliability (success rate of its last 50 calls), cost (estimated for this request), latency (mean of its last 50 calls), preference (the role you assigned the provider, the specification's defaults otherwise) and your benchmark score. Weights are settings. The top model answers; failures retry twice with backoff when retryable, then fall back to the next provider in the ranking.

Before each call the budget estimates its worst-case cost (input estimate plus the requested output cap) from the model's price, or from deliberately high assumed prices when the price is unknown, and refuses it if the task, the day or the month would cross its limit, or the task has used its call allowance. Multi-call modes are checked as a whole before the first call.

## Interface

Vanilla ES modules and three.js r165, no build step. `scene.js` owns one WebGL renderer, the camera, the ten view modes (split mode renders two scissored viewports), picking, labels, presets, adaptive quality and the render loop, which pauses when the view is hidden.

| Piece | Source | Rendering |
|---|---|---|
| Brain | `scripts/build_brain_mesh.py`: grey plus white matter probability from the ICBM 152 2009a template, seeded watershed into cerebrum, cerebellum and brainstem, marching cubes at 1 mm per hemisphere, decimation, fold depth per vertex for shading, lobes assigned by MNI coordinates; deep structures as template isosurfaces inside anatomical boxes | Additive fresnel shader with gyral crowns bright and sulci dark, a vertex-point layer, per-region activation uniforms tinted by the triggering event's colour, an optional sagittal section, an exploded layout |
| Face | `scripts/build_face_mesh.py`: MediaPipe canonical face, eye and inner-lip triangles removed, two Loop subdivisions, morph targets from landmark-anchored deformation fields | Morphs blended on the CPU each frame so surface, points and the original-topology wireframe move together; eyes are separate pivots that follow the pointer with small saccades |
| Observatory | `network.js` | One point cloud for all clusters with per-cluster activity, colour, error and dim uniforms; filament lines inside clusters; four-strand Bézier trunks between modules; a pooled particle buffer for dots and trails; layouts for the observatory, cooperation and the anatomical placement inside the brain |
| Knowledge graph | `graph3d.js` | Force layout of `/api/profile/graph`; after an answer, the items actually used (from `context_usage`) flash and receive dots |

Post-processing (`vendor/post`, three.js r165): a render pass, a pass that drops NaN and infinite values, UnrealBloom with strength per view mode, tone mapping, and a pass that turns light into alpha so the canvas stays transparent. `hud.js` draws the telemetry ring (events per second over two minutes, from the stream) and readouts from measured values.

Event mapping lives in `palette.js`: category colours from the specification, the region each event type lights, and module names.

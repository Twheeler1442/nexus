"""The feature-status register the specification asks for (section 18): what is implemented, partial, not configured,
blocked or planned. Static entries describe the code; dynamic ones are computed from this installation."""

from __future__ import annotations

REGISTER = [
    # area, feature, status, note
    ("Foundation", "Local SQLite database, versioned migrations, foreign keys", "implemented", "nexus/db.py"),
    ("Foundation", "Secret storage outside the database", "implemented", "OS keychain when available, else Fernet-encrypted file; write-only API"),
    (
        "Foundation",
        "Provider adapters: OpenAI, Anthropic, Gemini, Perplexity, OpenRouter, DeepSeek, Mistral, xAI, Ollama, custom",
        "implemented",
        "Streaming, usage, model discovery, connection tests. Verified against recorded protocol fixtures in tests; live verification needs your keys",
    ),
    ("Foundation", "Event bus, WebSocket stream, persisted events, trace replay", "implemented", ""),
    ("Foundation", "Task manager with cancellation, bounded retries, fallback", "implemented", ""),
    ("Foundation", "Labelled test fixture provider", "implemented", "Off by default; every fixture event is flagged and drawn hollow"),
    ("Modes", "Instant, intelligent routing, manual", "implemented", "Routing decisions stored with their score tables"),
    ("Modes", "Collaborative (plan, parallel subtasks, synthesis)", "implemented", "At most six calls"),
    ("Modes", "Council (independent answers, one critique round, synthesis keeping disagreements)", "implemented", "Needs two providers"),
    ("Modes", "Debate (council plus a rebuttal round; synthesis says who changed their mind)", "implemented", "Seven calls with two models"),
    ("Modes", "Deep research with stored findings and fetched excerpts", "implemented", "Needs Perplexity; pages fetched with SSRF guard and size limits"),
    ("Modes", "Agent (plan, approval, sequential steps with checkpoints)", "partial", "Steps are model calls with retrieval; no external tools yet"),
    ("Model Lab", "Keys, tests, discovery, enable/disable, default model, prices", "implemented", ""),
    ("Model Lab", "Parameter profiles (save, duplicate, default)", "implemented", ""),
    ("Model Lab", "Side-by-side comparison with latency, tokens, cost, JSON validity", "implemented", ""),
    ("Model Lab", "Connection methods per AI: API key, your chat, OpenRouter sign-in, local", "implemented", "Prefer-free switch; chats can open in windows that keep their own sign-in"),
    ("Costs", "Intelligence tiers (local, light, advanced, frontier) in the routing score", "implemented", "From each model's fast/cheap label and list price; shown in every ranking"),
    ("Costs", "Falls back to free and local models when a dollar limit would be crossed", "implemented", "The per-task call cap is never dodged"),
    ("Costs", "Spend by model and tier, per task and per call, pace, monthly calculator", "implemented", "List prices checked 9 December 2026; your own prices always win"),
    ("Model Lab", "Custom evaluation datasets, rubrics, parameter sweeps", "planned", ""),
    ("Profile", "Normalized profile schema with sources, versions, permissions", "implemented", "Section 07 tables plus v_profile_attributes view"),
    ("Profile", "Consent-based capture, review queue, conflicts, excluded topics", "implemented", "Sensitive topics are not captured unless you opt in"),
    ("Profile", "Entities, links, goals, projects, context links", "implemented", ""),
    ("Profile", "Personal knowledge graph", "implemented", "2D graph in the Profile workspace and 3D graph mode in the command center"),
    ("Privacy", "Local-only and sensitive enforcement before every model call", "implemented", "Tested by inspecting outgoing request bodies"),
    ("Privacy", "What was used for this answer, transfer log, privacy dashboard", "implemented", ""),
    ("Privacy", "Memory-off and private sessions, per-message exclusions", "implemented", ""),
    ("Memory", "Long-term memories with hybrid keyword and local-embedding search", "implemented", ""),
    ("Documents", "PDF (text layer), DOCX, XLSX (cached values), CSV/TSV, JSON, HTML, text", "implemented", "Locators per chunk; tabular files become SQL tables"),
    ("Documents", "OCR for scanned PDFs and images", "not_configured", "Pages without text are reported unread"),
    ("Documents", "PPTX, Parquet, audio and video, archives", "planned", ""),
    (
        "Database Studio",
        "Schema browser, table browser, read-only SQL console, history, natural language to SQL",
        "implemented",
        "Writes happen through the typed editors, never through the console",
    ),
    ("Database Studio", "DuckDB, PostgreSQL and external connections", "planned", ""),
    ("Interface", "Anatomical brain from the MNI ICBM 152 template", "implemented", "Cortex, cerebellum and brainstem from template data; deep structures approximate"),
    ("Interface", "Holographic face from the MediaPipe canonical model with lip sync", "implemented", "Morph targets for jaw, lips, blink, brows"),
    ("Interface", "Neural observatory driven only by real events", "implemented", ""),
    ("Interface", "Modes: face, brain, head, split, observatory, cooperation, diagnostic, exploded, graph, immersive", "implemented", ""),
    ("Interface", "Inspector, filters, trace replay, presets, reduced motion", "implemented", ""),
    ("Interface", "Bloom, contour-line detail, projector base, high-detail brain (about 380,000 faces)", "implemented", "Bloom and detail follow the quality setting"),
    ("Interface", "Telemetry ring and readouts from measured events, real boot log", "implemented", "Ring ticks are events per second over two minutes"),
    ("Interface", "Regions tab: each region's work, live activity, and a held selection", "implemented", "Selection is labelled; it is not activity"),
    ("Interface", "Read aloud: the head speaks each answer with lip sync", "implemented", "Browser voice or ElevenLabs"),
    ("Models", "Model picker beside the mode, primary and secondary picks, a model per agent", "implemented", "Picks apply on top of the scores"),
    ("Profile", "Save this: explicit save requests write to the memory table and propose facts", "implemented", "nexus/capture.py"),
    ("Profile", "Learn about me: ask a connection what it knows, propose its facts", "implemented", "Only the question is sent"),
    ("Editions", "Local: Python server, `nexus app` window, one-line installers for macOS, Linux and Windows", "implemented", "install.sh, install.ps1"),
    ("Editions", "Browser: the same backend in a Web Worker on WebAssembly (Pyodide), data in IndexedDB", "implemented", "scripts/build_web.py, nexus/browser.py"),
    ("Editions", "claude.ai: Claude through the page, no API key, desktop install", "implemented", "Only Claude is reachable from inside claude.ai"),
    ("Editions", "Passphrase key vault in the browser editions", "implemented", "PBKDF2-SHA256 and Fernet; passphrase never stored"),
    ("Editions", "Provider calls straight from the browser", "partial", "Works for providers that accept calls from web pages; the rest are reported as blocked"),
    ("Editions", "Research page excerpts in the browser", "partial", "Most sites refuse to be read by other pages; excerpts work on the local edition"),
    ("Editions", "Move data between copies with plain backups", "implemented", "Download, bring in, restore test, restore"),
    ("Models", "Chat subscriptions without API keys (ChatGPT, Claude, Gemini, Perplexity, Grok, DeepSeek)", "implemented", "Relay: you paste; never scripted"),
    ("Models", "Connect with OpenRouter (sign-in instead of a pasted key)", "implemented", "Verified against its documented flow; needs your account to try live"),
    ("Voice", "ElevenLabs speech with character-timed lip sync", "implemented", "Needs an ElevenLabs key and voice"),
    ("Voice", "Transcription by ElevenLabs Scribe or OpenAI; browser fallback", "implemented", ""),
    ("Voice", "Hands-free listening with voice activity detection and barge-in", "partial", "Energy-based detection in the browser"),
    ("Operations", "Budgets per task, day and month; call caps; concurrency limit", "implemented", ""),
    ("Operations", "Encrypted backups, restore test, restore; full export", "implemented", ""),
    ("Operations", "Local CPU, memory, disk and network metrics", "implemented", "Needs psutil; GPU is not visible to the server"),
    ("Migration", "Import a MNEMO bot into the review queue", "implemented", ""),
    ("Automation", "Code sandbox (Python, R, SQL), notebooks", "planned", ""),
    ("Automation", "Workflow builder, schedules, integration hub, plugins", "planned", ""),
    ("Deployment", "Local web server, Docker Compose", "implemented", "Tauri desktop wrapper planned"),
]


def register(providers: list[dict] | None = None) -> list[dict]:
    out = [{"area": a, "feature": f, "status": s, "note": n} for a, f, s, n in REGISTER]
    for p in providers or []:
        if not p.get("chat") and p["provider_id"] != "elevenlabs":
            continue
        if p["provider_id"] == "fixture":
            continue
        if p["status"] == "connected":
            st, note = "implemented", "connected and tested on this machine"
        elif p.get("needs_key") and not p.get("has_key"):
            st, note = "not_configured", "add a key in the Model Lab"
        elif p["status"] == "error":
            st, note = "blocked", (p.get("last_error") or "")[:120]
        else:
            st, note = "not_configured", "not tested yet"
        out.append({"area": "Connections", "feature": p["label"], "status": st, "note": note})
    return out

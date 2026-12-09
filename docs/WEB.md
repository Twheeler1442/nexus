# The browser editions

NEXUS runs in three places from one codebase. This document covers the two that run in a browser tab: the **web edition** (any static host; GitHub Pages builds it from this repository) and the **claude.ai edition** (an artifact that answers with Claude through the page).

## How the backend runs in a tab

```mermaid
flowchart LR
  subgraph Tab
    UI[Interface<br/>same files as local] -- fetch shim --> RT[runtime.js]
    UI -- WebSocket shim --> RT
    RT <-- postMessage --> W
    subgraph W[Web Worker]
      PY[CPython 3.14 on WebAssembly<br/>Pyodide 314.0.8]
      PY --> APP[nexus.server FastAPI app<br/>called in-process through ASGI]
      APP --> DB[(SQLite in the worker's filesystem)]
    end
    DB <-- syncfs every 1.2 s and on hide --> IDB[(IndexedDB)]
  end
  APP -- httpx over fetch --> P((Provider APIs))
  RT -- claude.ai only --> C((Claude via the page's sample capability))
```

1. `runtime.js` starts `worker.js` as a module worker. The worker loads Pyodide, then the compiled packages NEXUS needs (numpy, pydantic, cryptography, lxml, FastAPI and their dependencies).
2. It fetches `py/nexus-py.json`, a bundle of NEXUS's own modules plus its pure-Python dependencies (pypdf, openpyxl, python-docx, python-multipart), and the word vectors as raw arrays, and writes them into the worker's virtual filesystem. No archives are served, so hosts that refuse archives accept the folder.
3. It mounts `/nexus` on IndexedDB (Emscripten's IDBFS), restores the last session, and constructs `nexus.browser.Bridge`, which builds the ordinary `Nexus` object and FastAPI app.
4. `api.js` sends every REST call through `bridgeFetch`: the request becomes an ASGI `http` scope and goes straight into the FastAPI app; the response comes back as a real `Response`. The live event stream is an ASGI `websocket` scope behind `BridgeSocket`, which looks like a WebSocket to the rest of the interface. Uploads are encoded with the browser's own multipart encoder, so FastAPI parses them exactly as it would from the network.
5. After every write the worker marks the filesystem dirty and syncs it to IndexedDB within 1.2 seconds, and immediately when the tab is hidden or closed. The page asks the browser to keep the storage persistent.

What changes inside Python, all in `nexus/browser.py` and a few guarded lines elsewhere:

| Concern | Local | Browser |
|---|---|---|
| HTTP to providers | httpx over sockets | httpx with `FetchTransport`: the browser's `fetch`, streamed chunk by chunk with the read timeout per chunk; a request the browser refuses (CORS, mixed content, offline) fails as `blocked` with a sentence that says what to do |
| Threads | `asyncio.to_thread` for heavy work | WebAssembly has no threads: those calls run inline in the worker, which is already off the interface thread |
| Keys | OS keychain or encrypted file | Passphrase vault (below) |
| SQLite journal | WAL | Rollback journal, so the files synced to IndexedDB are always a complete database |
| Static files | Served by FastAPI | Served by the host; the app skips its static mount |
| Anthropic | Normal headers | Adds `anthropic-dangerous-direct-browser-access: true`, which Anthropic requires for calls from a page |

## The key vault

Browser storage is readable by any script on the same origin, so keys are never written in a usable form. Until you set a passphrase, keys live in the worker's memory and vanish with the tab. Setting one derives a Fernet key with PBKDF2-SHA256 (210,000 rounds, random salt) and stores only the salt, the round count, a check token and the names of the stored keys. A new tab starts locked: providers show "Key saved (vault locked)" and their calls fail with "the key vault is locked" until you unlock it in the Model lab. Backups and exports never contain keys.

## Which providers work from a page

A browser only lets a page read another site's response when that site allows it (CORS). NEXUS does not guess: **Test connection** makes the real request, and a provider that refuses is shown as blocked with the reason. Use it from the local edition, or reach the same model through OpenRouter. Ollama works from a page only if you start it with `OLLAMA_ORIGINS` set to the site's origin. Research's page excerpts mostly fail in the browser for the same reason; the findings, citations and the analysis still work.

## The claude.ai edition

Built with `python scripts/build_web.py --edition claude`. claude.ai pages may not call other hosts, so the OpenAI, Gemini and other adapters cannot work there; instead the page declares the `sample` capability and NEXUS gets a provider, **Claude (through claude.ai)**, with three models mapped to the capability's quick, default and complex tiers.

* The Python provider (`providers/claude_page.py`) asks the worker, which asks the page, which calls `sample` and streams the text back. Cancelling a task aborts the call.
* The capability has no system role, so the context packet goes at the top of the first user turn inside `<nexus_instructions>`. Local-only items are still withheld: the provider is not local (the text goes to Anthropic).
* Costs are recorded as $0 with the source "none" (the viewer's Claude plan pays, not a per-token bill), and token counts are labelled estimated, because the capability reports none.
* It has no web search, so deep research says it needs a search provider instead of pretending.
* `downloads` saves exports and backups (a page may not start a download by itself), and `desktop` offers to install the artifact as a desktop app from the Claude desktop app.

## Building and hosting

```bash
python scripts/build_web.py                          # dist/web, Pyodide from its CDN
python scripts/build_web.py --fetch-pyodide          # dist/web with Pyodide self-hosted (about 45 MB, cached after the first visit)
python scripts/build_web.py --edition claude         # dist/claude for the artifact
make web                                             # self-hosted build served on http://127.0.0.1:8080
```

`.github/workflows/pages.yml` builds the self-hosted web edition and deploys it to GitHub Pages on every push to `main` (turn Pages on with "GitHub Actions" as the source). The web edition carries a Content-Security-Policy that allows scripts only from itself, WebAssembly compilation, and connections to HTTPS providers and localhost.

## Moving between copies

The three editions share one database schema. Privacy > Backups > "Back up now" with Encrypt off writes a plain backup; **Download** saves it; on the other copy, **Bring in a backup** stores it under a new name and runs the restore test; **Restore** replaces the current data after writing a safety backup. Keys never move.

## Limits

* First visit downloads about 45 MB (the Python runtime and packages); later visits load from the browser cache in a few seconds.
* Data lives in one browser profile until you move it. Clearing site data deletes it; the page asks for persistent storage, which browsers grant to installed or frequently used sites.
* Heavy work (indexing a large PDF) runs in the worker, so the interface stays responsive, but it is slower than native Python.
* `psutil` system metrics, the OS keychain, Ollama without `OLLAMA_ORIGINS`, and source-page excerpts are local-only features.

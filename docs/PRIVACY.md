# Privacy, security and cost

## What stays on this computer

Everything NEXUS knows lives in one folder (default `~/.nexus`): the SQLite database, original documents, encrypted backups, the API token and, when no OS keychain is available, the encrypted secret file and its key. Nothing is synchronised anywhere.

## The browser editions

In the web and claude.ai editions the backend runs in your tab. There is no NEXUS server: the site only serves static files, and nothing you enter is sent to it. Your data is in that browser's IndexedDB for that site; keys are in memory until you set a vault passphrase, then encrypted with a key derived from it (details in [WEB.md](WEB.md)). Model calls go straight from the tab to each provider; in the claude.ai edition they go to Claude through the page. The same context policy runs before every call, so local-only items never leave the tab and sensitive ones need an allow rule.

## What leaves it, and when

Only model and service calls you configured, and only when a request needs them:

| Destination | What is sent | When |
|---|---|---|
| The chosen model provider | Your message, recent turns of the conversation, the assistant identity, and the context packet that passed the policy | Each model call |
| Perplexity (research mode) | The research question only, with no profile or memory | Research runs |
| Source web pages | A plain GET from NEXUS, no cookies, public addresses only | Fetching excerpts for findings |
| ElevenLabs or OpenAI | Answer text to speak, or your recorded audio | Only if you choose those engines |
| Browser recognition (Chrome) | Your audio, to Google's speech service | Only if you leave transcription on "Browser"; Settings says so |

The privacy dashboard lists every call with its destination, size, how many of your items were sent and how many were withheld.

## Controls, enforced in code

* **Local-only** on a characteristic, entity, goal, project, memory or document: never placed in a request to a remote provider. Local providers (Ollama, the test fixture) may use it.
* **Sensitive**: withheld from every provider unless an allow rule names that provider for the item or its category. Health, finance, legal, belief and identity topics are classified sensitive automatically and are not even captured unless you opt in.
* **Deny rules** override everything else.
* **Excluded topics**: never captured and never sent.
* **Per-message exclusions** from the "What was used?" panel.
* **Memory off** (globally or per message) and **private sessions** (nothing stored, nothing captured).
* **Proposed** characteristics are never sent as facts.

Each decision is written to `context_usage` with its reason. Tests check the outgoing HTTP body, not just the decision.

## Deletion

Deleting a characteristic removes the row, its version history, permissions, context links and index entries, and leaves an audit line with its id, category and key but not its value. Deleting a document removes the original file, its parts, their index entries and any SQL tables made from it. Deleting a memory or research run removes their index entries. "Delete everything personal" in the privacy workspace clears every personal table, the files folder and the indexes. Context-usage records keep only ids, which then resolve to nothing.

## Security

* The server binds to 127.0.0.1 by default. Every `/api` route requires the token; the page receives it only when the request comes from loopback. The `Host` header must name this machine (blocks DNS rebinding), WebSocket origins must match, there is no CORS, and pages carry a strict Content-Security-Policy.
* Keys go to the OS keychain or a Fernet-encrypted file, never the database, logs, events or exports. The API can set, test and remove a key and show its last four characters, never return it. Provider error messages are scrubbed of anything key-shaped.
* Web content is untrusted: pages are fetched only from public addresses (private, loopback and link-local ranges are refused after DNS resolution), capped in size and time, never executed, and wrapped as data in prompts.
* Uploads are size-capped; Office files are checked for zip bombs; archives are refused; SQL files are never executed.
* The SQL console is read-only at the database level.
* Backups can be encrypted with a key held in the secret store; a restore test decrypts to a temporary file and runs SQLite's integrity and foreign-key checks without touching live data; a restore writes a safety backup first.

## Cost

Every model call is priced before it runs: estimated input tokens plus the requested output cap, at the model's price, or at assumed high prices when the price is unknown. The call is refused if it would cross the per-task, daily or monthly budget or the per-task call cap; multi-call modes are checked as a whole first. Afterwards the cost is recorded from the provider's token counts, or from the provider's own cost figure when it reports one, and labelled with its source. ElevenLabs bills in subscription credits, so speech calls record characters and no dollar figure.

## Failure modes

| Failure | Behaviour |
|---|---|
| Provider down or rate-limited | Two retries with backoff, then the next provider in the ranking; every step is an event |
| Invalid key | No retry; the next provider; the Model lab shows the error |
| Budget reached | The call is refused before it is made; the task is marked blocked with the reason |
| No model connected | A clear message pointing to the Model lab |
| Research without a search provider | Refused with an explanation, never simulated |
| Scanned PDF | Readable pages are indexed, the rest reported by page number |
| WebSocket drops | The interface reconnects with backoff; stored traces can be replayed |
| Server restarts during an agent approval | The approval survives and the plan is rebuilt from the task record |

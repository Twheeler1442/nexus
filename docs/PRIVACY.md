# Privacy, security, cost and failure analysis

MNEMO is built to know a lot about one person. That makes where the data lives, who can reach it and how it is removed the first design question, not the last.

## Where your data lives

| Data | Location | Leaves the machine? |
|---|---|---|
| Every message and reply, embeddings, beliefs and their history | `~/.mnemo/mnemo.sqlite` (or `MNEMO_DATA`) | No |
| Network weights, replay buffers, vocabulary | `~/.mnemo/learners.pt` | No |
| Your message plus a compact context (beliefs, a few recalled memories, style fingerprint) | Sent to the Anthropic API | **Only if `ANTHROPIC_API_KEY` is set.** Without a key there are no network calls at all; the UI header says "Runs on this machine" |

The word vectors, three.js and the font are vendored, so the interface makes no third-party requests either.

## Removing things

* **Forget a topic:** say "forget about X", use the Forget box, or `python -m mnemo forget "X"`. Beliefs about X are erased (their history too), every message that mentions X is blanked, and **every network is rebuilt from the remaining history**. This is exact unlearning: no weight was ever trained on X after the call returns. Tested in `tests/test_mind.py::test_forget_is_exact_unlearning`.
* **Retract a wrong belief:** "I never said I like X" retracts it and drops its examples from replay.
* **Start over:** the "Start over" button (two clicks) or delete the data folder.

Exact unlearning costs one replay of the history: a few seconds at a few hundred messages, roughly linear after that. At tens of thousands of messages it would need either periodic checkpoints (retrain from the last checkpoint that predates X) or approximate unlearning with a documented error bound.

## Who can reach it

* The server binds to `127.0.0.1` by default.
* Listening on any other address **requires `MNEMO_TOKEN`**; `serve` refuses to start without it. With a token, every `/api/*` call must send `Authorization: Bearer <token>` (constant-time comparison); the server prints a link that hands the token to the page once, which keeps it in session storage for that tab only. Tested in `tests/test_server.py::test_token_guards_the_api`.
* Inputs are validated with Pydantic: messages 1 to 2,000 characters, forget phrases 2 to 200, ratings in {-1, 0, 1}. Malformed requests get 422, unknown reply ids get 404.
* One lock serializes access to the mind, so concurrent requests cannot interleave writes.
* The SQLite file is not encrypted at rest. Use full-disk encryption, or put `MNEMO_DATA` on an encrypted volume.

## Claude: cost controls and containment

| Control | Default |
|---|---|
| Off unless a key is set | No key, no calls |
| Calls per message | At most 2 (extraction, candidate replies) |
| Hard cap per rolling hour | `MNEMO_MAX_CALLS_PER_HOUR=120`; past it MNEMO falls back to its offline extractor and responder silently |
| Model | `MNEMO_MODEL`, default `claude-sonnet-5-5` |
| Usage | Calls, input and output tokens and errors are counted and shown in the state API |
| Failure | Any API error, timeout or malformed JSON falls back to the offline path; the user always gets a reply |

Claude's output is treated as untrusted input: extraction must parse as the expected JSON and is merged with the rule extractor's facts, and candidate replies pass the same self-check against active beliefs as offline ones before MNEMO's reward model ranks them. Claude never writes to memory directly.

## Failure analysis

What goes wrong today, how often it matters, and what limits the damage.

| Failure | Example | Effect | Mitigation now | Fix later |
|---|---|---|---|---|
| Sarcasm read literally | "oh great, another meeting. I just love meetings" becomes *likes meetings* | A wrong belief | Shown in the profile, one tap to correct; a later "I hate meetings" contests it | Claude extraction (on with a key); a sarcasm cue model |
| Missed phrasings | "not a fan of mondays" (no subject), "my boss is awful" | Nothing learned from that message | No harm, just slower learning | Claude extraction; more patterns from real logs |
| Someone else's taste | "my sister loves jazz" | Correctly ignored by the rules, so nothing is learned about the sister either | n/a | Per-person facts |
| Taste generalization is coarse | Similar-sounding things predicted alike | Near-chance on a few people (one held-out persona scored 0.43 AUC) | Predictions are shown as guesses with probabilities, never written as beliefs | A better encoder; more rated items |
| Template replies | Offline replies read as canned after a while | Weaker experience without a key | Reward model learns which template style you like | Claude candidates (on with a key) |
| Topic merge errors | Two related topics fuse at sleep | A coarser rhythm forecast | Merge threshold 0.8 cosine | Hierarchical topics |
| Growth that does not pay | A spawned expert that the gate rarely uses | Extra parameters, no gain | Function-preserving growth, so no harm at birth; caps on experts and parameters | Pruning experts with low gate mass at sleep |
| Simulated evaluation | All numbers come from simulated people | Real language is messier, so real extraction recall will be lower | Stated next to every number | A consented real-user study |

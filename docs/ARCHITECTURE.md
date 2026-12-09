# Architecture

MNEMO is one Python process: a FastAPI server, a SQLite file and four small PyTorch networks that train online on every message. Nothing leaves the machine unless you set `ANTHROPIC_API_KEY`.

```mermaid
flowchart LR
    U([You]) -->|message| P[Perceive<br/>rule extractor + optional Claude]
    P --> R[Remember<br/>episode in SQLite, topic by online clustering]
    R --> V[Revise<br/>belief revision: new, reinforce,<br/>supersede, contest, retract]
    V -->|corrections relabel replay| L
    R --> L[Learn<br/>4 growing networks, test then train]
    L --> C[Recall<br/>learned memory ranker]
    C --> A[Anticipate<br/>topic and intent forecast]
    A --> G[Respond<br/>3 candidate replies]
    G --> K[Verify<br/>self-check against beliefs]
    K --> H[Choose<br/>personal reward model + exploration]
    H -->|reply| U
    U -.->|thumbs up or down| H
    S[(Sleep every 40 messages<br/>rehearse, EWC anchor, recalibrate,<br/>merge topics and beliefs, decay)] -.-> L
    S -.-> V
```

The interface draws exactly this loop: the eight stages orbit the face and light up in order for each message, using the trace the server returns.

## The learners

| Learner | Predicts | Input | Network | Fast partner |
|---|---|---|---|---|
| Preferences | P(you like X), for things you never mentioned | 96-d phrase embedding | Growing mixture of experts, 1 output | Episodic kNN over every item you rated; trust between the two learned per person with Hedge |
| Habits | Intent of your next message (vent, joy, dislike, share, ask, chat) | Time of day and week, last intent, last topic centroid, recent context | Growing MoE plus a wide linear path over the rhythm features | Smoothed counts by 3-hour block, weekend and last intent |
| Reply taste | P(you approve of a reply) | 16 content dims of the reply, 11 style features, length, question, memory use | Growing MoE plus wide path | none |
| Voice | Your next word | Your token history | GRU language model, tied embeddings, vocabulary grows with yours | none |

Plus a **topic former** (DP-means online clustering with common-component removal) and a **memory ranker** (logistic regression over 7 retrieval features, updated only when a reply leaned on a memory and you rated it).

## How a network grows

`mnemo/growth.py`, class `GrowingMoE` and `OnlineLearner`.

* **Prequential**: every example is predicted before it is learned. The pre-update loss is the honest learning curve the interface plots.
* **Neurogenesis (spawn)**: each expert keeps 16 prototypes of the inputs it owns (online k-means). An input is *unfamiliar* when its distance to the nearest prototype is more than 1 standard deviation above the running mean, and *surprising* when its loss is above 1.5 times the running mean. Four unfamiliar and surprising inputs inside a 40-example window spawn a new expert: a clone of the nearest expert with its gate mass split, so the network computes the same function at birth (tested in `tests/test_growth.py`), then nudged toward the new inputs, which become its first prototypes.
* **Widening**: when the loss plateaus for 60 examples above 0.35, the busiest expert widens by 1.5x with Net2WiderNet, which also preserves the function exactly (tested).
* **Forgetting control**: reservoir replay of 1,500 examples mixed into every step, plus elastic weight consolidation (diagonal Fisher, lambda 10) anchored at each sleep.
* **Drift**: a Page-Hinkley test on the loss stream triples the learning rate for 25 steps when you change.
* **Calibration**: temperature is refit at each sleep on out-of-sample prequential logits.
* **Caps**: 12 experts, 128 units per expert, 250k parameters per learner.

## Memory and self-correction

`mnemo/memory.py`. Three tables: episodes (every message, with embedding), facts (beliefs with confidence, status and a history of every change), replies (what was said, with the features the reward model scored and the memories it used).

| You say | Belief action | What reaches the networks |
|---|---|---|
| Something new | `new` | One training example |
| The same again | `reinforce`, confidence up | Another example |
| "actually I don't like X anymore" | `supersede` the old belief | Every replayed example about X is relabelled and upweighted 3x, and the episodic store flips |
| A weaker contradiction | `contest` both | Nothing overwritten until you clarify |
| "I never said I like X" | `retract` | Examples about X dropped from replay |
| "no, that's wrong" after a reply | the reply gets -1, the beliefs it used are penalized | Reward model and memory ranker learn from it |
| "forget X" | facts and every message mentioning X erased | Every network is rebuilt from what remains: exact unlearning, no trace of X in any weight |

A **self-check** blocks any candidate reply that asserts a preference contradicting an active belief, before the reward model sees it.

## Replies

With no API key, `OfflineResponder` writes three candidates (short, medium, ending in a question) from acknowledgements of belief changes, answers to memory questions, recall callbacks and the forecast. With a key, Claude writes three candidates from a compact context (beliefs, recalled memories, style fingerprint, forecast). Either way, MNEMO's own reward model picks one, with 15% exploration so it keeps learning.

## Files

```
mnemo/
  text.py        encoder (frozen 96-d word vectors, SIF weights, char n-grams for unknown words), style features
  growth.py      GrowingMoE, OnlineLearner, replay, EWC, Page-Hinkley
  learners.py    preference, habit and reward learners, topic former
  stylelm.py     the voice model
  extract.py     rule extractor
  memory.py      SQLite memory, belief revision, learned ranker, forgetting
  responder.py   offline replies, self-check
  llm.py         optional Claude layer with an hourly call cap
  mind.py        the loop above, sleep, forgetting, snapshot for the UI
  server.py      FastAPI
  raising.py     stages, knowledge graph, guess game, importer (v2)
  web/           the interface and the browser brain (three.js hologram, no build step)
  sim.py         simulated people for the demo and the evaluation
eval/            run_eval.py, figures.py
tests/           41 tests
```

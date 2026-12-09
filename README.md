# MNEMO

**A personal neural network that grows as you use it.** It learns your tastes, habits, stressors, people and the way you write from ordinary conversation; keeps a memory whose beliefs revise themselves; corrects itself when you correct it; forgets exactly when you ask; and shows every step of its thinking on a holographic face. It runs on a laptop CPU, offline by default.

![MNEMO after a change of mind: hockey moved to "can't stand", the correction logged, the networks and their experts on the right](docs/img/hero.png)

<p align="center"><img src="docs/img/trace.gif" width="520" alt="One message travelling through the eight stages around the face"></p>

## Raise your own (v2)

Every bot starts as a **Hatchling** that knows nothing about you and grows through Kid, Teen and Adult to **Sage** as you talk, rate replies and play its guessing game. Each stage unlocks real skills (recall, taste guesses, sentence completion, its own reply choice), gated on what it has actually learned, not on time.

![The face growing from Hatchling to Adult](docs/img/growth.png)

* **No install:** the whole brain also runs in the browser (`mnemo/web`, about 1,450 lines of dependency-free JavaScript that ports the Python design: growing mixture of experts with replay and EWC, Hedge between kNN and the network, belief revision, the graph). Open the hosted page, or publish your own copy with GitHub Pages (`.github/workflows/pages.yml`; Settings > Pages > Source: GitHub Actions).
* **Where your data lives:** every message, belief, person, node, link, rating and guess is a row in real tables you can browse inside the app (Tables, Mind map). On claude.ai the tables live in the page's private per-person database; on GitHub Pages they live in IndexedDB in your browser; the Python app keeps them in SQLite under `~/.mnemo`. Download your whole brain as JSON at any time and load it anywhere.
* **It does not slow down as it grows:** saves write only the records that changed (about 3 KB per message, flat), recall uses an inverted word index over a contiguous embedding matrix, and each network is capped. One bot run to 2,000 messages settles at about 14 ms per message once the networks hit their cap ([reports/browser_brain.json](reports/browser_brain.json)).
* **Other chatbots can teach it:** the Import tab gives you a prompt to paste into ChatGPT, Gemini or any assistant that knows you. Paste the answer back, tick the facts you agree with, and each one is stored with its source so you can see what came from where.

The browser brain is checked in CI on six held-out simulated people: taste AUC 0.777 (kNN 0.763, network alone 0.719), every belief correct after opinion flips, 69 of 69 memory questions answered.

## Try it

```bash
pip install -e .             # Python 3.10+, CPU PyTorch is enough
python -m mnemo demo --open  # teaches it 30 days of a simulated person (under a minute), then opens the interface
```

Your own mind, stored in `~/.mnemo`: `python -m mnemo serve --open`. Terminal only: `python -m mnemo chat`. Optional Claude replies: copy `.env.example` to `.env` and set `ANTHROPIC_API_KEY`. Docker, Make targets and the 90-second demo script are in [docs/DEMO.md](docs/DEMO.md).

## What it does

| You | MNEMO | How |
|---|---|---|
| Talk about your day | Learns what you love, can't stand, what wears on you, who matters, where you live and work | Rule extractor (plus Claude if a key is set) feeding a SQLite belief store |
| Mention something new | Predicts whether you'll like things you never mentioned | Two systems: episodic kNN and a growing mixture-of-experts network, trusted per person by track record (Hedge) |
| Keep using it | Grows: spawns experts for unfamiliar inputs, widens layers that plateau, grows its vocabulary | Function-preserving neurogenesis and Net2WiderNet; replay plus EWC against forgetting |
| Message at your usual times | Anticipates what kind of message is next (vent, joy, ask...) and your usual topics | Wide-and-deep habit network plus smoothed rhythm counts; online topic clustering |
| Type | Suggests the rest of your sentence in your own words | A GRU language model of how you write |
| Rate replies | Learns how you like to be answered | A personal reward model reranks candidate replies, with exploration |
| Say "actually I don't like X anymore" | Supersedes the belief and relabels every training example about X | Belief revision with history; replay relabelling |
| Say "no, that's wrong" | Penalizes the beliefs that led there; the reward model learns from it | Feedback on the reply's own record |
| Say "forget X" | Erases it and rebuilds every network without it | Exact unlearning by replay of what remains |

Architecture and the growth rules: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Does it work?

Scored against 12 held-out simulated people with hidden ground truth (60 days, about 360 messages each), run once after the code was frozen. Intervals are 95% bootstrap over people. Full method, every configuration and the raw JSON: [docs/EVALUATION.md](docs/EVALUATION.md).

| What | MNEMO | Best simple baseline |
|---|---|---|
| Next word, top 5, on fresh messages | **0.755** [0.715, 0.794] | 0.637, population model trained on other people |
| Reply taste, pairwise accuracy | **0.677** [0.582, 0.759] | 0.5, chance |
| Right memory in the top 3 | **0.982** [0.952, 1.000] | 0.875, the same ranker without learning; keyword overlap scores 1.000 on these templated questions |
| Taste in things never mentioned, AUC | 0.772 [0.686, 0.850] | 0.777, kNN on the same embeddings (tie) |
| Next message intent | 0.496 [0.452, 0.539] | 0.483, hour of day (tie); 0.407 Markov |
| Beliefs correct after opinion flips | 100% | |
| Stressors found | 36 of 36 | |
| Memory questions answered | 137 of 137 | |
| P(like) for something you turned against | 0.71 before, 0.38 ten messages after (24 flips) | |

![Learning curve](docs/figures/learning_curve.png)

**What the ablations show.** Replay and EWC carry the habit model (intent accuracy falls 5.5 points without them). The learned memory ranker adds 11 points of recall. **Growth does not pay on these simulated people**: it fires where it should (new experts appear when people open new areas of life) and does no harm, but adds 21% parameters for no measurable accuracy, at 60 days and at 180. The networks here are data-limited, not capacity-limited. Making growth earn its keep (keep a new expert only if it lowers loss on its region; prune idle experts at sleep) is the next step.

**What did not work, and what changed because of it** (all in [docs/DECISIONS.md](docs/DECISIONS.md)): a spawn trigger that never fired, a taste network that lost to kNN until it learned when to defer to its episodic memory, a habit model that lost to "same as last time" until it predicted intent instead of topic, and a recall ranker that learned to like its own picks until credit went to the memory actually used.

## Privacy, security and cost

Everything stays in one folder on your machine; with no API key there are no network calls at all. Forgetting is exact. Listening beyond localhost requires a token. Claude calls are capped per hour and fall back to the offline path on any error. Details and a failure analysis: [docs/PRIVACY.md](docs/PRIVACY.md).

## Repository

```
mnemo/      the system: encoder, growing networks, learners, memory, extractor, responder, mind, raising (stages,
            graph, guess game, importer), server
mnemo/web/  the interface and the browser brain (brain.js, store.js, face.js), with node tests
eval/       run_eval.py (personas x configurations), figures.py
tests/      49 Python tests: function-preserving growth, replay, EWC, extraction, belief revision, retrieval,
            exact forgetting, persistence, stages, graph, importer, API and token guard, self-check, offline mode
reports/    eval.json and runs.json from the final run; long_horizon/; reports_v1/ is the first held-out run
docs/       ARCHITECTURE, DECISIONS, EVALUATION, PRIVACY, DEMO, figures
```

`make test`, `make eval`, `make figures`. CI runs lint, the Python tests and a small evaluation, plus the browser brain's 10 node tests and its six-person learning check, on every push. The evaluation above runs with stages off (`MindConfig(stages=False)`), so v2 reproduces the v1 numbers exactly.

![Mobile](docs/img/mobile.png)

## Limits

Evaluated on simulated people, whose templated language flatters the rule extractor; real-user numbers will be lower. Offline replies are templates (Claude writes them when a key is set; MNEMO still chooses). Models are CPU-sized by design. MIT licensed; third-party notices in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

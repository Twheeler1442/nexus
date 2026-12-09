# Decision log

Each entry: what was decided, what else was on the table, and the evidence. "Dev personas" are simulator seeds 0-15, used while building. Every number in the README comes from fresh seeds 1000+ that were never used for tuning.

### 1. Small online networks on CPU, not a fine-tuned LLM
**Options:** fine-tune or LoRA an LLM on the user's messages; retrieval over an LLM only; small task networks that train on every message.
**Chosen:** small networks (about 200k parameters in total after 60 days) that update in milliseconds on a laptop CPU.
**Why:** "learns as you use it" has to mean the weights change on every message, on the user's machine, with an honest learning curve. LLM fine-tuning is batch, costly and opaque, and cannot unlearn exactly. Language quality is delegated to Claude when a key is present, while MNEMO's own networks still decide which reply you get.

### 2. Frozen word vectors as the encoder
**Options:** a sentence-transformer (about 90 MB plus a model download), training embeddings from scratch, frozen word vectors.
**Chosen:** 96-d PCA of spaCy's CC0 vectors, 15.8k words, 2.5 MB, SIF weighting, hashed character n-grams for unknown words.
**Why:** installs with no download, encodes in microseconds, and keeps the learning in the parts that are supposed to learn. Cost: phrase meaning is coarse (see 6).

### 3. Growth by spawning and widening, with function preserved
**Options:** a fixed-size network; progressive networks (a new column per task); a mixture of experts that adds experts when inputs stop fitting.
**Chosen:** a gated mixture of experts. Spawn clones the nearest expert and splits its gate mass; widen uses Net2WiderNet. Both leave the network's output unchanged at the moment of growth (unit tests check this).
**Why:** growth that changes predictions at birth would show up as a loss spike every time it fires. Function-preserving growth makes "bigger" a pure gain in capacity.

### 4. Spawn trigger: unfamiliar and mispredicted, measured with prototypes
**First version:** novelty as distance to each expert's mean input, more than 2.5 standard deviations above the running mean. **It never fired** on dev personas, even when the persona opened entirely new areas of life.
**Why it failed (measured):** in 96 dimensions, almost every phrase is about equally far from a single mean vector; the first mention of something in a new area of life scored only modestly higher (median 0.59) than a first mention in a familiar area (0.43), against a spread of 0.23.
**Fix:** 16 prototypes per expert (online k-means) and novelty as the distance to the nearest prototype, tracked on the clean input rather than the noise-augmented one; a spawn needs 4 inputs inside 40 that are both unfamiliar (more than 1 SD above the running distance) and surprising (loss above 1.5x the running mean). Candidates are held out of the old prototypes so they cannot be absorbed before the new expert exists.
**Result:** spawns now happen when people open new areas of life (0 to 4 per learner on dev personas). Whether they help is measured, not assumed: see the "No growth" ablation in [EVALUATION.md](EVALUATION.md).

### 5. Two memory systems for taste, weighted by track record
**Observation on dev personas:** the network alone predicted taste in never-mentioned things worse than plain kNN on the same embeddings once people talked about several areas of life. A fixed 50/50 blend still trailed kNN.
**Options:** drop the network for taste; a fixed blend; learn the blend per person.
**Chosen:** complementary learning systems (a fast episodic store plus the slow network) with Hedge weights learned from each system's Brier score on first mentions, the only moments when both are genuinely predicting something unseen.
**Why Brier, not log-loss:** the episodic store is confident and occasionally very wrong; log-loss buried it under a few misses even though it ranked better, and the blend got worse (0.66 AUC versus 0.76 for kNN on 8 dev personas). Brier is bounded and fixed that.
**Honest consequence:** for taste, MNEMO mostly trusts its episodic memory and roughly matches kNN; the network adds little at 30 to 40 rated items. Reported as is.

### 6. Habits predict intent, not topic
**First version:** predict the next message's topic cluster. The network lost to "same as the last message" because topics are many and sparse.
**Chosen:** predict one of six intents (vent, joy, dislike, share, ask, chat), with a wide-and-deep network (a linear path over rhythm features learns fast) averaged with Dirichlet-smoothed counts by 3-hour block, weekend and previous intent.
**Why:** intents are what a companion acts on (a "vent" morning needs a different reply than a "joy" evening), and they are dense enough to learn in a few hundred messages.

### 7. The reward model only reranks; it never writes
**Options:** generate replies from the reward signal (RL on the text); rerank a few candidates.
**Chosen:** three candidates per message, ranked by a personal reward model over 16 content dimensions plus style features, with 15% exploration.
**Why:** a few hundred thumbs ratings are enough to learn "short, no emoji, ask me questions", not enough to train a generator. Content dimensions were cut from 96 to 16 after the model memorized wording instead of learning style (pairwise accuracy rose from about 0.5 to 0.63-0.68 on dev personas).

### 8. The memory ranker learns only from replies that used memory
**First version:** every thumbs rating updated the ranker. Ratings mostly reflect style, so the ranker drifted from relevance and recall fell.
**Chosen:** update only when the chosen reply leaned on a recalled memory, or answered a memory question.

### 9. Belief revision with explicit states instead of overwriting
**Chosen:** every belief carries confidence, status (active, contested, superseded, retracted, erased) and a history. Explicit change ("anymore", "actually") supersedes; weak contradiction contests and waits.
**Why:** self-correction has to be inspectable. The interface's "I changed my mind about" list is just this history.

### 10. Forgetting is exact, by retraining
**Options:** delete rows only (weights still remember); approximate unlearning (gradient ascent, influence functions); retrain from what remains.
**Chosen:** erase the facts and every message mentioning the phrase, then rebuild every network by replaying the remaining history.
**Why:** at this size a full rebuild takes seconds, so the guarantee can be exact rather than approximate. It will not stay that cheap at millions of messages; see [PRIVACY.md](PRIVACY.md).

### 11. Simulated people as the test set
**Options:** recruit users; label my own chats; simulate.
**Chosen:** simulated personas with hidden ground truth (tastes over 80 items in 8 areas, stressors, facts, a daily rhythm, a writing style, a taste in replies), opinion flips late in the run, interests that open in chapters, and memory questions. Tuning on seeds 0-15, reporting on seeds 1000+.
**Why:** it is the only way to score predictions on things a person never said and to know when a belief is wrong. **Limit:** the simulator's language is templated, so extraction is far easier than on real text. Real-user evaluation is the obvious next step.

### 12. No build step for the interface
**Chosen:** plain ES modules, three.js and the Sora font vendored, served by FastAPI.
**Why:** `pip install` and run. Nothing to compile, no CDN at runtime, works offline.

### 13. Recall credit went to whatever ranked first (found by the first held-out run)
**What the first held-out run (seeds 1000-1011) showed:** the learned memory ranker found the right memory in the top 3 for 0.80 of memory questions, while plain keyword overlap found it for 0.88. Learning was making it worse than a heuristic.
**Cause:** when a question was answered correctly from a belief and you gave it a thumbs up, the ranker was rewarded for its own top-ranked memory, which was often not the one the answer came from. It was learning to like its own picks.
**Fix:** credit only the memory a reply actually quoted; and when a question is answered from a belief, use the message that belief came from as the positive and the other recalled memories as negatives (self-supervised learning to rank). The evaluation now scores retrieval *before* the question is processed, so a probe can never be scored on what it just taught.

### 14. Your own questions crowded out your memories
**Cause:** "what's my dog's name?" asked last week is the closest match to "what's my dog's name?" today, by embedding and by keywords, and it contains no answer.
**Fix:** questions are kept as episodes (they still feed habits and topics) but are not recall candidates.
**Protocol:** both fixes were developed on the dev seeds, and the reported results come from fresh seeds 2000-2011, run once. The first held-out run is kept in `reports_v1/` so the before and after can be checked.

## v2: raise your own bot

* **Port the brain to JavaScript instead of calling the Python server from a hosted page.** "Anyone can do it" meant no install, so the whole learner runs in the browser. Manual backprop on small dense layers is fast enough at these sizes (4 to 15 ms per message) and keeps the page dependency-free.
* **Stages are gated on what the bot has learned, not on time.** Messages, beliefs, ratings and guess accuracy unlock each stage; each stage unlocks the skills that depend on that evidence. The evaluation runs with stages off so the v1 numbers stay comparable.
* **Storage writes only what changed.** The brain marks dirty records and `drain()` hands the store a list of upserts; a 2,000-message bot writes about 3 KB per message, the same as on day one. Records are bucketed into documents under the hosted database's per-document and per-artifact caps.
* **Imported facts need a tick.** Text pasted from another assistant is previewed as a checklist and each accepted fact keeps its source, so a wrong claim from another bot can be traced and retracted.

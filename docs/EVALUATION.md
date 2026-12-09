# Evaluation

**Question:** does MNEMO actually learn a person, and does each part of it earn its place?

**Method:** simulated people with hidden ground truth (`mnemo/sim.py`), so every belief and every prediction can be scored, including predictions about things the person never said. Each persona talks to MNEMO for 60 days (about 360 messages), opens new areas of life at 30%, 45% and 60% of the run, turns against two things it liked at 70% ("actually I don't like X anymore"), asks memory questions after day 20, and rates about 40% of replies according to its own hidden taste in replies.

**Protocol**

| Seeds | Used for |
|---|---|
| 0-15 | Building and tuning. Every design decision in [DECISIONS.md](DECISIONS.md) was made here. |
| 1000-1011 | First held-out run. It exposed two recall bugs (decisions 13 and 14). Kept as `reports_v1/`. |
| **2000-2011** | **Final held-out run, done once after the code was frozen. Every number below.** |
| 100-103 | Other people, used only to train the population language model baseline. |

Intervals are 95% bootstrap intervals over personas (n = 12) unless a row says otherwise. Reproduce with `python -m eval.run_eval` (about 6 minutes on 2 CPU cores), then `python -m eval.figures`. Raw output: [`reports/eval.json`](../reports/eval.json), per-persona curves in `reports/runs.json`.

## Results against baselines

| What | MNEMO | Baselines | Verdict |
|---|---|---|---|
| Taste in things never mentioned, AUC | **0.772** [0.686, 0.850] | kNN on the same embeddings 0.777 [0.708, 0.846]; logistic regression 0.760 [0.662, 0.850]; MNEMO's network alone 0.729 [0.604, 0.823] | Tie with kNN |
| Taste predicted at the moment of first mention, areas open from the start, AUC (pooled, n = 204 items) | 0.772 [0.659, 0.837] | | |
| Same, areas opened later, AUC (n = 195 items) | 0.703 [0.593, 0.794] | | Harder, as expected: fewer neighbours |
| Beliefs that match the truth after opinion flips | **100%** [100, 100] | | |
| Stressors found (3 per persona, 36 total) | **36 of 36** | | |
| Memory questions answered correctly (137 total) | **137 of 137** | | |
| Right memory in the top 3 (scored before each question is seen) | **0.982** [0.952, 1.000] | keyword overlap 1.000; embedding cosine 0.332 [0.253, 0.430]; most recent 0.000; same ranker without learning 0.875 [0.756, 0.991] | Learning adds 11 points; keyword overlap is a ceiling on templated questions |
| Next message intent, second half of the run | **0.496** [0.452, 0.539] | hour of day 0.483 [0.439, 0.526]; last intent (Markov) 0.407 [0.360, 0.451]; most common 0.424 [0.377, 0.471] | Beats Markov and majority; ties hour of day |
| Reply taste, pairwise accuracy on a fixed pool of 12 replies | **0.677** [0.582, 0.759] | chance 0.5 | Learns it |
| Next word, top 5, on fresh messages | **0.755** [0.715, 0.794] | population model trained on other people 0.637 [0.594, 0.687]; personal word counts 0.245 [0.206, 0.289] | Clear win |
| Voice perplexity, median of first 30 messages to last 30 | 12.4 [10.7, 14.2] to **5.3** [4.2, 6.5] | | |
| P(like) for the two things each persona turned against (24 flips) | 0.712 [0.612, 0.801] before, **0.377** [0.301, 0.448] ten messages after | | Unlearned; the belief itself flips immediately |

![Taste learning curve](figures/learning_curve.png)

![Against baselines](figures/baselines.png)

## Ablations

Same 12 personas, same messages, one part removed at a time.

| Configuration | Taste AUC | Intent accuracy | Reply taste | P(like) 10 after a flip (lower is better) | Recall top 3 | Parameters |
|---|---|---|---|---|---|---|
| Full system | 0.772 [0.686, 0.850] | 0.496 [0.452, 0.539] | 0.677 [0.582, 0.759] | 0.377 [0.301, 0.448] | 0.982 [0.952, 1.000] | 194,583 |
| No growth | 0.770 [0.681, 0.848] | 0.494 [0.450, 0.537] | 0.679 [0.592, 0.758] | 0.389 [0.314, 0.460] | 0.982 [0.952, 1.000] | 160,594 |
| No replay or EWC | 0.750 [0.635, 0.838] | **0.441** [0.393, 0.489] | 0.660 [0.535, 0.764] | 0.402 [0.331, 0.469] | 0.975 [0.945, 1.000] | 201,400 |
| No relabelling on correction | 0.781 [0.709, 0.852] | 0.495 [0.451, 0.538] | 0.675 [0.585, 0.755] | 0.393 [0.317, 0.463] | 0.982 [0.952, 1.000] | 194,304 |
| Fixed memory ranker | 0.772 [0.686, 0.849] | 0.495 [0.451, 0.538] | **0.633** [0.538, 0.718] | 0.377 [0.301, 0.448] | **0.875** [0.756, 0.991] | 194,688 |

![Ablations](figures/ablations.png)

**What the ablations say**

* **Replay and EWC** carry the habit model: without them intent accuracy drops 5.5 points and falls below the hour-of-day baseline. They also help taste and reply taste, within the intervals.
* **The learned memory ranker** is worth 11 points of recall. The reply-taste model is also more accurate with it (0.677 versus 0.633), though the intervals overlap.
* **Relabelling** makes the network unlearn a flipped taste slightly faster (0.377 versus 0.393). The effect is small because the belief store already flips the episodic memory, which dominates taste prediction.
* **Growth does not pay on these people.** It adds 34k parameters (21%) and no measurable accuracy. See the next section.

![Self-correction](figures/self_correction.png)

## Does growth pay off with more use?

A pre-declared secondary check: the first 6 test personas for 180 days (about 1,075 messages each), full system against no growth.

| | Full | No growth |
|---|---|---|
| Taste AUC, never mentioned | 0.851 [0.755, 0.944] | 0.852 [0.756, 0.944] |
| First mention, areas opened later (n = 102) | 0.668 [0.539, 0.763] | 0.661 [0.537, 0.767] |
| Intent accuracy | 0.473 [0.424, 0.529] | 0.477 [0.430, 0.532] |
| Reply taste | 0.763 [0.676, 0.821] | 0.766 [0.679, 0.836] |
| P(like) 10 after a flip (12 flips) | 0.382 [0.263, 0.510] | 0.420 [0.312, 0.538] |
| Parameters | 294,048 (190k to 413k) | 161,152 |
| Growth events per persona | 14.2 | 0 |

![Parameters over time](figures/growth.png)

**Reading:** growth works mechanically (new experts appear when people open new areas of life, up to 4 for taste and 8 for habits), it is harmless (growth preserves the network's function at birth, and no metric drops), and everything keeps improving with use. But the improvement comes from more data, not more capacity: the fixed-size network is not capacity-limited at this scale. The honest conclusion is that growth is insurance for people whose lives are more varied than the simulator's, and the next step is to make it earn its keep: keep a new expert only if prequential loss on its region improves within N examples, and prune experts with low gate mass at sleep.

## What changed between the first and final held-out runs

| Recall, top 3 | First held-out run (seeds 1000-1011) | Final (seeds 2000-2011) |
|---|---|---|
| Learned ranker | 0.795 [0.715, 0.867] | 0.982 [0.952, 1.000] |
| Keyword overlap | 0.884 [0.813, 0.949] | 1.000 |
| Embedding cosine | 0.347 [0.242, 0.459] | 0.332 [0.253, 0.430] |

The fixes (decisions 13 and 14) were developed on dev seeds and then run once on new personas. Keyword overlap also improved, because question episodes were removed from the candidates for every ranking mode, so the comparison stays fair. Other metrics moved within their intervals between the two runs, which is the persona-to-persona spread.

## Limits of this evaluation

* **Simulated people.** Language is templated, so the rule extractor sees phrasings it was written for. Real extraction recall will be lower; [PRIVACY.md](PRIVACY.md) lists the phrasings that fail today. Treat the belief, stressor and memory-question numbers as an upper bound.
* **12 personas.** Intervals are wide; differences of 1 to 2 points are not resolved.
* **Offline replies.** Reply taste is learned over template variants; with Claude writing candidates the space of replies is richer and the task harder.
* **One simulator.** The personas' tastes are category affinity plus noise, which suits kNN on word vectors. People whose tastes cut across categories would favour a better encoder.

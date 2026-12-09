"""Figures for the README and docs/EVALUATION.md, from reports/eval.json and reports/runs.json.

    python -m eval.figures
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
REPORTS, OUT = ROOT / "reports", ROOT / "docs" / "figures"
# validated categorical order (blue, orange, aqua, yellow, magenta); text stays in ink colors
C = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
CONFIG_NAMES = {"full": "Full system", "no_growth": "No growth", "no_replay_no_ewc": "No replay or EWC", "no_relabel": "No relabelling",
                "fixed_ranker": "Fixed memory ranker"}

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": INK2, "axes.labelcolor": INK2, "xtick.color": INK2,
                     "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID,
                     "grid.linewidth": 0.6, "axes.axisbelow": True, "figure.dpi": 150, "savefig.bbox": "tight", "legend.frameon": False})


def band(runs, key, grid):
    """Mean and 95% bootstrap band across personas of a checkpoint metric, on a common message grid."""
    rows = []
    for r in runs:
        xs = [c["messages"] for c in r["checkpoints"] if c.get(key) is not None]
        ys = [c[key] for c in r["checkpoints"] if c.get(key) is not None]
        if len(xs) >= 2:
            rows.append(np.interp(grid, xs, ys, left=np.nan, right=np.nan))
    a = np.array(rows)
    rng = np.random.default_rng(0)
    boots = np.array([np.nanmean(a[rng.integers(0, len(a), len(a))], 0) for _ in range(1000)])
    return np.nanmean(a, 0), np.nanpercentile(boots, 2.5, 0), np.nanpercentile(boots, 97.5, 0)


def end_label(ax, x, y, text, color, dy=0.0):
    ax.annotate(text, (x, y), xytext=(6, dy), textcoords="offset points", va="center", fontsize=9, color=INK)
    ax.plot([x], [y], "o", ms=4, color=color)


def end_labels(ax, x, items, gap):
    """Direct labels at the line ends, pushed apart so they never collide; a short leader joins label and line."""
    items = sorted(items)  # (y, text, color)
    ys = [y for y, _, _ in items]
    for i in range(1, len(ys)):
        ys[i] = max(ys[i], ys[i - 1] + gap)
    shift = (sum(y for y, _, _ in items) - sum(ys)) / len(ys)  # recentre the stack on the data
    ys = [y + shift for y in ys]
    for (y, text, color), ly in zip(items, ys):
        ax.plot([x], [y], "o", ms=4, color=color)
        ax.annotate(text, (x, y), xytext=(x + (ax.get_xlim()[1] - ax.get_xlim()[0]) * 0.03, ly), textcoords="data", va="center",
                    fontsize=9, color=INK, arrowprops={"arrowstyle": "-", "color": color, "lw": 0.8, "shrinkA": 0, "shrinkB": 2})


def learning(runs, summary):
    full = [r for r in runs if r["config"] == "full"]
    grid = np.arange(60, 331, 30)
    fig, ax = plt.subplots(figsize=(7.2, 3.8))
    series = [("mnemo_auc", "MNEMO", C[0]), ("knn_auc", "kNN on the same embeddings", C[1]), ("logreg_auc", "Logistic regression", C[2]),
              ("neural_only_auc", "Network alone", C[3])]
    ends = []
    for key, name, col in series:
        m, lo, hi = band(full, key, grid)
        ax.plot(grid, m, color=col, lw=2, label=name)
        if key == "mnemo_auc":
            ax.fill_between(grid, lo, hi, color=col, alpha=0.15, lw=0)
        ends.append((m[-1], name, col))
    ax.axhline(0.5, color=INK2, lw=0.8, ls=(0, (3, 3)))
    ax.text(grid[0], 0.505, "chance", color=INK2, fontsize=8)
    ax.set_xlabel("Messages so far")
    ax.set_ylabel("AUC on things never mentioned")
    ax.set_xlim(grid[0], grid[-1] + 105)
    end_labels(ax, grid[-1], ends, gap=0.022)
    n = summary["full"]["personas"]
    ax.set_title(f"Predicting tastes it was never told, {n} held-out simulated people", loc="left", color=INK, fontsize=11)
    fig.savefig(OUT / "learning_curve.png")
    plt.close(fig)


def growth(runs):
    grid = np.arange(30, 331, 30)
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    for k, cfg in enumerate(("full", "no_growth")):
        rs = [r for r in runs if r["config"] == cfg]
        if not rs:
            continue
        m, lo, hi = band(rs, "params", grid)
        ax.plot(grid, m / 1000, color=C[k], lw=2)
        ax.fill_between(grid, lo / 1000, hi / 1000, color=C[k], alpha=0.15, lw=0)
        end_label(ax, grid[-1], m[-1] / 1000, CONFIG_NAMES[cfg], C[k])
    ax.set_xlabel("Messages so far")
    ax.set_ylabel("Parameters (thousands)")
    ax.set_xlim(grid[0], grid[-1] + 70)
    ax.set_title("The network grows with use: new experts, wider layers, a larger vocabulary", loc="left", color=INK, fontsize=11)
    fig.savefig(OUT / "growth.png")
    plt.close(fig)


def correction(runs):
    """P(like) for the two things each persona turned against, from just before the flip through 25 messages after."""
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    ax.set_xlim(-1.5, 34)
    ends = []
    for k, cfg in enumerate(("full", "no_relabel", "no_replay_no_ewc")):
        curves = []
        for r in runs:
            if r["config"] != cfg:
                continue
            for item, c in r.get("flip_curves", {}).items():
                before = r.get("flip_p_like_before", {}).get(item)
                if before is not None and len(c) >= 20:
                    curves.append([before] + c[:25] + [c[-1]] * (25 - len(c[:25])))
        if not curves:
            continue
        a = np.array(curves)
        x = np.arange(-1, a.shape[1] - 1)
        m = a.mean(0)
        ax.plot(x, m, color=C[k], lw=2, label=CONFIG_NAMES[cfg])
        ends.append((m[-1], f"{CONFIG_NAMES[cfg]}, {len(curves)} flips", C[k]))
    end_labels(ax, x[-1], ends, gap=0.07)
    ax.axvline(-0.5, color=INK2, lw=0.8, ls=(0, (3, 3)))
    ax.text(-0.3, 0.9, '"I don\'t like it anymore"', color=INK2, fontsize=8)
    ax.axhline(0.5, color=GRID, lw=1)
    ax.set_ylim(0, 1)
    ax.set_xlabel("Messages after the change of mind")
    ax.set_ylabel("Predicted P(like)")
    ax.set_title("Self-correction: an old taste is unlearned once you say it changed", loc="left", color=INK, fontsize=11)
    fig.savefig(OUT / "self_correction.png")
    plt.close(fig)


def ablations(summary):
    cfgs = [c for c in CONFIG_NAMES if c in summary]
    panels = [("preference_auc_unmentioned", "Taste AUC, never mentioned", "higher is better"),
              ("flip_p_like_10_after", "P(like) 10 messages after\n\"I don't like it anymore\"", "lower is better"),
              ("taste_pairwise_final", "Reply taste, pairwise accuracy", "higher is better"),
              ("recall_top3_learned", "Memory recall, top 3", "higher is better")]
    fig, axes = plt.subplots(1, 4, figsize=(11, 3.4), sharey=True)
    y = np.arange(len(cfgs))[::-1]
    for ax, (key, title, note) in zip(axes, panels):
        for yi, c in zip(y, cfgs):
            v = summary[c][key]
            if v.get("mean") is None:
                continue
            col = C[0] if c == "full" else "#84b9f3"
            ax.plot([v["lo"], v["hi"]], [yi, yi], color=col, lw=2, solid_capstyle="round")
            ax.plot([v["mean"]], [yi], "o", color=col, ms=6, mec="white", mew=1.2)
        lo, hi = ax.get_xlim()
        ax.set_xlim(lo - 0.04 * (hi - lo), hi + 0.04 * (hi - lo))
        ax.set_title(title, loc="left", fontsize=9.5, color=INK)
        ax.text(0, -0.22, note, transform=ax.transAxes, fontsize=8, color=INK2)
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(y, [CONFIG_NAMES[c] for c in cfgs])
    fig.suptitle("What each part is worth: mean and 95% interval across held-out personas", x=0.02, ha="left", color=INK, fontsize=11)
    fig.tight_layout()
    fig.savefig(OUT / "ablations.png")
    plt.close(fig)


def baselines(summary):
    s = summary["full"]
    groups = [("Next message intent", [("MNEMO", "habit_accuracy_second_half"), ("Last intent (Markov)", "habit_markov_second_half"),
                                       ("Hour of day", "habit_hour_second_half"), ("Most common", "habit_majority_second_half")]),
              ("Next word, top 5", [("MNEMO (personal)", "style_personal_top5"), ("Population model", "style_population_top5"),
                                    ("Personal word counts", "style_unigram_top5")]),
              ("Finding the right memory, top 3", [("MNEMO (learned)", "recall_top3_learned"), ("Keyword overlap", "recall_top3_keywords"),
                                                   ("Embedding cosine", "recall_top3_cosine"), ("Most recent", "recall_top3_recency")])]
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.0))
    for ax, (title, rows) in zip(axes, groups):
        y = np.arange(len(rows))[::-1]
        for yi, (name, key) in zip(y, rows):
            v = s[key]
            if v.get("mean") is None:
                continue
            col = C[0] if name.startswith("MNEMO") else "#9c9c9c"
            ax.plot([v["lo"], v["hi"]], [yi, yi], color=col, lw=2, solid_capstyle="round")
            ax.plot([v["mean"]], [yi], "o", color=col, ms=6, mec="white", mew=1.2)
        ax.set_yticks(y, [n for n, _ in rows])
        ax.set_xlim(-0.03, 1.04)
        ax.set_title(title, loc="left", fontsize=10, color=INK)
        ax.grid(axis="y", visible=False)
    fig.suptitle("Against simple baselines, same people, same messages", x=0.02, ha="left", color=INK, fontsize=11)
    fig.tight_layout()
    fig.savefig(OUT / "baselines.png")
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    summary = json.loads((REPORTS / "eval.json").read_text())["summary"]
    runs = json.loads((REPORTS / "runs.json").read_text())
    learning(runs, summary)
    growth(runs)
    correction(runs)
    ablations(summary)
    baselines(summary)
    by = defaultdict(int)
    for r in runs:
        by[r["config"]] += 1
    print("figures written to", OUT, dict(by))


if __name__ == "__main__":
    main()

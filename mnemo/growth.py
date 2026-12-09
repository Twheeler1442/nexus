"""A neural network that grows: mixture of experts with neurogenesis, function-preserving widening,
elastic weight consolidation, replay and drift detection.

GrowingMoE starts as one small expert. Two things make it bigger:

* Neurogenesis. Every expert keeps a running centroid of the inputs routed to it. When inputs keep arriving far
  from every centroid and the network is doing badly on them, a new expert is spawned: a copy of the nearest expert
  whose gate row is split with it (so the network computes the same function at the moment of birth), then nudged
  toward the novel inputs so the two specialize.
* Widening. When the loss stops improving while still high, the most loaded expert gets wider by Net2WiderNet:
  hidden units are duplicated and their outgoing weights divided, which also preserves the function exactly.

OnlineLearner wraps a GrowingMoE with a task head and learns one example at a time, test-then-train: every
example is predicted before it is learned, so the logged loss is an honest out-of-sample learning curve. Replay
(a reservoir of past examples) and EWC (a Fisher-weighted pull toward the weights consolidated during sleep) keep
new learning from erasing old learning. A Page-Hinkley test on the loss flags drift and briefly raises the
learning rate.
"""
from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass, field

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F


class Expert(nn.Module):
    def __init__(self, d_in: int, width: int, d_out: int):
        super().__init__()
        self.fc1, self.fc2 = nn.Linear(d_in, width), nn.Linear(width, d_out)

    @property
    def width(self) -> int:
        return self.fc1.out_features

    def forward(self, x):
        return self.fc2(F.silu(self.fc1(x)))

    @torch.no_grad()
    def widen(self, new_width: int, noise: float = 1e-3) -> None:
        """Net2WiderNet: duplicate random hidden units and split their outgoing weights. Function-preserving
        (up to the symmetry-breaking noise)."""
        w = self.width
        if new_width <= w:
            return
        pick = torch.randint(0, w, (new_width - w,))
        mapping = torch.cat([torch.arange(w), pick])
        counts = torch.bincount(mapping, minlength=w).float()
        fc1 = nn.Linear(self.fc1.in_features, new_width)
        fc1.weight.copy_(self.fc1.weight[mapping]); fc1.bias.copy_(self.fc1.bias[mapping])
        fc1.weight.add_(noise * torch.randn_like(fc1.weight))
        fc2 = nn.Linear(new_width, self.fc2.out_features)
        fc2.weight.copy_(self.fc2.weight[:, mapping] / counts[mapping]); fc2.bias.copy_(self.fc2.bias)
        self.fc1, self.fc2 = fc1, fc2


class GrowingMoE(nn.Module):
    def __init__(self, d_in: int, d_out: int = 32, width: int = 16, max_experts: int = 12, max_width: int = 128,
                 prototypes: int = 16):
        super().__init__()
        self.d_in, self.d_out, self.max_experts, self.max_width = d_in, d_out, max_experts, max_width
        self.n_protos = prototypes
        self.experts = nn.ModuleList([Expert(d_in, width, d_out)])
        self.gate_w = nn.ParameterList([nn.Parameter(torch.zeros(d_in))])
        self.gate_b = nn.ParameterList([nn.Parameter(torch.zeros(1))])
        self.register_buffer("centroids", torch.zeros(max_experts, d_in))
        self.register_buffer("mass", torch.zeros(max_experts))
        # each expert keeps a few prototypes of the inputs it owns (online k-means); novelty is the distance to the
        # nearest prototype of any expert, which notices a new region of input space that one mean vector would not
        self.register_buffer("protos", torch.zeros(max_experts, prototypes, d_in))
        self.register_buffer("proto_n", torch.zeros(max_experts, prototypes))
        self.last_routing: list[float] = [1.0]

    @property
    def n_experts(self) -> int:
        return len(self.experts)

    def n_params(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def gate(self, x):
        W = torch.stack(list(self.gate_w))
        b = torch.cat(list(self.gate_b))
        return torch.softmax(x @ W.T + b, dim=-1)

    def forward(self, x):
        g = self.gate(x)  # [n, E]
        out = torch.stack([e(x) for e in self.experts], 1)  # [n, E, d_out]
        return (g.unsqueeze(-1) * out).sum(1), g

    @torch.no_grad()
    def track(self, x, g, momentum: float = 0.05, learn_protos: bool = True) -> None:
        """Update each expert's input centroid with the inputs it was routed, and the owning expert's prototypes."""
        if learn_protos:
            for xi, gi in zip(x, g):
                self._absorb(int(gi.argmax()), xi)
        for i in range(self.n_experts):
            w = g[:, i]
            if float(w.sum()) <= 1e-6:
                continue
            m = (w[:, None] * x).sum(0) / w.sum()
            if self.mass[i] == 0:
                self.centroids[i] = m
            else:
                self.centroids[i] = (1 - momentum) * self.centroids[i] + momentum * m
            self.mass[i] = 0.999 * self.mass[i] + float(w.sum())
        self.last_routing = [round(float(v), 4) for v in g.mean(0)]

    @torch.no_grad()
    def _absorb(self, i: int, x, new_slot: float = 0.15) -> None:
        P, n = self.protos[i], self.proto_n[i]
        filled = n > 0
        if not bool(filled.any()):
            P[0], n[0] = x, 1.0
            return
        d = 1 - F.normalize(P[filled], dim=-1) @ F.normalize(x, dim=0)
        j = int(torch.nonzero(filled)[int(d.argmin())])
        if float(d.min()) > new_slot and not bool(filled.all()):
            k = int(torch.nonzero(~filled)[0])
            P[k], n[k] = x, 1.0
        else:
            n[j] += 1
            P[j] += (x - P[j]) / min(float(n[j]), 20.0)

    @torch.no_grad()
    def novelty(self, x) -> torch.Tensor:
        """Distance from each input to the nearest prototype of any expert (1 - cosine); centroids before any exist."""
        P = self.protos[: self.n_experts].reshape(-1, self.d_in)
        keep = self.proto_n[: self.n_experts].reshape(-1) > 0
        c = P[keep] if bool(keep.any()) else self.centroids[: self.n_experts]
        sims = F.normalize(x, dim=-1) @ F.normalize(c, dim=-1).T
        return 1 - sims.max(-1).values

    @torch.no_grad()
    def spawn(self, center: torch.Tensor, noise: float = 1e-2, members=None) -> int:
        """Neurogenesis: clone the nearest expert, split its gate mass, then lean the clone toward `center`.
        `members` (the novel inputs that triggered it) become the new expert's first prototypes."""
        if self.n_experts >= self.max_experts:
            return -1
        c = self.centroids[: self.n_experts]
        parent = int((F.normalize(c, dim=-1) @ F.normalize(center, dim=0)).argmax())
        src = self.experts[parent]
        child = Expert(self.d_in, src.width, self.d_out)
        child.load_state_dict(src.state_dict())
        for p in child.parameters():
            p.add_(noise * torch.randn_like(p))
        self.experts.append(child)
        self.gate_b[parent].sub_(math.log(2.0))
        nudge = F.normalize(center - self.centroids[parent], dim=0) * 0.5
        self.gate_w.append(nn.Parameter(self.gate_w[parent].detach().clone() + nudge))
        self.gate_b.append(nn.Parameter(self.gate_b[parent].detach().clone()))
        i = self.n_experts - 1
        self.centroids[i] = center
        self.mass[i] = 1.0
        for x in (members if members is not None else [center])[: self.n_protos]:
            self._absorb(i, x)
        return i

    @torch.no_grad()
    def widen(self, i: int, factor: float = 1.5) -> int:
        e = self.experts[i]
        new = min(self.max_width, int(math.ceil(e.width * factor)))
        e.widen(new)
        return new

    def describe(self) -> dict:
        return {"experts": [{"width": e.width, "mass": round(float(self.mass[i]), 2)} for i, e in enumerate(self.experts)],
                "params": self.n_params(), "routing": self.last_routing}


class Replay:
    """Reservoir sample of past examples. Corrected examples get higher sampling weight; examples can be relabelled
    or dropped by key, which is how a corrected belief stops being re-taught."""

    def __init__(self, capacity: int = 1500, seed: int = 0):
        self.capacity, self.items, self.seen = capacity, [], 0
        self.rng = random.Random(seed)

    def add(self, x, y, key: str | None = None, weight: float = 1.0) -> None:
        self.seen += 1
        item = {"x": x, "y": y, "key": key, "w": weight}
        if len(self.items) < self.capacity:
            self.items.append(item)
        else:
            j = self.rng.randrange(self.seen)
            if j < self.capacity:
                self.items[j] = item

    def sample(self, k: int) -> list[dict]:
        if not self.items or k <= 0:
            return []
        w = [it["w"] for it in self.items]
        return self.rng.choices(self.items, weights=w, k=min(k, len(self.items)))

    def relabel(self, key: str, y, weight: float = 3.0) -> int:
        n = 0
        for it in self.items:
            if it["key"] == key:
                it["y"], it["w"] = y, weight
                n += 1
        return n

    def drop(self, key: str) -> int:
        before = len(self.items)
        self.items = [it for it in self.items if it["key"] != key]
        return before - len(self.items)


class PageHinkley:
    """Drift detector on a stream of losses: flags a sustained rise in the mean."""

    def __init__(self, delta: float = 0.05, threshold: float = 4.0, warmup: int = 30):
        self.delta, self.threshold, self.warmup = delta, threshold, warmup
        self.reset()

    def reset(self):
        self.n, self.mean, self.cum, self.min_cum = 0, 0.0, 0.0, 0.0

    def update(self, loss: float) -> bool:
        self.n += 1
        self.mean += (loss - self.mean) / self.n
        self.cum += loss - self.mean - self.delta
        self.min_cum = min(self.min_cum, self.cum)
        if self.n > self.warmup and self.cum - self.min_cum > self.threshold:
            self.reset()
            return True
        return False


@dataclass
class GrowthConfig:
    enabled: bool = True
    warmup: int = 25            # examples before any growth decision
    novelty_z: float = 1.0      # unfamiliar = distance to the nearest prototype more than z std above the running mean
    surprise: float = 1.5       # and mispredicted = loss above this multiple of the running mean loss
    novel_needed: int = 4       # unfamiliar and mispredicted examples inside the window to spawn
    window: int = 40
    cooldown: int = 30
    plateau: int = 60           # examples without improvement before widening
    widen_if_loss_above: float = 0.35
    max_params: int = 250_000


@dataclass
class LearnerConfig:
    lr: float = 3e-3
    replay: bool = True
    replay_k: int = 8
    ewc: bool = True
    ewc_lambda: float = 10.0
    drift: bool = True
    growth: GrowthConfig = field(default_factory=GrowthConfig)


class OnlineLearner:
    """One example at a time, test-then-train, on a growing network."""

    task = "binary"  # or "multiclass" / "regression"
    input_noise = 0.0  # Gaussian noise added to training inputs (data augmentation)

    def __init__(self, name: str, d_in: int, n_out: int = 1, cfg: LearnerConfig | None = None, width: int = 16, seed: int = 0,
                 wide: int = 0):
        torch.manual_seed(seed)
        self.name, self.cfg = name, cfg or LearnerConfig()
        self.net = GrowingMoE(d_in, width=width)
        self.head = nn.Linear(self.net.d_out, n_out)
        # optional "wide" linear path on the last `wide` input features (wide & deep): learns simple, strong signals
        # in a handful of examples while the deep growing network picks up the subtle ones
        self.n_wide = wide
        self.wide = nn.Linear(wide, n_out) if wide else None
        if self.wide is not None:
            nn.init.zeros_(self.wide.weight)
            nn.init.zeros_(self.wide.bias)
        self.replay = Replay(seed=seed)
        self.drift = PageHinkley()
        self.steps = 0
        self.losses: deque = deque(maxlen=400)
        self.curve: list[dict] = []           # prequential learning curve, one point per example
        self.events: list[dict] = []
        self.novel: deque = deque(maxlen=self.cfg.growth.window)
        self.dist_stats = [0, 0.0, 0.0]       # count, mean, M2 of novelty distances
        self.best_loss, self.since_best, self.since_growth = float("inf"), 0, 0
        self.lr_boost = 0
        self.temperature = 1.0
        self.calib: deque = deque(maxlen=300)  # out-of-sample (logit, label) pairs for recalibration
        self.ewc_anchor: dict[str, tuple[torch.Tensor, torch.Tensor]] = {}
        self._build_opt()

    # ------------------------------------------------------------------ plumbing
    def params(self):
        return list(self.net.parameters()) + list(self.head.parameters()) + (list(self.wide.parameters()) if self.wide is not None else [])

    def n_params(self) -> int:
        return sum(p.numel() for p in self.params())

    def _build_opt(self) -> None:
        old = getattr(self, "opt", None)
        deep = list(self.net.parameters()) + list(self.head.parameters())
        groups = [{"params": deep, "lr": self.cfg.lr, "scale": 1.0}]
        if self.wide is not None:  # the wide path is a plain logistic model: it can take much bigger steps
            groups.append({"params": list(self.wide.parameters()), "lr": self.cfg.lr * 10, "scale": 10.0})
        self.opt = torch.optim.Adam(groups)
        if old is not None:  # keep Adam state for parameters that survived the growth step
            for p in self.params():
                if p in old.state:
                    self.opt.state[p] = old.state[p]

    def _named(self):
        named = list(self.net.named_parameters()) + [("head." + n, p) for n, p in self.head.named_parameters()]
        if self.wide is not None:
            named += [("wide." + n, p) for n, p in self.wide.named_parameters()]
        return named

    def _log(self, kind: str, **kw) -> dict:
        ev = {"learner": self.name, "event": kind, "step": self.steps, **kw}
        self.events.append(ev)
        return ev

    def logits(self, x: torch.Tensor) -> torch.Tensor:
        h, _ = self.net(x)
        out = self.head(h)
        return out + self.wide(x[:, -self.n_wide:]) if self.wide is not None else out

    def loss_fn(self, out, y):
        if self.task == "binary":
            return F.binary_cross_entropy_with_logits(out.squeeze(-1), y.float(), reduction="none")
        if self.task == "multiclass":
            return F.cross_entropy(out, y.long(), reduction="none")
        return F.mse_loss(out.squeeze(-1), y.float(), reduction="none")

    def _prob(self, out):
        if self.task == "binary":
            return torch.sigmoid(out.squeeze(-1) / self.temperature)
        if self.task == "multiclass":
            return torch.softmax(out / self.temperature, -1)
        return out.squeeze(-1)

    @torch.no_grad()
    def predict(self, X) -> np.ndarray:
        x = torch.as_tensor(np.asarray(X, np.float32))
        if x.ndim == 1:
            x = x[None]
        return self._prob(self.logits(x)).numpy()

    # ------------------------------------------------------------------ learning
    def observe(self, x, y, key: str | None = None, weight: float = 1.0, train_steps: int = 1) -> dict:
        xt = torch.as_tensor(np.asarray(x, np.float32))[None]
        yt = torch.as_tensor([y])
        with torch.no_grad():  # test first
            out = self.logits(xt)
            pre_loss = float(self.loss_fn(out, yt)[0])
            pred = self._prob(out)[0].numpy()
        self.losses.append(pre_loss)
        if self.task != "regression":
            self.calib.append((out[0].detach().clone(), int(y)))
        self.curve.append({"step": self.steps, "loss": round(pre_loss, 4), "params": self.n_params(), "experts": self.net.n_experts})
        events = []
        if self.cfg.growth.enabled:
            events += self._maybe_grow(xt, pre_loss)
        if self.cfg.drift and self.drift.update(pre_loss):
            self.lr_boost = 25
            events.append(self._log("drift", loss=round(pre_loss, 3)))
        for _ in range(train_steps):
            self._step(xt, yt, torch.tensor([weight]))
        if self.cfg.replay:
            self.replay.add(np.asarray(x, np.float32), y, key=key, weight=weight)
        self.steps += 1
        return {"pred": pred, "loss": pre_loss, "events": events}

    def _step(self, xt, yt, wt) -> None:
        batch = self.replay.sample(self.cfg.replay_k) if self.cfg.replay else []
        if batch:
            xt = torch.cat([xt, torch.as_tensor(np.stack([b["x"] for b in batch]))])
            yt = torch.cat([yt, torch.as_tensor([b["y"] for b in batch])])
            wt = torch.cat([wt, torch.ones(len(batch))])
        x0 = xt[:1].detach()
        if self.input_noise:
            xt = xt + self.input_noise * torch.randn_like(xt)
        h, g = self.net(xt)
        out = self.head(h) + (self.wide(xt[:, -self.n_wide:]) if self.wide is not None else 0)
        loss = (self.loss_fn(out, yt) * wt).sum() / wt.sum()
        if self.cfg.ewc and self.ewc_anchor:
            pen = 0.0
            for name, p in self._named():
                a = self.ewc_anchor.get(name)
                if a is not None and a[0].shape == p.shape:
                    pen = pen + (a[1] * (p - a[0]) ** 2).sum()
            loss = loss + self.cfg.ewc_lambda / 2 * pen
        lr = self.cfg.lr * (3.0 if self.lr_boost > 0 else 1.0)
        for grp in self.opt.param_groups:
            grp["lr"] = lr * grp.get("scale", 1.0)
        self.lr_boost = max(0, self.lr_boost - 1)
        self.opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(self.params(), 5.0)
        self.opt.step()
        with torch.no_grad():  # track the clean input, not the noise-augmented one
            self.net.track(x0, self.net.gate(x0), learn_protos=not getattr(self, "_hold_protos", False))

    def _maybe_grow(self, xt, loss: float) -> list[dict]:
        gc, events = self.cfg.growth, []
        self.since_growth += 1
        d = float(self.net.novelty(xt)[0])
        n, mean, m2 = self.dist_stats
        std = math.sqrt(m2 / max(n - 1, 1))
        mean_loss = float(np.mean(self.losses)) if self.losses else loss
        is_novel = n > gc.warmup and d > mean + gc.novelty_z * max(std, 0.02)
        # grow on inputs that are both unfamiliar (far from every prototype) and mispredicted (surprising)
        candidate = is_novel and loss > gc.surprise * mean_loss
        self._hold_protos = candidate  # a candidate waits for its own expert instead of bending the old prototypes
        if not is_novel:  # novel points do not move the baseline, so a burst of them stays novel
            n += 1
            delta = d - mean
            mean += delta / n
            m2 += delta * (d - mean)
            self.dist_stats = [n, mean, m2]
        self.novel.append((candidate, xt[0].detach().clone(), loss))
        novel = [(x, lo) for flag, x, lo in self.novel if flag]
        if (len(novel) >= gc.novel_needed and self.since_growth > gc.cooldown and self.n_params() < gc.max_params
                and self.steps > gc.warmup):
            xs = torch.stack([x for x, _ in novel])
            i = self.net.spawn(xs.mean(0), members=xs)
            if i >= 0:
                self.novel.clear()
                self.since_growth = 0
                self._build_opt()
                events.append(self._log("spawn", expert=i, novelty=round(d, 3), params=self.n_params()))
        # widening on a plateau
        recent = float(np.mean(list(self.losses)[-gc.window:])) if self.losses else loss
        if recent < self.best_loss - 1e-3:
            self.best_loss, self.since_best = recent, 0
        else:
            self.since_best += 1
        if (self.since_best > gc.plateau and recent > gc.widen_if_loss_above and self.since_growth > gc.cooldown
                and self.steps > gc.warmup and self.n_params() < gc.max_params):
            i = int(torch.argmax(self.net.mass[: self.net.n_experts]))
            if self.net.experts[i].width < self.net.max_width:
                w = self.net.widen(i)
                self._build_opt()
                self.since_best, self.since_growth = 0, 0
                events.append(self._log("widen", expert=i, width=w, params=self.n_params()))
        return events

    # ------------------------------------------------------------------ self-correction and sleep
    def relabel(self, key: str, y) -> int:
        n = self.replay.relabel(key, y)
        if n:
            self._log("relabel", key=key, n=n)
        return n

    def forget(self, key: str) -> int:
        return self.replay.drop(key)

    def consolidate(self, n_samples: int = 200, replay_steps: int = 30) -> dict:
        """Sleep: rehearse from replay, then anchor weights with a diagonal Fisher (EWC)."""
        items = self.replay.sample(n_samples)
        if not items:
            return {"rehearsed": 0}
        X = torch.as_tensor(np.stack([b["x"] for b in items]))
        Y = torch.as_tensor([b["y"] for b in items])
        for _ in range(replay_steps):
            idx = torch.randint(0, len(X), (min(32, len(X)),))
            loss = self.loss_fn(self.logits(X[idx]), Y[idx]).mean()
            self.opt.zero_grad(); loss.backward(); self.opt.step()
        named = self._named()
        fisher = {n: torch.zeros_like(p) for n, p in named}
        for i in range(len(X)):
            self.opt.zero_grad()
            self.loss_fn(self.logits(X[i:i + 1]), Y[i:i + 1]).sum().backward()
            for n, p in named:
                if p.grad is not None:
                    fisher[n] += p.grad.detach() ** 2 / len(X)
        self.ewc_anchor = {n: (p.detach().clone(), fisher[n]) for n, p in named if not n.startswith("wide.")}
        cal = self.recalibrate()
        return self._log("consolidate", rehearsed=len(X), temperature=round(cal, 3))

    def recalibrate(self) -> float:
        """Temperature scaling fitted on the learner's own out-of-sample predictions (made before each example was
        learned), so confidence is corrected against reality rather than against memorized training data."""
        if self.task == "regression" or len(self.calib) < 30:
            return self.temperature
        Y = torch.tensor([y for _, y in self.calib])
        if self.task == "binary":
            out = torch.stack([o.reshape(-1)[0] for o, _ in self.calib])
            score = lambda t: F.binary_cross_entropy_with_logits(out / t, Y.float()).item()  # noqa: E731
        else:
            k = self.head.out_features
            out = torch.stack([F.pad(o, (0, k - o.shape[-1]), value=-1e4) for o, _ in self.calib])
            score = lambda t: F.cross_entropy(out / t, Y.long()).item()  # noqa: E731
        ts = np.geomspace(0.25, 4.0, 33)
        self.temperature = float(ts[int(np.argmin([score(t) for t in ts]))])
        return self.temperature

    def grow_head(self, n_out: int) -> None:
        """Add output rows (new classes) without disturbing existing ones."""
        old = self.head
        if n_out <= old.out_features:
            return
        new = nn.Linear(old.in_features, n_out)
        with torch.no_grad():
            new.weight.zero_(); new.bias.fill_(-2.0)
            new.weight[: old.out_features] = old.weight
            new.bias[: old.out_features] = old.bias
        self.head = new
        self.ewc_anchor = {k: v for k, v in self.ewc_anchor.items() if not k.startswith("head.")}
        self._build_opt()

    def stats(self, window: int = 50) -> dict:
        recent = list(self.losses)[-window:]
        return {"name": self.name, "steps": self.steps, "params": self.n_params(), "experts": self.net.n_experts,
                "widths": [e.width for e in self.net.experts], "recent_loss": round(float(np.mean(recent)), 4) if recent else None,
                "temperature": self.temperature, "routing": self.net.last_routing}

    # ------------------------------------------------------------------ persistence
    def state(self) -> dict:
        return {"widths": [e.width for e in self.net.experts], "n_out": self.head.out_features, "net": self.net.state_dict(),
                "head": self.head.state_dict(), "wide": self.wide.state_dict() if self.wide is not None else None, "steps": self.steps, "temperature": self.temperature,
                "replay": self.replay.items, "replay_seen": self.replay.seen, "curve": self.curve[-2000:], "events": self.events[-500:],
                "ewc": self.ewc_anchor, "dist_stats": self.dist_stats, "best_loss": self.best_loss}

    def load(self, st: dict) -> None:
        widths = st["widths"]
        self.net.experts = nn.ModuleList([Expert(self.net.d_in, w, self.net.d_out) for w in widths])
        self.net.gate_w = nn.ParameterList([nn.Parameter(torch.zeros(self.net.d_in)) for _ in widths])
        self.net.gate_b = nn.ParameterList([nn.Parameter(torch.zeros(1)) for _ in widths])
        self.net.load_state_dict(st["net"])
        self.head = nn.Linear(self.net.d_out, st["n_out"])
        self.head.load_state_dict(st["head"])
        if self.wide is not None and st.get("wide"):
            self.wide.load_state_dict(st["wide"])
        self.steps, self.temperature = st["steps"], st["temperature"]
        self.replay.items, self.replay.seen = st["replay"], st["replay_seen"]
        self.curve, self.events = st["curve"], st["events"]
        self.ewc_anchor, self.dist_stats, self.best_loss = st["ewc"], st["dist_stats"], st["best_loss"]
        self.losses.extend(c["loss"] for c in self.curve[-400:])
        self._build_opt()

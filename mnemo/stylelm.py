"""StyleLM: a language model of how you write, with a vocabulary that grows as you use new words.

A one-layer GRU with tied input and output embeddings. Embedding rows for new words are added once a word has been
seen twice, initialized from the frozen word vectors so a new word starts near its meaning. Trained online on your
own messages; its perplexity on each new message, measured before learning it, is the learning curve. It powers
"ghost text" completion in your voice and the style fingerprint the reply writer mirrors.
"""
from __future__ import annotations

import math
import random
from collections import Counter, deque

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from .text import Encoder, style_features, tokens

SPECIAL = ["<pad>", "<unk>", "<s>", "</s>"]
PAD, UNK, BOS, EOS = range(4)


class _Net(nn.Module):
    def __init__(self, n_vocab: int, dim: int, hidden: int):
        super().__init__()
        self.emb = nn.Embedding(n_vocab, dim)
        self.gru = nn.GRU(dim, hidden, batch_first=True)
        self.proj = nn.Linear(hidden, dim)
        self.bias = nn.Parameter(torch.zeros(n_vocab))

    def forward(self, ids, h=None):
        o, h = self.gru(self.emb(ids), h)
        return self.proj(o) @ self.emb.weight.T + self.bias, h


class StyleLM:
    def __init__(self, enc: Encoder, hidden: int = 160, min_count: int = 2, max_vocab: int = 30000, lr: float = 4e-3, seed: int = 0):
        torch.manual_seed(seed)
        self.enc, self.min_count, self.max_vocab, self.lr = enc, min_count, max_vocab, lr
        self.itos = list(SPECIAL)
        self.stoi = {w: i for i, w in enumerate(self.itos)}
        self.counts: Counter = Counter()
        self.net = _Net(len(self.itos), enc.dim, hidden)
        self.opt = torch.optim.Adam(self.net.parameters(), lr=lr)
        self.recent: deque = deque(maxlen=200)
        self.curve: list[dict] = []
        self.style_ema: dict[str, float] = {}
        self.n_msgs = 0
        self.rng = random.Random(seed)

    @property
    def vocab_size(self) -> int:
        return len(self.itos)

    def n_params(self) -> int:
        return sum(p.numel() for p in self.net.parameters())

    def _grow(self, toks: list[str]) -> list[str]:
        self.counts.update(toks)
        new = [t for t in dict.fromkeys(toks) if t not in self.stoi and self.counts[t] >= self.min_count and len(self.itos) < self.max_vocab]
        if not new:
            return []
        old = self.net
        rows = []
        for t in new:
            self.stoi[t] = len(self.itos)
            self.itos.append(t)
            v, _ = self.enc.word(t) if t[0].isalnum() else (np.random.default_rng(len(self.itos)).standard_normal(self.enc.dim) * 0.1, 1)
            rows.append(torch.as_tensor(np.asarray(v, np.float32)) * 0.5)
        net = _Net(len(self.itos), self.enc.dim, old.gru.hidden_size)
        with torch.no_grad():
            net.load_state_dict({k: v for k, v in old.state_dict().items() if k not in ("emb.weight", "bias")}, strict=False)
            net.emb.weight[: old.emb.num_embeddings] = old.emb.weight
            net.emb.weight[old.emb.num_embeddings:] = torch.stack(rows)
            net.bias[: old.bias.numel()] = old.bias
            net.bias[old.bias.numel():] = old.bias[UNK] - math.log(4)
        self.net = net
        self.opt = torch.optim.Adam(self.net.parameters(), lr=self.lr)
        return new

    def encode(self, text: str) -> list[int]:
        return [BOS] + [self.stoi.get(t, UNK) for t in tokens(text)] + [EOS]

    def _loss(self, seqs: list[list[int]]):
        L = max(len(s) for s in seqs)
        ids = torch.full((len(seqs), L), PAD)
        for i, s in enumerate(seqs):
            ids[i, : len(s)] = torch.tensor(s)
        logits, _ = self.net(ids[:, :-1])
        return F.cross_entropy(logits.reshape(-1, logits.shape[-1]), ids[:, 1:].reshape(-1), ignore_index=PAD)

    @torch.no_grad()
    def perplexity(self, text: str) -> float:
        seq = self.encode(text)
        if len(seq) < 3:
            return float("nan")
        return math.exp(min(float(self._loss([seq])), 20))

    def observe(self, text: str, steps: int = 2) -> dict:
        toks = tokens(text)
        if not toks:
            return {"ppl": None, "new_words": []}
        ppl = self.perplexity(text)  # test before learning
        new = self._grow(toks)
        seq = self.encode(text)
        self.recent.append(seq)
        self.net.train()
        for _ in range(steps):
            batch = [seq] + self.rng.sample(list(self.recent), k=min(7, len(self.recent)))
            loss = self._loss(batch)
            self.opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(self.net.parameters(), 2.0)
            self.opt.step()
        self.net.eval()
        self.n_msgs += 1
        for k, v in style_features(text).items():
            self.style_ema[k] = v if k not in self.style_ema else 0.92 * self.style_ema[k] + 0.08 * v
        self.curve.append({"step": self.n_msgs, "ppl": round(ppl, 2) if ppl == ppl else None, "vocab": self.vocab_size})
        return {"ppl": ppl, "new_words": new}

    @torch.no_grad()
    def next_word_topk(self, prefix_ids: list[int], k: int = 5) -> list[int]:
        logits, _ = self.net(torch.tensor([prefix_ids]))
        lg = logits[0, -1].clone()
        lg[[PAD, UNK, BOS]] = -1e9
        return lg.topk(k).indices.tolist()

    @torch.no_grad()
    def complete(self, prefix: str, max_words: int = 8, temperature: float = 0.7) -> str:
        ids = [BOS] + [self.stoi.get(t, UNK) for t in tokens(prefix)]
        logits, h = self.net(torch.tensor([ids]))
        out = []
        for _ in range(max_words):
            lg = logits[0, -1] / temperature
            lg[[PAD, UNK, BOS]] = -1e9
            nxt = int(torch.multinomial(torch.softmax(lg, -1), 1))
            if nxt == EOS:
                break
            out.append(self.itos[nxt])
            logits, h = self.net(torch.tensor([[nxt]]), h)
        text = ""
        for w in out:
            text += w if (not w[0].isalnum() and w not in "(\"'") else " " + w
        return text

    def fingerprint(self) -> dict:
        s = self.style_ema
        if not s:
            return {}
        top = [w for w, _ in self.counts.most_common(400) if w[0].isalpha() and self.enc.vocab.get(w, 10**9) > 120][:8]
        return {"avg_words": round(s["words"], 1), "emoji_per_msg": round(s["emoji"], 2), "exclaims_per_msg": round(s["exclaim"], 2),
                "questions_per_msg": round(s["question"], 2), "lowercase": round(s["lowercase_start"], 2), "slang": round(s["slang"], 3),
                "formality": round(s["formal"], 3), "signature_words": top}

    def state(self) -> dict:
        return {"itos": self.itos, "counts": dict(self.counts), "net": self.net.state_dict(), "recent": list(self.recent),
                "curve": self.curve[-2000:], "style": self.style_ema, "n": self.n_msgs}

    def load(self, st: dict) -> None:
        self.itos = st["itos"]
        self.stoi = {w: i for i, w in enumerate(self.itos)}
        self.counts = Counter(st["counts"])
        self.net = _Net(len(self.itos), self.enc.dim, self.net.gru.hidden_size)
        self.net.load_state_dict(st["net"])
        self.opt = torch.optim.Adam(self.net.parameters(), lr=self.lr)
        self.recent = deque(st["recent"], maxlen=200)
        self.curve, self.style_ema, self.n_msgs = st["curve"], st["style"], st["n"]

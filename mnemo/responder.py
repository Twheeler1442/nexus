"""Reply writing: candidate generation (offline templates or Claude) and the self-check that blocks candidates
contradicting what MNEMO believes. The personal reward model (learners.RewardLearner) chooses among survivors."""
from __future__ import annotations

import random
import re
from datetime import datetime

from .text import norm_phrase

REL_WORDS = {"dog", "cat", "puppy", "kitten", "bird", "horse"}


def ago(ts: float, now: float) -> str:
    d = (now - ts) / 86400
    if d < 1 / 24:
        return "just now"
    if d < 1:
        return f"{int(d * 24)} hours ago"
    if d < 2:
        return "yesterday"
    if d < 14:
        return f"{int(d)} days ago"
    return datetime.fromtimestamp(ts).strftime("%b %d")


def attribute_phrase(detail: str, obj: str) -> str:
    return {"lives in": f"you live in {obj.title()}", "from": f"you're from {obj.title()}", "works": f"you work as {obj}",
            "is a": f"you're a {obj}", "birthday": f"your birthday is {obj}"}.get(detail, f"your {detail} is {obj}")


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


class OfflineResponder:
    """Template replies built from what was just learned, recalled and predicted. Not a language model: it exists so
    the whole learning loop runs and can be tested with no API key."""

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def answer_memory_query(self, text: str, facts: list[dict], memories: list[dict], now: float) -> str | None:
        low = text.lower()
        m = re.search(r"\b(?:what(?:'s| is)|who(?:'s| is)) my (?P<rel>[a-z]+(?: [a-z]+)??)(?:'s name)?\b", low)
        if m:
            rel = m.group("rel")
            for f in facts:
                if f["kind"] in ("person", "attribute") and f["detail"] == rel:
                    return f"Your {rel} is {f['obj'].title() if f['kind'] == 'person' else f['obj']}." if f["kind"] == "person" else \
                        f"Your {rel} is {f['obj']}."
        if re.search(r"\bwhere do i live\b", low):
            for f in facts:
                if f["detail"] == "lives in":
                    return f"You live in {f['obj'].title()}."
        if re.search(r"\b(?:what do i do|where do i work|what(?:'s| is) my job)\b", low):
            for f in facts:
                if f["detail"] in ("works", "is a"):
                    return _cap(attribute_phrase(f["detail"], f["obj"])) + "."
        if re.search(r"\b(?:what do i (?:like|love)|what do you know about me|tell me about me|what have i told you)\b", low):
            likes = [f["obj"] for f in facts if f["kind"] in ("like", "hobby") and f["status"] == "active"][:5]
            dislikes = [f["obj"] for f in facts if f["kind"] in ("dislike", "pain") and f["status"] == "active"][:4]
            parts = []
            if likes:
                parts.append("you're into " + ", ".join(likes))
            if dislikes:
                parts.append("you could do without " + ", ".join(dislikes))
            return _cap("; ".join(parts)) + "." if parts else "Not much yet. Tell me about your week and I'll start learning."
        if re.search(r"\bwhat do i (?:hate|dislike)\b", low):
            dislikes = [f["obj"] for f in facts if f["kind"] in ("dislike", "pain") and f["status"] == "active"][:5]
            return ("You don't like " + ", ".join(dislikes) + ".") if dislikes else "You haven't told me anything you dislike yet."
        statements = [m for m in memories if "?" not in m["text"]]
        if statements:
            best = statements[0]
            return f"You told me {ago(best['ts'], now)}: \"{best['text']}\""
        return None

    def candidates(self, text: str, obs, actions: list[dict], facts: list[dict], memories: list[dict], forecast: list[dict],
                   fingerprint: dict, now: float, surprises: list[dict]) -> list[dict]:
        ack, extra, question = [], [], None
        for a in actions:
            o = a.get("obj", "")
            if a["action"] == "new" and a.get("kind") in ("like", "hobby"):
                ack.append(f"Noted: you're into {o}.")
            elif a["action"] == "new" and a.get("kind") == "dislike":
                ack.append(f"Noted: {o} is not your thing.")
            elif a["action"] == "new" and a.get("kind") == "pain":
                ack.append(f"Noted: {o} is wearing on you.")
            elif a["action"] == "new" and a.get("kind") == "goal":
                ack.append(f"Goal saved: {o}.")
            elif a["action"] in ("new", "update") and a.get("kind") == "person":
                ack.append(f"Got it: {o.title()} is your {a.get('detail')}.")
            elif a["action"] in ("new", "update") and a.get("kind") == "attribute":
                ack.append("Got it: " + attribute_phrase(a.get("detail", ""), o) + ".")
            elif a["action"] == "reinforce" and a.get("kind") in ("like", "hobby"):
                ack.append(f"{_cap(o)} again. That's a real pattern for you.")
            elif a["action"] == "reinforce" and a.get("kind") in ("pain", "dislike"):
                ack.append(f"{_cap(o)} keeps coming up.")
            elif a["action"] == "supersede":
                ack.append(f"Updated: I had you down as {'liking' if a['kind'] in ('dislike', 'pain') else 'not liking'} {o}. Corrected.")
            elif a["action"] == "retract":
                ack.append(f"My mistake. I've removed {o} from what I thought about you.")
            elif a["action"] == "contest":
                question = f"Earlier you felt the opposite about {o}. Has that changed?"
            elif a["action"] == "forget":
                ack.append(f"Done. I've erased {o} and retrained without it.")
                question = "Anything else you want me to forget?"
        for s in surprises[:1]:
            extra.append(f"I'd have guessed you {'liked' if s['predicted'] > 0.5 else 'disliked'} {s['obj']} ({s['predicted']:.0%}), so that's useful to learn.")
        if obs.correction and not any(a["action"] in ("supersede", "retract") for a in actions):
            ack.insert(0, "Sorry, I got that wrong. I've lowered my confidence in what led me there.")
        answer = self.answer_memory_query(text, facts, memories, now) if (obs.memory_query or obs.question) else None
        if answer:
            ack.insert(0, answer)
        pains = [f["obj"] for f in facts if f["kind"] == "pain" and f["status"] == "active"]
        likes = [f["obj"] for f in facts if f["kind"] in ("like", "hobby") and f["status"] == "active"]
        polar = any(a.get("kind") in ("like", "dislike", "hobby") for a in actions)
        if obs.frustration > 0.5 or (obs.sentiment < -0.4 and not polar):
            msg = "That sounds draining."
            if likes:
                msg += f" Maybe some {self.rng.choice(likes[:3])} later would help."
            extra.append(msg)
        elif obs.sentiment > 0.4 and not polar:
            extra.append("Love that.")
        recall = next((m for m in memories if m["score"] > 0.6 and (m["features"]["similarity"] > 0.7 or m["features"]["keywords"] > 0.35)
                       and "?" not in m["text"] and norm_phrase(m["text"]) != norm_phrase(text)), None)
        if recall and not answer:
            snippet = recall["text"] if len(recall["text"]) < 90 else recall["text"][:87] + "..."
            extra.append(f"That connects to something you said {ago(recall['ts'], now)}: \"{snippet}\"")
        if question is None:
            if obs.frustration > 0.5 and pains:
                question = f"Is {pains[0]} getting any better, or worse?"
            elif forecast and forecast[0]["p"] > 0.35 and "/" in forecast[0]["label"]:
                question = f"Around this time you usually talk about {' '.join(forecast[0]['label'].split(' / ')[:2])}. How's that going?"
            else:
                question = self.rng.choice(["What else is on your mind?", "How are you feeling about it?", "What happened next?"])
        if not ack and not extra:
            ack.append(self.rng.choice(["I'm listening.", "Got it.", "Tell me more."]))
        short = " ".join(ack[:2]) or extra[0]
        medium = " ".join((ack + extra)[:3])
        asking = " ".join((ack + extra)[:2] + [question])
        cands = [{"text": short, "style": "short"}, {"text": medium, "style": "medium"}, {"text": asking, "style": "question"}]
        if fingerprint.get("emoji_per_msg", 0) > 0.3:
            cands.append({"text": medium + " " + self.rng.choice(["🙂", "🔥", "👍", "😅"]), "style": "emoji"})
        seen, out = set(), []
        for c in cands:
            if c["text"] not in seen:
                seen.add(c["text"])
                out.append(c)
        return out


def llm_context(facts: list[dict], memories: list[dict], fingerprint: dict, forecast: list[dict], now: float, actions: list[dict],
                taste_hint: str) -> str:
    likes = [f"{f['obj']} ({f['confidence']:.2f})" for f in facts if f["kind"] in ("like", "hobby") and f["status"] == "active"][:10]
    dislikes = [f"{f['obj']} ({f['confidence']:.2f})" for f in facts if f["kind"] == "dislike" and f["status"] == "active"][:8]
    pains = [f["obj"] for f in facts if f["kind"] == "pain" and f["status"] == "active"][:5]
    people = [f"{f['detail']}: {f['obj']}" for f in facts if f["kind"] == "person"][:8]
    attrs = [f"{f['detail']}: {f['obj']}" for f in facts if f["kind"] == "attribute"][:8]
    contested = [f["obj"] for f in facts if f["status"] == "contested"][:3]
    mem = [f"- ({ago(m['ts'], now)}) {m['text']}" for m in memories[:5]]
    lines = [f"Likes: {', '.join(likes) or 'unknown'}", f"Dislikes: {', '.join(dislikes) or 'unknown'}", f"Pain points: {', '.join(pains) or 'none known'}",
             f"People and pets: {', '.join(people) or 'none known'}", f"About them: {', '.join(attrs) or 'nothing yet'}",
             f"Contested beliefs (ask about these): {', '.join(contested) or 'none'}",
             f"Just learned this turn: {', '.join(a['action'] + ' ' + a.get('obj', '') for a in actions) or 'nothing'}",
             f"Their writing style: {fingerprint}", f"Likely topics now: {', '.join(f['label'] for f in forecast[:3])}",
             f"Reply preferences learned from their ratings: {taste_hint}", "Relevant memories:", *mem]
    return "\n".join(lines)


CLAIM = re.compile(r"\byou(?:'re| are)? (?P<verb>love|like|enjoy|adore|really like|are into|'re into|hate|dislike|can't stand|don't like)\s+"
                   r"(?P<obj>[a-z][a-z \-]{1,40}?)(?=[.,!?]|\s+(?:and|but|so)\b|$)", re.I)


def self_check(candidate: str, facts: list[dict]) -> str | None:
    """Return a reason if the candidate asserts a preference that contradicts an active belief."""
    beliefs = {}
    for f in facts:
        if f["kind"] in ("like", "hobby", "dislike", "pain") and f["status"] == "active":
            beliefs[f["norm"]] = 1 if f["kind"] in ("like", "hobby") else -1
    for m in CLAIM.finditer(candidate.lower()):
        pos = m.group("verb") in ("love", "like", "enjoy", "adore", "really like", "are into", "'re into")
        o = norm_phrase(m.group("obj"))
        b = beliefs.get(o)
        if b is not None and (b > 0) != pos:
            return f"says you {'like' if pos else 'dislike'} {o}, but I believe the opposite"
    return None

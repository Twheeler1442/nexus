"""Candidate-fact extraction (inherited from MNEMO): turn a message into observations about the person.

RuleExtractor works offline with no model calls: patterns for likes, dislikes, hobbies, pain points, goals, people,
pets and personal details, a small valence lexicon with negation, a frustration score, and detectors for
corrections, forget requests and questions about memory. In NEXUS its output is only ever a candidate: every fact
goes to the review queue unless the user's capture settings say otherwise.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .text import EMOJI, SLANG, words

STOP = (
    r"(?=\s+(?:and then|and (?:my|i|i'm|we|our)\b|but|because|so|when|though|although|since|while|if|lol|haha|lmao|tbh|ngl|honestly|right now|today|tonight|lately|"
    r"these days)\b|[.!?;]|,(?!\s*[a-z0-9])|$)"
)
OBJ = r"(?P<obj>[a-z0-9][a-z0-9 ,'&\-]{1,60}?)"
DET = re.compile(r"^(?:the|a|an|my|some|any|all|doing|going|to|being)\s+")
TRAIL = re.compile(
    r"\s+(?:anymore|any more|now|lately|these days|again|too|either|at all|so much|a lot|either way|though|this week|"
    r"this morning|today|tonight|this year|this month|right now|all day|every day)$"
)
CLAUSE = re.compile(r"\s+(?:is|are|was|were|keeps|keep|has|have|just|never|always|won't|didn't|doesn't)\b.*$")
ANYMORE = re.compile(r"\b(?:anymore|any more|no longer|these days|now|nowadays|lately)\b")

POS = {
    "love",
    "loved",
    "like",
    "liked",
    "enjoy",
    "enjoyed",
    "great",
    "amazing",
    "awesome",
    "good",
    "best",
    "fun",
    "happy",
    "excited",
    "glad",
    "nice",
    "fantastic",
    "perfect",
    "beautiful",
    "favorite",
    "favourite",
    "relaxing",
    "peaceful",
    "proud",
    "win",
    "won",
    "incredible",
    "wonderful",
    "cool",
    "chill",
    "thanks",
    "thank",
    "yay",
    "stoked",
    "pumped",
    "fire",
}
NEG = {
    "hate",
    "hated",
    "dislike",
    "awful",
    "terrible",
    "worst",
    "bad",
    "annoying",
    "annoyed",
    "angry",
    "sad",
    "tired",
    "stressed",
    "stress",
    "stressful",
    "frustrated",
    "frustrating",
    "boring",
    "bored",
    "sick",
    "ugh",
    "exhausted",
    "broke",
    "broken",
    "fail",
    "failed",
    "failing",
    "late",
    "pain",
    "hurts",
    "lonely",
    "anxious",
    "worried",
    "dreading",
    "sucks",
    "miserable",
    "overwhelmed",
    "furious",
    "disappointed",
    "upset",
    "rough",
    "brutal",
    "nightmare",
}
NEGATORS = {"not", "never", "no", "don't", "dont", "didn't", "isn't", "wasn't", "can't", "cannot", "won't", "hardly"}
FRUSTRATION = re.compile(
    r"\b(?:ugh|again|so annoying|sick of|tired of|fed up|can't deal|cannot deal|keeps? (?:breaking|failing|happening|crashing)|"
    r"driving me (?:crazy|nuts)|stressing me out|killing me|over it|wtf|ffs)\b|!!+|\b[A-Z]{3,}\b"
)

LIKE = [
    r"\bi (?:really |absolutely |totally |just |still |actually |kinda |kind of |do )?(?:love|like|enjoy|adore|dig)\s+" + OBJ + STOP,
    r"\bi(?:'m| am) (?:really |so |totally |actually )?(?:into|obsessed with|a (?:big |huge )?fan of|hooked on|addicted to)\s+" + OBJ + STOP,
    r"\b(?:can't|cannot) get enough of\s+" + OBJ + STOP,
    r"\bmy favou?rite (?:thing|hobby|food|band|sport|show|movie|game|team|place|snack|drink|book|artist|music|genre|season)? ?is\s+" + OBJ + STOP,
    r"\b" + OBJ + r" (?:is|are) (?:my favou?rite|the best|amazing|awesome|life|everything)\b",
]
DISLIKE = [
    r"\bi (?:really |absolutely |totally |just |honestly |actually |kinda |kind of )?(?:hate|dislike|despise|loathe|detest)\s+" + OBJ + STOP,
    r"\bi (?:really |just |honestly |actually )?(?:can't|cannot|could not|couldn't) stand\s+" + OBJ + STOP,
    r"\bi (?:really |just |honestly |actually )?(?:don't|do not|dont) (?:like|love|enjoy)\s+" + OBJ + STOP,
    r"\bi(?:'m| am) (?:not a fan of|over|done with|so over|sick of|tired of)\s+" + OBJ + STOP,
    r"\b" + OBJ + r" (?:sucks|is the worst|are the worst|is terrible|is awful|drives me (?:crazy|nuts))\b",
]
HOBBY = [
    r"\b(?:i|we) (?:went|go|going|love going|usually go|was out) (?P<obj>[a-z]+ing)\b",
    r"\bspent (?:the|my|all) (?:morning|afternoon|evening|day|weekend|night) (?P<obj>[a-z]+ing)\b",
    r"\bi(?:'m| am) (?:learning|training for|practicing|getting into|taking up)\s+" + OBJ + STOP,
    r"\bmy hobby is\s+" + OBJ + STOP,
    r"\bmy hobbies are\s+" + OBJ + STOP,
]
PAIN = [
    r"\b" + OBJ + r" (?:is|are|has been|have been|keeps|keep) (?:stressing me out|killing me|driving me (?:crazy|nuts)|a nightmare|exhausting me|so stressful)",
    r"\b(?:struggling|dealing|fighting|stuck) with\s+" + OBJ + STOP,
    r"\b(?:frustrated|stressed|annoyed|worried|anxious) (?:about|with|by|over)\s+" + OBJ + STOP,
    r"\bi(?:'m| am) dreading\s+" + OBJ + STOP,
    r"\b(?:sick|tired) of\s+" + OBJ + STOP,
    r"\bugh,?\s+(?:the |my |more |another )?(?P<obj>[a-z][a-z ]{2,30}?) again\b",
]
GOAL = [r"\b(?:i want to|i wanna|my goal is to|i(?:'m| am) trying to|i(?:'m| am) planning to|i hope to|i need to start)\s+" + OBJ + STOP]
REL = (
    r"(?P<rel>sister|brother|mom|mother|dad|father|wife|husband|partner|girlfriend|boyfriend|son|daughter|best friend|friend|"
    r"boss|manager|coworker|roommate|grandma|grandpa|aunt|uncle|cousin|kid|baby|dog|cat|puppy|kitten|bird|horse)"
)
PERSON = [
    r"\bmy " + REL + r"(?:'s name is|,? named|,? called| is named| is called)\s+(?P<obj>[A-Za-z][a-z]+)",
    r"\b(?P<obj>[A-Z][a-z]+),? (?i:my) " + REL + r"\b",
    r"\b(?i:my) " + REL + r" (?P<obj>[A-Z][a-z]+)\b",
]
ATTR = [
    (r"\bi live in\s+(?P<obj>[A-Za-z][A-Za-z .'\-]{1,40}?)" + STOP, "lives in"),
    (r"\bi(?:'m| am) from\s+(?P<obj>[A-Za-z][A-Za-z .'\-]{1,40}?)" + STOP, "from"),
    (r"\bi work (?:as|at|for|in)\s+(?P<obj>[A-Za-z0-9][A-Za-z0-9 .&'\-]{1,40}?)" + STOP, "works"),
    (r"\bi(?:'m| am) an? (?P<obj>[a-z]+ (?:engineer|developer|scientist|analyst|teacher|nurse|designer|manager|student|writer|doctor|lawyer))\b", "is a"),
    (r"\bmy birthday is (?:on |in )?(?P<obj>[A-Za-z0-9 ]{3,20}?)" + STOP, "birthday"),
    (r"\bmy (?P<rel>[a-z]+(?: [a-z]+)?) is (?P<obj>[A-Za-z0-9][A-Za-z0-9 '\-]{1,30}?)" + STOP, "attr"),
]
CORRECTION = re.compile(
    r"^\s*(?:no+|nope|wrong|incorrect|not really|that's not|thats not|that is not|that's wrong|thats wrong|actually,? no)\b|"
    r"\b(?:that's|that is|thats) (?:wrong|not (?:right|true|what i said))\b|\bi never said\b|\byou(?:'re| are) wrong\b|"
    r"\byou got (?:it|that) wrong\b|\bnot anymore\b",
    re.I,
)
RETRACT = re.compile(r"\bi (?:never|didn't|did not|never once) (?:said|say|told you) (?:that )?i (?P<rel>like|love|enjoy|hate|dislike|liked|loved)d? " + OBJ + STOP)
FORGET = re.compile(r"\b(?:forget|delete|erase|remove) (?:that |about |what i said about |everything about |the fact that )?(?P<obj>[^.?!]{2,80})", re.I)
MEMQ = re.compile(
    r"\b(?:what(?:'s| is| are) my|who(?:'s| is) my|do you (?:remember|know)|what do you know about me|what do i (?:like|love|hate)|"
    r"tell me about me|what have i told you|remind me|where do i)\b",
    re.I,
)


@dataclass
class Fact:
    kind: str  # like, dislike, hobby, pain, goal, person, attribute
    obj: str  # what it is about
    valence: float  # +1 likes, -1 dislikes, 0 neutral
    confidence: float
    detail: str = ""  # relation for people, attribute name for attributes
    explicit_change: bool = False


@dataclass
class Observation:
    facts: list[Fact] = field(default_factory=list)
    sentiment: float = 0.0
    frustration: float = 0.0
    correction: bool = False
    forget: str | None = None
    memory_query: bool = False
    question: bool = False
    source: str = "rules"

    def to_dict(self) -> dict:
        return asdict(self)


FILLER_WORDS = SLANG | {
    "honestly",
    "literally",
    "seriously",
    "really",
    "just",
    "like",
    "so",
    "well",
    "oh",
    "ok",
    "okay",
    "anyway",
    "anyways",
    "actually",
    "basically",
    "totally",
    "hmm",
    "man",
    "wow",
    "also",
}


CLAUSE_START = {
    "it",
    "it's",
    "its",
    "that",
    "that's",
    "this",
    "which",
    "they",
    "they're",
    "i",
    "i'm",
    "you",
    "we",
    "he",
    "she",
    "there",
    "but",
    "because",
    "so",
    "especially",
    "except",
    "not",
    "although",
    "my",
    "your",
    "our",
    "his",
    "her",
}


def _strip_filler(ws: list[str]) -> list[str]:
    """Drop discourse markers at either end: 'haha tacos' -> 'tacos', 'hockey lol' -> 'hockey'."""
    while ws and ws[0] in FILLER_WORDS:
        ws = ws[1:]
    while ws and ws[-1] in FILLER_WORDS:
        ws = ws[:-1]
    return ws


def _clean(obj: str, max_words: int = 4) -> list[str]:
    obj = obj.strip(" '-").lower()
    for _ in range(3):
        obj = DET.sub("", obj)
    parts = re.split(r",\s*(?:and\s+|or\s+)?|\s+(?:and|or|&)\s+", obj)
    out = []
    for k, p in enumerate(parts):
        pw = p.split()
        if pw and pw[0] in {"how", "what", "when", "why", "where", "who", "whatever", "whenever"}:
            break  # "i love how you remember things" is about the conversation, not a taste
        if k and pw and (pw[0] in CLAUSE_START or set(pw) & {"is", "are", "was", "were", "has", "have"}):
            break  # "jazz, it's so relaxing" or "hockey and my dog's name is mochi": the list ended
        p = DET.sub("", p.strip(" '-"))
        for _ in range(2):
            p = TRAIL.sub("", p)
        ws = _strip_filler(p.split())
        if 0 < len(ws) <= max_words and not set(ws) <= {"it", "that", "this", "them", "you", "him", "her", "me", "everything", "things", "stuff", "so", "much"}:
            out.append(" ".join(ws))
    return out


def valence(text: str) -> float:
    ws = words(text)
    score, n = 0.0, 0
    for i, w in enumerate(ws):
        s = 1.0 if w in POS else -1.0 if w in NEG else 0.0
        if s == 0:
            continue
        if any(x in NEGATORS for x in ws[max(0, i - 3) : i]):
            s = -0.7 * s
        if i > 0 and ws[i - 1] in {"so", "really", "very", "super", "extremely", "absolutely", "totally"}:
            s *= 1.4
        score += s
        n += 1
    if "!" in text and score:
        score *= 1.15
    return max(-1.0, min(1.0, score / max(n, 1) * min(1.0, 0.5 + 0.25 * n)))


class RuleExtractor:
    def __call__(self, text: str) -> Observation:
        raw = text
        text = EMOJI.sub(" ", text).strip()
        low = text.lower().replace("’", "'")
        obs = Observation(sentiment=valence(text), question="?" in text or bool(re.match(r"^(?:what|who|where|when|why|how)\b(?!')", low.strip())))
        frus = FRUSTRATION.findall(raw)
        obs.frustration = min(1.0, 0.35 * len(frus) + max(0.0, -obs.sentiment) * 0.5)
        obs.correction = bool(CORRECTION.search(low))
        m = FORGET.search(text)
        if m and re.search(r"\b(?:forget|delete|erase)\b", low):
            obs.forget = m.group("obj").strip()
        obs.memory_query = bool(MEMQ.search(low))
        change = bool(ANYMORE.search(low)) or obs.correction or bool(re.search(r"\b(?:actually|now|changed my mind|turns out|over|done with)\b", low))
        seen = set()

        def add(kind, obj, val, conf, detail=""):
            for o in _clean(obj, 8 if kind in ("attribute", "goal") else 6 if kind == "pain" else 4):
                key = (kind, o, detail)
                if key not in seen and len(o) > 1:
                    seen.add(key)
                    obs.facts.append(Fact(kind, o, val, conf, detail, change and kind in {"like", "dislike"}))

        for m in RETRACT.finditer(low):  # "I never said I like opera": withdraw a belief, assert nothing new
            for o in _clean(m.group("obj")):
                obs.facts.append(Fact("retract", o, 0.0, 0.9, "like" if m.group("rel").startswith(("l", "e")) else "dislike", True))
                seen.add(("like", o, ""))
                seen.add(("dislike", o, ""))
        if obs.forget:
            return obs
        if not obs.question or "i " in low:
            for pat in DISLIKE:
                for m in re.finditer(pat, low):
                    add("dislike", m.group("obj"), -1.0, 0.8)
            disliked = {f.obj for f in obs.facts}
            for pat in LIKE:
                for m in re.finditer(pat, low):
                    if not re.search(r"\b(?:don't|do not|dont|never|not|said)\s+(?:\w+\s+)?(?:i\s+)?(?:\w+\s+)?$", low[: m.start("obj")][-30:]):
                        for o in _clean(m.group("obj")):
                            if o not in disliked:
                                add("like", o, 1.0, 0.75)
            for pat in HOBBY:
                for m in re.finditer(pat, low):
                    add("hobby", m.group("obj"), 1.0, 0.6)
            for pat in PAIN:
                for m in re.finditer(pat, low):
                    add("pain", CLAUSE.sub("", m.group("obj")), -1.0, 0.65 + 0.2 * obs.frustration)
            for pat in GOAL:
                for m in re.finditer(pat, low):
                    add("goal", m.group("obj"), 0.5, 0.6)
            for pat in PERSON:
                for m in re.finditer(pat, text if "(?P<obj>[A-Z]" in pat else low):
                    name = m.group("obj")
                    if name.lower() not in {"is", "was", "and", "the", "has", "just", "said", "got", "always", "never"}:
                        add("person", name.lower(), 0.0, 0.85, m.group("rel").lower())
            for pat, attr in ATTR:
                for m in re.finditer(pat, low):
                    detail = m.group("rel") if attr == "attr" else attr
                    first = m.group("obj").split()[0]
                    if attr == "attr" and (
                        detail.split()[-1] in {"boss", "job", "day", "life", "week", "back", "head", "car", "phone", "internet", "code"}
                        or any(f.detail == detail for f in obs.facts)
                        or first.endswith("ing")
                        or first in POS | NEG
                        or first in {"so", "too", "very", "really", "always", "never", "not", "the", "a", "being", "getting"}
                        or len(m.group("obj").split()) > 3
                    ):
                        continue
                    add("attribute", m.group("obj"), 0.0, 0.8, detail)
        # pain points also come from strongly negative, frustrated statements about a liked/neutral thing
        return obs

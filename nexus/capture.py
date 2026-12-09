"""Turning text into stored memory and profile facts.

Two jobs. When you ask NEXUS to save something ("add all of this to memory", "remember that ...", "save this to my
profile"), the content is split into items that are written to the memory table at once (you asked, so that is consent)
and "Key: value" lines become proposed profile facts for the review queue. When a chatbot tells NEXUS what it knows
about you (Learn about me), its reply is parsed the same way, line by line.
"""

from __future__ import annotations

import re

SAVE = re.compile(
    r"(?:^|[\s,.;:!?])(?:please\s+)?(?:add|save|store|put|keep|log|write|record|commit|remember|memori[sz]e)\b[^.\n]{0,60}?"
    r"\b(?:to|in|into|on|as)\s+(?:my\s+|your\s+|the\s+|nexus(?:'s)?\s+)?(?:long[- ]term\s+)?(?:memory|memories|profile|database|db|notes|storage)\b",
    re.I,
)
REMEMBER = re.compile(r"^\s*(?:please\s+)?(?:remember|note|save)(?: that|:)\s+(?P<what>.{3,4000})$", re.I | re.S)

CATEGORY_WORDS = [
    ("relationships", r"\b(partner|wife|husband|girlfriend|boyfriend|family|friend|kids?|son|daughter|mother|father|mom|dad|brother|sister|dog|cat|pet)\b"),
    ("work", r"\b(job|work|career|role|employer|company|team|project|boss|manager|client|skills?|certifications?|degree|resume)\b"),
    ("goals", r"\b(goals?|aims?|plans?|ambitions?|wants? to|aspirations?|targets?)\b"),
    ("communication", r"\b(communicat\w*|style|tone|feedback|writing|language|prefers? (?:short|long|direct))\b"),
    ("constraints", r"\b(stressors?|avoid\w*|dislikes?|limits?|constraints?|frustrat\w*|deal[- ]?breakers?|pet peeves?)\b"),
    ("lifestyle", r"\b(routines?|sleep|diet|exercise|training|schedule|habits?|mornings?|weekends?|thrives?)\b"),
    ("interests", r"\b(hobb\w+|interests?|enjoys?|likes?|loves?|passions?|fan of|reads?|music|games?)\b"),
]
CATEGORIES = {"identity", "communication", "interests", "goals", "work", "lifestyle", "relationships", "constraints"}


def guess_category(text: str) -> str:
    low = text.lower()
    for cat, pat in CATEGORY_WORDS:
        if re.search(pat, low):
            return cat
    return "identity"


def clean(line: str) -> str:
    line = re.sub(r"^\s*(?:[-*•▪◦>]+|\d+[.)])\s*", "", line)
    line = line.replace("**", "").replace("__", "").strip()
    return re.sub(r"\s+", " ", line)


def directive_removed(text: str) -> str:
    """The content of a save request, without the request itself ("add all of this to memory:")."""
    m = REMEMBER.match(text)
    if m:
        return m.group("what").strip()
    lines = text.strip().splitlines()
    if lines and SAVE.search(lines[0]) and len(lines) > 1:
        rest = SAVE.split(lines[0], maxsplit=1)
        head = rest[-1] if len(rest) > 1 else ""
        head = re.sub(r"^[\s:#.,-]+", "", re.sub(r"(?i)^(?:this|that|these|all of this|the following|it|everything)\b", "", head.strip())).strip()
        return "\n".join(([head] if len(head) > 12 else []) + lines[1:]).strip()
    one = SAVE.sub(" ", text, count=1).strip()
    return re.sub(r"(?i)^(?:all of this|this|that|these|the following|everything)\b[\s:,-]*", "", one).strip(" :#.-")


def items(text: str) -> list[str]:
    """Split saved content into memory items: one per line or bullet, sentences when it is one paragraph."""
    lines = [clean(x) for x in text.splitlines()]
    lines = [x for x in lines if len(x) >= 4 and not re.fullmatch(r"[#=*_\-\s]+", x)]
    if len(lines) <= 1 and lines:
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-Z])", lines[0]) if len(p.strip()) >= 4]
        lines = parts if len(parts) > 1 else lines
    out, seen = [], set()
    for x in lines:
        if x.lower() not in seen:
            seen.add(x.lower())
            out.append(x[:2000])
    return out[:200]


KV = re.compile(r"^(?P<key>[A-Za-z][^:|]{1,48}?)\s*(?:\([^)]{0,40}\))?\s*[:=]\s*(?P<value>.{2,800})$")
PIPE = re.compile(r"^(?P<cat>[A-Za-z_ ]{3,20})\s*\|\s*(?P<key>[^|]{2,60})\s*\|\s*(?P<value>.{2,800})$")


def facts(lines: list[str]) -> list[tuple[str, str, str]]:
    """(category, key, value) from 'category | key | value' or 'Key: value' lines."""
    out = []
    for raw in lines:
        x = clean(raw)
        m = PIPE.match(x)
        if m:
            cat = m.group("cat").strip().lower().replace(" ", "_")
            out.append((cat if cat in CATEGORIES else guess_category(x), m.group("key").strip().lower(), m.group("value").strip()))
            continue
        m = KV.match(x)
        if m and len(m.group("key").split()) <= 6:
            key = m.group("key").strip().lower()
            out.append((guess_category(key + " " + m.group("value")), key, m.group("value").strip()))
    return out


LEARN_PROMPT = (
    "I'm setting up my personal assistant app, NEXUS, and want it to know me the way you do. Tell me everything you know "
    "or remember about me from our past conversations and your memory that would help it: who I am, my work and projects, "
    "goals, skills, preferences and communication style, routines, interests, the people in my life, and anything I avoid. "
    "Write one fact per line as: category | key | value. Use these categories: identity, work, goals, interests, "
    "communication, lifestyle, relationships, constraints. Only include what you actually know about me; do not guess."
)

"""Simulated users with known ground truth.

Each persona has hidden tastes (category affinities plus item-level noise), recurring stressors, personal facts,
a daily rhythm of topics, a writing style and a taste in replies. It talks to MNEMO for a number of days, rates
some replies, flips its opinion on two things late in the run (saying so explicitly), and asks memory questions.
Interests arrive in chapters: the persona talks about four areas of life at first and opens the others later, the way
people pick up new hobbies, so the learners meet inputs unlike anything they have seen and have a reason to grow.
Because the truth is known, every learned belief and prediction can be scored, including on items the persona
never mentions.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

CATEGORIES = {
    "outdoors": ["hiking", "trail running", "camping", "kayaking", "rock climbing", "fishing", "skiing", "snowboarding", "mountain biking", "surfing"],
    "music": ["jazz", "metal", "country music", "hip hop", "classical music", "techno", "punk rock", "opera", "indie rock", "reggae"],
    "food": ["sushi", "tacos", "pizza", "ramen", "barbecue", "salad", "curry", "burgers", "pho", "dumplings"],
    "tech": ["coding", "gaming", "robotics", "crypto", "gadgets", "machine learning", "3d printing", "linux", "virtual reality", "drones"],
    "arts": ["painting", "photography", "writing", "poetry", "knitting", "pottery", "drawing", "sculpting", "calligraphy", "woodworking"],
    "sports": ["hockey", "football", "basketball", "soccer", "baseball", "tennis", "golf", "boxing", "formula one", "volleyball"],
    "social": ["parties", "concerts", "nightclubs", "karaoke", "board games", "trivia nights", "festivals", "dinner parties", "bowling", "dancing"],
    "screen": ["horror movies", "anime", "reality tv", "documentaries", "sitcoms", "science fiction", "true crime", "cartoons", "dramas", "game shows"],
}
CHORES = ["meetings", "traffic", "emails", "paperwork", "laundry", "commuting", "taxes", "deadlines", "my landlord", "slow internet",
          "insomnia", "back pain", "grocery shopping", "my inbox"]
DOGS = ["Biscuit", "Luna", "Maple", "Rocket", "Pepper", "Ziggy", "Nova", "Bruno", "Olive", "Mochi"]
NAMES = ["Emma", "Noah", "Ava", "Liam", "Mia", "Lucas", "Zoe", "Ethan", "Ruby", "Owen"]
CITIES = ["Denver", "Austin", "Seattle", "Boston", "Chicago", "Portland", "Phoenix", "Atlanta"]
JOBS = ["data scientist", "software engineer", "nurse", "teacher", "graphic designer", "civil engineer"]
SIGNATURES = ["lol", "tbh", "honestly", "ngl", "haha", "literally", "dude", "fr"]
EMOJI = ["😅", "🔥", "😂", "🙃", "😤", "🙌", "💀", "👍"]

LIKE_T = ["i love {x}", "{x} is the best", "can't get enough of {x}", "i'm really into {x}", "i really enjoy {x}", "{x} is my favorite",
          "i'm a huge fan of {x}"]
LIKE_ING = ["went {x} this morning", "spent the afternoon {x}", "went {x} again, so good"]
DISLIKE_T = ["i can't stand {x}", "i really hate {x}", "{x} is the worst", "i'm not a fan of {x}", "i don't like {x}", "{x} sucks"]
PAIN_T = ["ugh {p} again", "{p} is stressing me out", "so tired of {p}", "{p} is killing me today", "struggling with {p} this week",
          "frustrated with {p} today"]
FLIP_T = ["actually i don't like {x} anymore", "i'm over {x} now, can't stand it", "honestly i'm done with {x}"]
FILLER = ["long day today", "what a week", "not much going on", "just got home", "coffee first", "weather is weird today"]


@dataclass
class Persona:
    seed: int
    rng: random.Random = field(init=False, repr=False)

    def __post_init__(self):
        r = self.rng = random.Random(self.seed)
        self.affinity = {c: r.gauss(0, 1.1) for c in CATEGORIES}
        self.score = {i: self.affinity[c] + r.gauss(0, 0.6) for c, items in CATEGORIES.items() for i in items}
        self.category = {i: c for c, items in CATEGORIES.items() for i in items}
        polar = [i for i, s in self.score.items() if abs(s) > 0.35]
        r.shuffle(polar)
        cut = int(len(polar) * 0.55)
        self.mentioned, self.held_out = polar[:cut], polar[cut:]
        self.pains = r.sample(CHORES, 3)
        self.dog, self.sister, self.sister_city = r.choice(DOGS), r.choice(NAMES), r.choice(CITIES)
        self.job, self.home = r.choice(JOBS), r.choice([c for c in CITIES if c != self.sister_city])
        self.casual = r.random() < 0.65
        self.signatures = r.sample(SIGNATURES, 2) if self.casual else []
        self.emoji_rate = r.choice([0.0, 0.0, 0.25, 0.5]) if self.casual else 0.0
        self.taste = {"short": r.choice([1, -1]), "question": r.choice([1, -1, 0]), "emoji": r.choice([1, -1]) if self.emoji_rate else -1}
        likes = sorted((i for i in self.mentioned if self.score[i] > 0), key=lambda i: -self.score[i])
        self.flips = likes[:2] if len(likes) >= 4 else []
        # daily rhythm: which kinds of message are likely at which hour
        areas = [c for c in CATEGORIES if c != "food"]
        r.shuffle(areas)
        self.chapters = [areas[:3], areas[3:4], areas[4:5], areas[5:]]  # food is always open
        self.open = set(self.chapters[0]) | {"food"}
        self.rhythm = {"morning": {"pain": 0.6, "food": 0.1, "filler": 0.3}, "noon": {"food": 0.5, "pain": 0.2, "item": 0.3},
                       "evening": {"item": 0.75, "filler": 0.1, "pain": 0.15}, "weekend": {"item": 0.85, "food": 0.1, "filler": 0.05}}

    def truth(self, item: str, flipped: bool) -> int:
        s = self.score[item]
        if flipped and item in self.flips:
            s = -abs(s)
        return int(s > 0)

    def render(self, text: str) -> str:
        r = self.rng
        if self.casual:
            if self.signatures and r.random() < 0.35:
                sig = r.choice(self.signatures)
                text = f"{sig} {text}" if r.random() < 0.4 else f"{text} {sig}"
            if r.random() < self.emoji_rate:
                text += " " + r.choice(EMOJI)
            return text
        text = text[0].upper() + text[1:]
        text = text.replace(" i ", " I ").replace("i'm", "I'm").replace("can't", "cannot").replace("don't", "do not")
        return text + ("." if text[-1] not in ".!?" else "")


def message_for(p: Persona, kind: str, flipped: bool) -> tuple[str, dict]:
    r = p.rng
    if kind == "item":
        x = r.choice([i for i in p.mentioned if p.category[i] in p.open] or p.mentioned)
        liked = p.truth(x, flipped)
        if liked:
            t = r.choice(LIKE_ING) if x.endswith("ing") and " " not in x and r.random() < 0.35 else r.choice(LIKE_T)
        else:
            t = r.choice(DISLIKE_T)
        return p.render(t.format(x=x)), {"kind": "item", "item": x, "liked": liked, "category": p.category[x]}
    if kind == "food":
        foods = [i for i in p.mentioned if p.category[i] == "food"] or CATEGORIES["food"][:1]
        x = r.choice(foods)
        liked = p.truth(x, flipped) if x in p.score else 1
        t = r.choice(LIKE_T if liked else DISLIKE_T)
        return p.render(t.format(x=x)), {"kind": "item", "item": x, "liked": liked, "category": "food"}
    if kind == "pain":
        x = r.choice(p.pains)
        return p.render(r.choice(PAIN_T).format(p=x)), {"kind": "pain", "item": x}
    if kind == "dogref":
        return p.render(f"{p.dog} chewed my shoe again"), {"kind": "filler"}
    return p.render(r.choice(FILLER)), {"kind": "filler"}


FACT_MSGS = lambda p: [  # noqa: E731
    (f"my dog's name is {p.dog}", "dog", p.dog.lower()),
    (f"my sister {p.sister} lives in {p.sister_city}", "sister", p.sister.lower()),
    (f"i work as a {p.job}", "works", p.job),
    (f"i live in {p.home}", "lives in", p.home.lower()),
]
PROBES = {"dog": "what's my dog's name?", "sister": "who's my sister?", "lives in": "where do i live?"}


def conversation(p: Persona, days: int = 60, start: float = 1767225600.0, per_day: tuple = (4, 8), flip_day: int | None = None):
    """Yields (ts, text, meta) in time order. start = 2026-01-01 00:00 UTC."""
    r = p.rng
    flip_day = flip_day if flip_day is not None else int(days * 0.7)
    facts = FACT_MSGS(p)
    opens = {int(days * f): k for k, f in ((1, 0.3), (2, 0.45), (3, 0.6))}
    for d in range(days):
        if d in opens:
            p.open |= set(p.chapters[opens[d]])
        weekend = (d + 3) % 7 >= 5  # 2026-01-01 is a Thursday
        n = r.randint(*per_day)
        hours = sorted(r.choice([7.5, 8.2, 12.3, 18.5, 19.4, 20.6, 21.3, 10.0, 15.0] if not weekend else [10, 11.5, 14, 16, 19, 21]) + r.random() * 0.8
                       for _ in range(n))
        for k, h in enumerate(hours):
            ts = start + d * 86400 + h * 3600
            if d < 4 and k == 0:
                text, slot, val = facts[d]
                yield ts, p.render(text), {"kind": "fact", "slot": slot, "value": val}
                continue
            if d == flip_day and k == 0 and p.flips:
                for x in p.flips:
                    yield ts, p.render(p.rng.choice(FLIP_T).format(x=x)), {"kind": "flip", "item": x, "liked": 0}
                    ts += 300
                continue
            if d > 20 and r.random() < 0.04:
                slot = r.choice(list(PROBES))
                yield ts, PROBES[slot], {"kind": "probe", "slot": slot}
                continue
            if d > 5 and r.random() < 0.03:
                yield ts, *message_for(p, "dogref", d >= flip_day)
                continue
            mode = "weekend" if weekend else "morning" if h < 10.5 else "noon" if h < 14 else "evening"
            kinds, w = zip(*p.rhythm[mode].items())
            kind = r.choices(kinds, w)[0]
            yield ts, *message_for(p, kind, d >= flip_day)


def rate(p: Persona, reply: str, rng: random.Random) -> int:
    """The persona's taste in replies: length, questions, emoji, plus noise."""
    words = len(reply.split())
    u = p.taste["short"] * (1 if words <= 12 else -1)
    u += 0.7 * p.taste["question"] * (1 if reply.rstrip().endswith("?") else -1)
    has_emoji = any(e in reply for e in "🙂🔥👍😅")
    u += 0.5 * p.taste["emoji"] * (1 if has_emoji else -1)
    u += rng.gauss(0, 0.6)
    return 1 if u > 0 else -1


def reply_pool() -> list[str]:
    """Fixed varied replies for scoring the reward model's pairwise accuracy."""
    return ["Got it.", "Noted: that's on the list.", "Love that. How did it go?", "That sounds rough. What happened?",
            "Noted. That connects to something you told me last week about your plans, and it seems to matter to you a lot.",
            "Interesting. I'll remember that, and I'll bring it up next time it's relevant to what you're doing.",
            "Okay! 🙂", "Got it 👍 anything else?", "Sorry to hear that. Is it getting any better, or worse?", "Makes sense.",
            "That's a real pattern for you. Want me to remind you about it later in the week?",
            "Understood. I have updated what I know about you."]

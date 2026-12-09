"""Rule extraction: what MNEMO hears in a message."""
import pytest

from mnemo.extract import RuleExtractor

X = RuleExtractor()


def facts(text):
    return [(f.kind, f.obj) for f in X(text).facts]


@pytest.mark.parametrize("text,expected", [
    ("i love hockey", ("like", "hockey")),
    ("I can't stand sushi.", ("dislike", "sushi")),
    ("haha tacos is the best", ("like", "tacos")),
    ("i love hockey lol", ("like", "hockey")),
    ("spent the morning fishing with my dad", ("hobby", "fishing")),
    ("ugh my landlord is ignoring me again", ("pain", "landlord")),
    ("struggling with commuting this week", ("pain", "commuting")),
])
def test_single_fact(text, expected):
    assert expected in facts(text)


def test_lists_split_into_items():
    got = facts("i love jazz, hiking and board games")
    assert {("like", "jazz"), ("like", "hiking"), ("like", "board games")} <= set(got)


def test_people_and_attributes():
    got = X("my sister Liam lives in Boston").facts
    assert any(f.kind == "person" and f.obj.lower() == "liam" and f.detail == "sister" for f in got)
    assert any(f.kind == "attribute" and f.detail == "works" for f in X("i work as a nurse").facts)


def test_explicit_change_is_flagged():
    f = X("actually i don't like sushi anymore").facts
    assert f and f[0].kind == "dislike" and f[0].obj == "sushi" and f[0].explicit_change


def test_retraction_and_forget_and_questions():
    assert ("retract", "opera") in facts("i never said i like opera")
    o = X("forget about my ex")
    assert o.forget and not o.facts
    assert X("what's my dog's name?").memory_query
    assert not X("Can't wait for the weekend").question


def test_correction_is_detected():
    assert X("no, that's wrong").correction

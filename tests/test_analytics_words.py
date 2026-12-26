"""Standout words, with invented comments."""

import json
from importlib.resources import files

from regulations_public_comments.analytics import _words
from regulations_public_comments.analytics._words import (
    combine_shares,
    standout_words,
    word_shares,
)

FERRY = "Dear Secretary, the ferries{} matter. Lanterns help our lighthouse crew number {}."


def comments(count=40):
    return [FERRY.format("", n) if n % 2 else "I oppose the harbor closure." for n in range(count)]


def test_words_skip_the_title_filler_and_typical_terms(monkeypatch):
    monkeypatch.setattr(_words, "_baseline", lambda: {"crew": 0.4})
    found = standout_words(comments(), comments(), context="Closure of Harbors")
    terms = {word.term for word in found}
    assert "lighthouse crew" in terms and "lanterns" in terms
    assert not terms & {"dear", "secretary", "crew", "harbor", "closure", "matter"}


def test_counts_cover_every_comment_and_queries_find_both_spellings():
    distinct = [f"One lantern near {n}" for n in range(12)]
    distinct += [f"Many lanterns near {n}" for n in range(18)]
    distinct += [f"Nothing here {n}" for n in range(30)]
    [word, *_] = standout_words(distinct, distinct * 2)
    assert (word.term, word.query, word.count) == ("lanterns", "lantern", 60)


def test_related_words_appear_once_and_phrases_stay_within_a_sentence():
    texts = [f"The nurse taught nursing. Violins played {n}" for n in range(30)]
    texts += [f"Unrelated {n}" for n in range(30)]
    terms = [word.term for word in standout_words(texts, texts, limit=10)]
    assert sum(term.startswith("nurs") for term in terms) == 1
    assert "nursing violins" not in terms


def test_small_or_empty_collections_have_no_words():
    assert standout_words([], []) == ()
    assert standout_words(comments(10), comments(10)) == ()
    assert standout_words(["The rule."] * 30, ["The rule."] * 30) == ()


def test_baseline_leaves_out_the_docket_that_uses_a_term_most():
    shares = combine_shares(
        {
            "a": [{"boat": 0.9, "shared": 0.2}, {"boat": 0.5}],
            "b": [{"shared": 0.4}],
            "c": [{"shared": 0.1}],
        }
    )
    assert shares == {"shared": 0.15}
    assert word_shares(["Boats sail"] * 9) == {}
    assert word_shares([f"{n} Boats" for n in range(10)]) == {"boat": 1.0}


def test_packaged_baseline_matches_the_version():
    raw = files("regulations_public_comments.analytics").joinpath("word_baseline.json")
    stored = json.loads(raw.read_text(encoding="utf-8"))
    assert stored["version"] == _words.WORDS_VERSION
    assert len(stored["shares"]) > 1000
    assert all(0 < share <= 1 for share in stored["shares"].values())

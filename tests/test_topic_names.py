"""Topic names built from the comments themselves. All text here is invented."""

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("sklearn")

from regulations_public_comments.analytics._topic_names import name_topics  # noqa: E402

FILLER = ("orchard", "lantern", "marble", "copper", "saddle", "violet", "harbor", "timber")


FRAMES = (
    "I write about {} because the {} matters.",
    "Many people know {} well, and the {} too.",
    "What will be done with {} and my {}?",
    "We have seen {} for years near a {}.",
    "Please think of {} before the {}.",
)


def varied(subject, count, start=0):
    """Texts that share a subject but no sentence."""
    return [
        f"{FRAMES[n % 5].format(subject, FILLER[n % 8])} Number {n}."
        for n in range(start, start + count)
    ]


def test_a_phrase_keeps_its_small_words_and_plural():
    texts = varied("duration of status", 12) + varied("puppy mills", 12)
    assert name_topics(texts, [range(12), range(12, 24)]) == ["Duration of status", "Puppy mills"]


def test_a_shared_sentence_names_a_form_letter():
    letter = "Existing cages force dogs to live without room to turn around."
    texts = [f"{letter} Neighbor {FILLER[n % 8]} {n} agrees." for n in range(12)]
    texts += varied("harbor dredging", 12)
    first, second = name_topics(texts, [range(12), range(12, 24)])
    assert first == "“Existing cages force dogs to live without room to turn around”"
    assert second == "Harbor dredging"


def test_a_long_sentence_is_cut_at_a_word():
    letter = "The proposed " + "wetland corridor and " * 12 + "marsh must stay open."
    texts = [f"{letter} {FILLER[n % 8]} {n}." for n in range(10)] + varied("bus fares", 10)
    name = name_topics(texts, [range(10), range(10, 20)])[0]
    assert name.startswith("“The proposed wetland") and name.endswith("…”")
    assert len(name) <= 100


def test_words_in_few_messages_or_in_the_title_do_not_name_a_topic():
    texts = varied("Zelda Quimby", 4) + varied("tidal flooding", 8, 4) + varied("ferry docks", 12)
    names = name_topics(texts, [range(12), range(12, 24)], context="Ferry docks")
    assert names == ["Tidal flooding", ""]


def test_names_differ_and_markup_is_ignored():
    texts = [
        text.replace("river ice", "&lt;br/&gt;river ice&rsquo;") for text in varied("river ice", 16)
    ]
    texts += varied("bus fares", 8)
    first, second, _ = name_topics(texts, [range(8), range(8, 16), range(16, 24)])
    assert first == "River ice" and second != first
    assert "rsquo" not in first + second and "br" not in second.split()


def test_no_clusters_and_empty_texts():
    assert name_topics([], []) == []
    assert name_topics(["", ""], [[0, 1]]) == [""]


def test_one_word_alone_is_not_a_name():
    texts = varied("Quimby", 12) + varied("ferry docks", 12)
    assert name_topics(texts, [range(12), range(12, 24)]) == ["", "Ferry docks"]


def test_a_sentence_about_the_subject_comes_before_a_stock_opening():
    letter = (
        "I am writing to oppose this rule today. Shallow ponds dry up before the frogs can leave."
    )
    texts = [f"{letter} {FILLER[n % 8]} {n}." for n in range(12)] + varied("bus fares", 12)
    name = name_topics(texts, [range(12), range(12, 24)])[0]
    assert name == "“Shallow ponds dry up before the frogs can leave”"


def test_a_docket_number_is_not_a_name():
    texts = varied("SYN-2026-0661 tidal flooding", 12) + varied("bus fares", 12)
    assert name_topics(texts, [range(12), range(12, 24)])[0] == "Tidal flooding"


def test_the_browser_adds_names_to_its_topics():
    np = pytest.importorskip("numpy")
    path = Path(__file__).parents[1] / "web/src/worker/bridge.py"
    spec = importlib.util.spec_from_file_location("explorer_bridge", path)
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    texts = varied("river ice", 40) + varied("bus fares", 40)
    session = bridge.AnalysisSession(
        [{"id": f"SYN-{n}", "text": text} for n, text in enumerate(texts)]
    )
    session.group("Pretend rule")

    class Embeddings:
        def vectors_by_record(self):
            rng = np.random.default_rng(0)
            points = np.zeros((80, 384))
            points[:40, 0] = points[40:, 1] = 1
            points += rng.normal(0, 0.01, points.shape)
            points /= np.linalg.norm(points, axis=1, keepdims=True)
            return {f"SYN-{n}": row for n, row in enumerate(points)}

    session.embeddings = Embeddings()
    topics = session.fit_topics()["topics"]
    assert topics and all(topic["keywords"] for topic in topics)
    assert {"River ice", "Bus fares"} <= {topic.get("name") for topic in topics}

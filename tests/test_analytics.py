import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from regulations_public_comments.analytics import (
    AnalysisCancelled,
    ChunkSettings,
    Comment,
    Dataset,
    DuplicateSettings,
    EmbeddingModel,
    Passage,
    ProjectionSettings,
    SearchQueryError,
    SearchSettings,
    Selection,
    StatisticsIndex,
    Token,
    TopicSettings,
    analyze_dataset,
    build_search_index,
    cluster_topics,
    comments_from_csv,
    comments_from_rows,
    compute_breakdown,
    compute_submission_timeline,
    embed_comments,
    group_similar_comments,
    make_embeddings,
    normalize_text,
    project_embeddings,
    select_comments,
    summarize_comments,
    text_variants,
)
from scripts.analytics_example import FIXTURE, run


@pytest.fixture
def fixture():
    return json.loads(FIXTURE.read_text())


@pytest.fixture
def originals(fixture):
    return tuple(Comment(**record) for record in fixture["dataset"]["comments"])


@pytest.fixture
def embeddings(fixture, originals):
    rows = fixture["passage_rows"]
    return make_embeddings(
        originals,
        [Passage(**row["passage"]) for row in rows],
        [row["vector"] for row in rows],
        EmbeddingModel(**fixture["model"]),
    )


def test_workflow_matches_boundary_fixture(fixture):
    pytest.importorskip("sklearn")
    result = run(fixture)
    analysis = result["analysis"]
    assert analysis["counts"] == fixture["expected"]["counts"]
    assert (
        list(analysis["duplicates"]["groups"][0]["record_ids"])
        == fixture["expected"]["repeated_members"]
    )
    counts = analysis["counts"]
    assert analysis["repeated_share"] == counts["repeated"] / counts["text_eligible"]
    assert {keyword for topic in analysis["topics"]["topics"] for keyword in topic["keywords"]} >= {
        "clinic",
        "wetland",
        "charging",
    }
    assert (
        analysis["topics"]["assignments"]["SYN-02"] == analysis["topics"]["assignments"]["SYN-00"]
    )
    assert analysis["topics"]["assignments"]["SYN-14"] is None
    assert analysis["topics"]["assignments"]["SYN-16"] is None
    assert "SYN-14" in {item["record_id"] for item in analysis["projection"]["points"]}
    assert "SYN-02" not in {item["record_id"] for item in analysis["projection"]["points"]}
    assert [hit["record_id"] for hit in result["search"]["hits"]] == fixture["expected"][
        "hybrid_record_ids"
    ]
    assert {topic["id"] for topic in analysis["topics"]["topics"]} == {
        item["id"] for item in fixture["expected"]["topics"]
    }
    for observed, expected in zip(
        analysis["projection"]["points"], fixture["expected"]["sample_points"], strict=True
    ):
        assert observed["record_id"] == expected["record_id"]
        assert observed["x"] == pytest.approx(expected["x"], abs=1e-5)
        assert observed["y"] == pytest.approx(expected["y"], abs=1e-5)
    assert json.loads(json.dumps(result, allow_nan=False))["analysis"]["schema_version"] == "1.0"


def test_analysis_preserves_coverage_and_fingerprints_inputs():
    comments = (Comment("a", "wetland buffers"), Comment("b", "salmon"))
    dataset = Dataset(
        "sample",
        "docket",
        comments,
        status="partial",
        reported_count=20,
        provenance="downloaded snapshot",
        problems=("one page failed",),
    )
    result = analyze_dataset(dataset).to_dict()
    assert result["collection"] == {
        "scope": "docket",
        "status": "partial",
        "collected_count": 2,
        "reported_count": 20,
        "provenance": "downloaded snapshot",
        "collected_at": None,
        "problems": ("one page failed",),
        "docket": None,
        "documents": (),
    }
    reordered = replace(dataset, comments=comments[::-1])
    assert dataset.fingerprint() == reordered.fingerprint() == result["dataset_fingerprint"]
    assert analyze_dataset(reordered).analysis_fingerprint == result["analysis_fingerprint"]
    assert dataset.fingerprint() != replace(dataset, status="complete").fingerprint()
    assert (
        dataset.fingerprint()
        != replace(dataset, comments=(Comment("a", "charging"), comments[1])).fingerprint()
    )
    assert (
        analyze_dataset(dataset, duplicate_settings=DuplicateSettings(seed=5)).analysis_fingerprint
        != result["analysis_fingerprint"]
    )


def test_analysis_fingerprint_includes_custom_projection_outputs(originals, embeddings):
    class Projection:
        name = "custom"

        def __init__(self, x):
            self.x = x

        def project(self, vectors, settings):
            return [[self.x, 1.0] for _ in vectors]

    dataset = Dataset("fixture", "import", originals)
    first = analyze_dataset(dataset, embeddings=embeddings, projection_provider=Projection(0))
    second = analyze_dataset(dataset, embeddings=embeddings, projection_provider=Projection(1))
    assert first.dataset_fingerprint == second.dataset_fingerprint
    assert first.analysis_fingerprint != second.analysis_fingerprint


def test_source_adapter_preserves_fields_and_attachment_count():
    rows = [
        {
            "commentId": "abc/1",
            "comment": " Café\n",
            "postedDate": "2025-05-01",
            "receiveDate": "2025-04-30",
            "firstName": "Ada",
            "lastName": "Chen",
            "commentOn": "internal",
            "commentOnDocumentId": "public",
            "attachments": '[{"attributes": {}}, {"attributes": {}}]',
            "attachmentLinks": "https://example.invalid/1|https://example.invalid/2",
        },
        {"id": "xyz", "attributes": {"comment": None, "attachmentCount": "0"}},
    ]
    a, b = comments_from_rows(rows)
    assert a.text == " Café\n"
    assert a.source_fields == rows[0]
    assert a.source_url.endswith("abc%2F1")
    assert a.document_id == "public" and a.document_object_id == "internal"
    assert a.author == "Ada Chen" and a.posted_at != a.received_at
    assert a.attachment_count == 2 and len(a.attachment_urls) == 2
    assert b.text is None and b.attachment_count == 0
    assert comments_from_rows([{"commentId": "x"}])[0].attachment_count is None
    with pytest.raises(ValueError, match="commentId"):
        comments_from_rows([{}])


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"id": " "}, "nonblank"),
        ({"posted_at": "whenever"}, "Invalid ISO"),
        ({"attachment_count": -1}, "nonnegative"),
    ],
)
def test_invalid_comments(kwargs, message):
    with pytest.raises(ValueError, match=message):
        Comment(**{"id": "c", **kwargs})


def test_error_and_empty_analysis(fixture):
    dataset = Dataset(**fixture["empty_case"])
    assert dataset.status == "error" and dataset.collected_count == 0
    result = analyze_dataset(dataset)
    assert result.counts.submissions == 0 and result.counts.repeated_share is None
    assert result.topics is None and result.projection is None
    assert result.posted_timeline.buckets[0].key is None
    for overrides in ({"schema_version": "99"}, {"reported_count": -1}):
        with pytest.raises(ValueError):
            Dataset("invalid", "import", **overrides)
    with pytest.raises(ValueError, match="Duplicate comment ID"):
        Dataset("duplicate IDs", "import", (Comment("c"), Comment("c")))


def test_exact_normalization_preserves_variants_and_selects_popular_original():
    inputs = [
        Comment("a", " CAFE\u0301 "),
        Comment("z", "Café"),
        Comment("y", "Café"),
        Comment("d", " No café "),
        Comment("e", "  "),
        Comment("f"),
    ]
    assert normalize_text(inputs[0].text) == "café"
    result = group_similar_comments(inputs)
    assert result == group_similar_comments(reversed(inputs))
    (group,) = result.groups
    assert (group.representative_id, group.representative_text, group.record_ids) == (
        "y",
        "Café",
        ("a", "y", "z"),
    )
    assert len(group.variant_ids) == 2
    assert result.ungrouped_ids == ("d", "e", "f")


def test_near_duplicate_verification_requires_similarity_to_fixed_representative():
    words = [f"word{first}{second}" for first in "ab" for second in "abcdefghijklmnopqrst"]
    first = " ".join(words)
    center = " ".join(["personal", *words[1:-1], "signature"])
    last = " ".join(["personal", "altered", *words[2:-2], "new", "signature"])
    negation = " ".join([*words[:15], "not", *words[15:]])
    inputs = [Comment("a", first), Comment("b", center), Comment("c", last), Comment("d", negation)]
    settings = DuplicateSettings(shingle_size=1, threshold=0.85)
    # Increase the difference between the endpoints while keeping each adjacent pair close.
    inputs[2] = replace(inputs[2], text=last.replace(words[2], "extra").replace(words[3], "other"))
    group = group_similar_comments(inputs, settings)
    assert group.groups[0].record_ids == ("a", "b")
    assert group.assignments["c"] is None and group.assignments["d"] is None


@pytest.mark.parametrize("shingle_kind", ["word", "character"])
@pytest.mark.parametrize(
    ("first", "altered"),
    [
        ("0.5 ppm", "0–5 ppm"),
        ("<10 mg", ">10 mg"),
        ("+5%", "-5%"),
        ("10 mg", "10 µg"),
        ("10 mg/L", "10 mg/m³"),
        ("$2 million", "$2 billion"),
        ("§ 1910.15", "§ 1910.51"),
        ("at least 30 days", "at most 30 days"),
        ("we oppose any increase", "we oppose any decrease"),
    ],
)
def test_near_duplicate_guard_preserves_policy_differences(shingle_kind, first, altered):
    prefix = (
        "We ask the commission to retain the detailed monitoring procedures in the current "
        "proposal. These procedures make reporting consistent across facilities and give "
        "residents a clear way to provide feedback throughout the review process. Please keep "
        "the reporting calendar and public inspection arrangements in the text we received. "
        "Regarding the final conditions, our filing specifies "
    )
    comments = [
        Comment("a", prefix + first + ". Signed Alice."),
        Comment("b", prefix + first + ". Signed Brian."),
        Comment("c", prefix + altered + ". Signed Alice."),
    ]
    settings = DuplicateSettings(shingle_kind=shingle_kind)
    result = group_similar_comments(comments, settings)
    assert [group.record_ids for group in result.groups] == [("a", "b")]
    assert result.version == "minhash-jaccard-2"


def test_exact_normalization_distinguishes_megawatts_and_milliwatts():
    comments = [
        Comment("a", "The limit is 2 MW."),
        Comment("b", "  The limit is 2 MW. "),
        Comment("c", "The limit is 2 mW."),
        Comment("d", "  The limit is 2 mW. "),
    ]
    result = group_similar_comments(comments)
    assert {group.record_ids for group in result.groups} == {("a", "b"), ("c", "d")}
    assert len(set(result.assignments.values())) == 2


def test_character_shingles_and_invalid_settings(originals):
    result = group_similar_comments(
        originals, DuplicateSettings(shingle_kind="character", shingle_size=5)
    )
    assert result.groups[0].size == 3
    for opts in ({"threshold": 0}, {"shingle_kind": "other"}, {"bands": 0}):
        with pytest.raises(ValueError):
            DuplicateSettings(**opts)


def test_selection_counts_and_set_semantics(originals):
    duplicates = group_similar_comments(originals)
    gid = duplicates.groups[0].id
    selected = select_comments(
        originals,
        Selection(
            record_ids=("SYN-00", "SYN-01", "SYN-10"),
            group_ids=(gid, None),
            document_ids=("SYN-DOC-2",),
            start="2025-05-02",
            end="2025-05-03",
        ),
        duplicates=duplicates,
    )
    assert [comment.id for comment in selected] == ["SYN-01"]
    counts = summarize_comments(selected, duplicates=duplicates)
    assert (counts.submissions, counts.distinct_messages, counts.repeated_share) == (1, 1, 1)
    assert select_comments(originals, Selection(document_ids=())) == ()
    assert len(select_comments(originals, Selection(has_inline_text=False))) == 2
    assert len(select_comments(originals, Selection(has_attachments=True))) == 2
    assert len(select_comments(originals, Selection(has_attachments=False))) == 17
    assert len(select_comments(originals, Selection(unknown_date=True))) == 2
    assert (
        len(select_comments(originals, Selection(date_field="received_at", unknown_date=True))) == 3
    )
    topics = dict.fromkeys((record.id for record in originals), None) | {"SYN-00": "t"}
    assert [
        x.id for x in select_comments(originals, Selection(topic_ids=("t",)), topics=topics)
    ] == ["SYN-00"]


def test_timeline_denominators_and_other(originals):
    duplicates = group_similar_comments(originals)
    report = compute_submission_timeline(
        originals,
        duplicates=duplicates,
        granularity="week",
        mode="share",
    )
    assert sum(bucket.submission_value for bucket in report.buckets) == pytest.approx(1)
    assert report.buckets[-1].key is None and report.buckets[-1].counts.submissions == 2
    report = compute_submission_timeline(originals, date_field="received_at", granularity="month")
    assert [bucket.key for bucket in report.buckets] == ["2025-04-01", None]
    report = compute_breakdown(originals, "document", top=0, duplicates=duplicates)
    assert report.buckets[0].other
    assert report.buckets[0].counts == report.totals
    assert (
        compute_breakdown(originals, "group", duplicates=duplicates).buckets[-1].counts.repeated
        == 3
    )
    topics = dict.fromkeys(record.id for record in originals)
    assert compute_breakdown(originals, "topic", topics=topics).buckets[0].key is None
    assert compute_submission_timeline([], mode="share").buckets[0].submission_value is None
    stacked = compute_submission_timeline(
        originals, duplicates=duplicates, stack_by="document", top=1, mode="share"
    )
    for bucket in stacked.buckets:
        assert len(bucket.categories) == 2 and bucket.categories[-1].other
        assert (
            sum(category.counts.submissions for category in bucket.categories)
            == bucket.counts.submissions
        )
        assert sum(category.submission_value for category in bucket.categories) == pytest.approx(1)
    utc = Comment("date", posted_at="2025-05-01T00:30:00+03:00")
    assert compute_submission_timeline([utc]).buckets[0].key == "2025-04-30"


@pytest.mark.parametrize(
    "selection",
    [
        Selection(date_field="missing"),
        Selection(start="2025-05-02", end="2025-05-01"),
        Selection(start="2025-05-01", unknown_date=True),
    ],
)
def test_invalid_selection(selection):
    with pytest.raises(ValueError):
        select_comments([], selection)


@pytest.mark.parametrize(
    "options", [{"granularity": "year"}, {"mode": "bad"}, {"date_field": "bad"}]
)
def test_invalid_timeline(options):
    with pytest.raises(ValueError):
        compute_submission_timeline([], **options)


@pytest.mark.parametrize(
    "field, options", [("bad", {}), ("group", {"top": -1}), ("topic", {"mode": "bad"})]
)
def test_invalid_breakdown(field, options):
    with pytest.raises(ValueError):
        compute_breakdown([], field, **options)


class SyntheticProvider:
    model = EmbeddingModel("synthetic", "1", 2)
    max_tokens = 256

    def __init__(self):
        self.calls = []

    def tokenize(self, text):
        return [Token(int(m.group()[-1]), *m.span()) for m in re.finditer(r"\d+", text)]

    def encode(self, token_ids):
        self.calls.append(token_ids)
        return [[1.0, max(word_ids)] for word_ids in token_ids]


def test_token_windows_cache_and_partial_coverage():
    pytest.importorskip("numpy")
    comments = [
        Comment("a", "0 1 2 3 4 5 6 7 8 9"),
        Comment("b", "0 1 2 3 4 5 6 7 8 9"),
        Comment("c", "no tokens"),
        Comment("d"),
        Comment("e", "5 4"),
    ]
    settings = ChunkSettings(6, 2)
    cache, progress = {}, []
    provider = SyntheticProvider()
    result = embed_comments(
        comments,
        provider,
        settings=settings,
        batch_size=2,
        cache=cache,
        progress=lambda current, total: progress.append((current, total)),
    )
    assert len(result.passages) == 5 and max(map(len, provider.calls)) == 2
    assert result.indexed_record_ids == ("a", "b", "e")
    assert result.missing_record_ids == ("c",)
    assert (
        result.vectors_by_record()["a"] is result.vectors_by_record()["a"]
        or (result.vectors_by_record()["a"] == result.vectors_by_record()["b"]).all()
    )
    assert progress[-1] == (3, 3) and progress == sorted(progress)
    assert result.manifest()["document_shape"] == [2, 2]
    cached = SyntheticProvider()
    embed_comments(comments, cached, settings=settings, cache=cache)
    assert not cached.calls
    embed_comments(comments, cached, settings=ChunkSettings(7, 2), cache=cache)
    assert cached.calls
    assert any(passage.end == 19 for passage in result.passages)
    with pytest.raises(AnalysisCancelled):
        embed_comments(comments, provider, cancelled=lambda: True)
    with pytest.raises(ValueError, match="batch"):
        embed_comments(comments, provider, batch_size=0)
    with pytest.raises(ValueError, match="Overlap"):
        ChunkSettings(6, 4)


def test_supplied_rows_validate_ids_shape_nonzero_and_offsets():
    np = pytest.importorskip("numpy")
    comments = [Comment("c", "αβγ")]
    (variant,) = text_variants(comments)
    passage = Passage(variant.id, 0, 2)
    model = EmbeddingModel("v", "1", 2)
    cases = [
        ((passage,), [[0, 0]], model),
        ((passage,), [[1]], model),
        ((passage,), [[np.nan, 1]], model),
        ((passage,), [[1, 1]], replace(model, normalization="other")),
        ((passage, passage), [[1, 1], [1, 2]], model),
        ((passage,), [[1, 1], [1, 2]], model),
        ((replace(passage, end=4),), [[1, 1]], model),
        ((replace(passage, start=0.5),), [[1, 1]], model),
        ((replace(passage, end=True),), [[1, 1]], model),
        ((replace(passage, variant_id="bad"),), [[1, 1]], model),
    ]
    for passages, rows, metadata in cases:
        with pytest.raises(ValueError):
            make_embeddings(comments, passages, rows, metadata)
    result = make_embeddings(comments, [], [], model)
    assert result.passage_vectors.shape == (0, 2)
    assert result.missing_record_ids == ("c",)
    result = make_embeddings(
        comments, [Passage(variant.id, 1, 2), passage], [[-1, 0], [1, 0]], model
    )
    assert result.document_vectors.tolist() == [[1, 0]]
    assert not result.passage_vectors.flags.writeable


def test_search_phrase_boolean_unicode_punctuation_and_group_provenance():
    comments = [
        Comment("a", "Café (O’Neil) asks for safe water: Grade A+.", document_id="1"),
        Comment("b", "Café (O’Neil) asks for safe water: Grade A+.", document_id="2"),
        Comment("c", "Water is safe near Café O’Neil.", document_id="1"),
        Comment("d", None, attachment_urls=("https://example.invalid/a.pdf",)),
    ]
    duplicates = group_similar_comments(comments)
    with build_search_index(comments, duplicates=duplicates) as index:
        result = index.query("cafe O’Neil", mode="keyword")
        assert {hit.record_id for hit in result.hits} == {"a", "c"}
        assert index.query("safe water", mode="keyword").hits[0].record_id == "a"
        hits = index.query('cafe AND "safe water" NOT unsafe', mode="keyword", syntax="fts").hits
        assert [hit.record_id for hit in hits] == ["a"]
        hits = index.query("A+.", mode="keyword", syntax="literal").hits
        assert hits[0].evidence.text.endswith("A+.")
        search = index.query("safe water", selection=Selection(document_ids=("2",)), limit=1)
        (hit,) = search.hits
        assert hit.evidence.record_id == hit.record_id == "b"
        assert hit.group_id == duplicates.groups[0].id and hit.group_size == 2
        assert search.selected_count == search.lexical_eligible_count == 1
        assert comments[1].text[hit.evidence.match_start : hit.evidence.match_end] == "safe water"
        assert len(index.query("safe water", collapse_groups=False).hits) == 2
        assert not index.query("pdf").hits
        assert not index.query("safe water", limit=0).hits
        with pytest.raises(SearchQueryError):
            index.query("cafe AND (", syntax="fts")
        for kwargs in ({"mode": "bad"}, {"limit": -1}, {"vector": [1]}, {"mode": "semantic"}):
            with pytest.raises(ValueError):
                index.query("cafe", **kwargs)
        with pytest.raises(ValueError):
            SearchSettings(candidate_pool=0)


def test_semantic_filters_before_top_k_and_uses_actual_passage(originals, embeddings):
    duplicates = group_similar_comments(originals)
    with build_search_index(originals, embeddings=embeddings, duplicates=duplicates) as index:
        search = index.query(
            vector=[1, 0, 0, 0],
            mode="semantic",
            limit=1,
            selection=Selection(record_ids=("SYN-02", "SYN-10")),
        )
        (hit,) = search.hits
        assert hit.record_id == "SYN-02"
        assert "Morgan" in hit.evidence.text and "Rowan" not in hit.evidence.text
        assert hit.evidence.passage_id and hit.semantic_rank == 1
        assert search.semantic_eligible_count == 2
        with pytest.raises(ValueError, match="one-dimensional"):
            index.query(vector=[[1, 0, 0, 0]], mode="semantic")
    with pytest.raises(ValueError, match="same original"):
        build_search_index(originals[:-2], embeddings=embeddings)
    with pytest.raises(ValueError, match="same comment"):
        build_search_index(originals[:-1], duplicates=duplicates)
    with pytest.raises(ValueError, match="same original"):
        analyze_dataset(Dataset("bad", "import", originals[:-2]), embeddings=embeddings)


def test_topics_no_fit_baseline_views_and_stable_assignments(originals, embeddings):
    pytest.importorskip("sklearn")
    duplicates = group_similar_comments(originals)
    vectors = embeddings.vectors_by_record()
    result = cluster_topics(originals, vectors, duplicates=duplicates, settings=TopicSettings(3, 2))
    assert result == cluster_topics(
        reversed(originals), vectors, duplicates=duplicates, settings=TopicSettings(3, 2)
    )
    assert "SYN-15" in result.missing_embedding_ids
    assert result.assignments["SYN-01"] == result.assignments["SYN-00"]
    assert not cluster_topics(originals, {}, duplicates=duplicates).topics
    assert not cluster_topics(originals, {key: [1, 0] for key in vectors}).topics
    result = cluster_topics(
        originals,
        vectors,
        duplicates=duplicates,
        settings=TopicSettings(
            min_cluster_size=2,
            algorithm="minibatch-kmeans",
            kmeans_clusters=3,
            pca_dimensions=3,
            kmeans_min_similarity=0.95,
        ),
    )
    assert result.topics and result.unassigned_ids
    with pytest.raises(ValueError, match="unknown"):
        cluster_topics(originals, {"stranger": [1, 1]})
    for opts in (
        {"min_cluster_size": 1},
        {"algorithm": "bad"},
        {"pca_dimensions": 0},
        {"keyword_count": 0},
        {"kmeans_min_similarity": 2},
    ):
        with pytest.raises(ValueError):
            TopicSettings(**opts)


def test_projection_fallback_provider_and_validation(monkeypatch):
    np = pytest.importorskip("numpy")
    vectors = {"b": [1, 0], "a": [0, 1], "c": [0.3, 1], "d": [-1, -1]}
    pca = ProjectionSettings(method="pca")
    projection = project_embeddings(vectors, settings=pca)
    assert [point.record_id for point in projection.points] == list("abcd")
    assert projection == project_embeddings(dict(reversed(list(vectors.items()))), settings=pca)
    assert project_embeddings({}, settings=pca).method == "none"
    assert project_embeddings({"a": [1]}).fallback_reason
    with pytest.raises(ValueError, match="unique and covered"):
        project_embeddings(vectors, record_ids=["a", "a"])
    with pytest.raises(ValueError):
        ProjectionSettings(neighbors=1)

    class Provider:
        name = "custom"

        def project(self, rows, settings):
            assert rows.dtype == np.float32
            return rows

    assert project_embeddings(vectors, provider=Provider()).method == "custom"
    with pytest.raises(ValueError, match="finite"):
        project_embeddings({key: [1] for key in vectors}, provider=Provider())

    monkeypatch.setattr(
        "regulations_public_comments.analytics.projection.import_module",
        lambda _: (_ for _ in ()).throw(ImportError()),
    )
    assert project_embeddings(vectors).fallback_reason.startswith("Native UMAP")


def test_native_umap_when_installed():
    np = pytest.importorskip("numpy")
    pytest.importorskip("umap")
    vectors = {str(i): row for i, row in enumerate(np.random.default_rng(42).normal(size=(30, 6)))}
    settings = ProjectionSettings(neighbors=5)
    result = project_embeddings(vectors, settings=settings)
    assert result.method == "umap" and len(result.points) == 30
    assert result == project_embeddings(vectors, settings=settings)


def test_minilm_optional_local_assets():
    import os

    path = os.environ.get("ANALYTICS_MINILM_MODEL_DIR")
    if not path:
        pytest.skip("Set ANALYTICS_MINILM_MODEL_DIR to test local ONNX inference")
    np = pytest.importorskip("numpy")
    from regulations_public_comments.analytics import MiniLMProvider

    provider = MiniLMProvider(Path(path))
    text = "Wetland buffers protect juvenile salmon. " * 48
    result = embed_comments([Comment("long", text)], provider)
    assert len(result.passages) > 1
    assert result.document_vectors.shape == (1, 384)
    assert np.linalg.norm(provider.embed_query("wetland buffers")) == pytest.approx(1)
    assert provider.encode([]).shape == (0, 384)
    with pytest.raises(ValueError):
        provider.embed_query(" ")
    with pytest.raises(ValueError):
        provider.encode([[1] * 255])


def test_csv_adapter_accepts_large_fields_and_bom(tmp_path):
    path = tmp_path / "comments.csv"
    raw = "x" * 140_000
    path.write_text(f"commentId,comment,rawAttributes\na,Hello,{raw}\n", encoding="utf-8-sig")
    (result,) = comments_from_csv(path)
    assert result.id == "a"
    assert result.text == "Hello"
    assert result.source_fields["rawAttributes"] == raw


def test_duplicate_results_validate_original_texts():
    comments = [Comment("a", "yes"), Comment("b", "yes")]
    groups = group_similar_comments(comments)
    edited = [comments[0], replace(comments[1], text="no")]
    with pytest.raises(ValueError, match="same original"):
        build_search_index(edited, duplicates=groups)
    with pytest.raises(ValueError, match="same original"):
        summarize_comments(edited[1:], duplicates=groups)
    assert summarize_comments(comments[1:], duplicates=groups).repeated == 1


def test_category_filters_require_coverage():
    comments = [Comment("a", "yes"), Comment("b", "yes")]
    with pytest.raises(ValueError, match="Group analysis"):
        select_comments(comments, Selection(group_ids=(None,)))
    with pytest.raises(ValueError, match="Topic assignments"):
        select_comments(comments, Selection(topic_ids=(None,)), topics={"a": None})
    with pytest.raises(ValueError, match="Topic analysis"):
        compute_submission_timeline(comments, stack_by="topic")
    assert select_comments(comments, Selection(topic_ids=())) == ()


@pytest.mark.parametrize(
    "mode, syntax", [("keyword", "phrase"), ("keyword", "literal"), ("semantic", "phrase")]
)
def test_search_ties_are_consistent_across_candidate_pool_boundaries(mode, syntax):
    comments = [Comment(f"{i:02d}", f"water {i}") for i in range(20)]
    passages = [Passage(variant.id, 0, 5) for variant in text_variants(comments)]
    embeddings = make_embeddings(
        comments, passages, [[1, 0]] * len(passages), EmbeddingModel("test", "1", 2)
    )
    with build_search_index(
        comments, embeddings=embeddings, settings=SearchSettings(candidate_pool=2)
    ) as index:
        options = {"mode": mode, "syntax": syntax, "vector": [1, 0]}
        short = index.query("water", limit=1, **options).hits
        long = index.query("water", limit=20, **options).hits
    assert short == long[:1]
    assert short[0].record_id == "00"
    assert (short[0].semantic_rank or short[0].lexical_rank) == 1


def test_fts_evidence_offsets_with_nul():
    comment = Comment("a", "🌊\x00hello water")
    with build_search_index([comment]) as index:
        (hit,) = index.query("hello", mode="keyword").hits
        evidence = hit.evidence
        assert evidence.match_start == 2
        assert comment.text[evidence.match_start : evidence.match_end] == "hello"
        with pytest.raises(SearchQueryError, match="NUL"):
            index.query("hello\x00missing", mode="keyword")
        assert index.query("\x00hello", mode="keyword", syntax="literal").hits


def test_kmeans_ignores_min_samples_and_fits_covered_group_member():
    pytest.importorskip("sklearn")
    comments = [Comment("a", "water rules"), Comment("b", "water rules")] + [
        Comment(str(i), f"comment {i}") for i in range(9)
    ]
    duplicates = group_similar_comments(comments)
    vectors = {str(i): [1, 0] if i < 4 else [0, 1] for i in range(9)} | {"b": [1, 0]}
    settings = TopicSettings(algorithm="minibatch-kmeans", min_samples=20, kmeans_clusters=2)
    result = cluster_topics(comments, vectors, duplicates=duplicates, settings=settings)
    assert len(result.topics) == 2
    assert result.representative_substitutions == {"a": "b"}
    assert "b" in result.fitted_ids
    assert result.assignments["a"] == result.assignments["b"] is not None
    assert not result.missing_embedding_ids


def test_fts_highlights_only_final_hits():
    comments = [Comment(f"{i:03}", f"wetlands {i}") for i in range(200)]
    statements = []
    with build_search_index(comments) as index:
        index._db.set_trace_callback(statements.append)
        hits = index.query("wetlands", mode="keyword", limit=2).hits
    assert [hit.record_id for hit in hits] == ["000", "001"]
    assert sum("highlight(lex" in statement for statement in statements) == 2


@pytest.mark.parametrize("eligible_count", [2, 40, 100])
def test_semantic_partial_ranking_preserves_best_passage_and_filtered_ties(eligible_count):
    comments = [Comment(f"{i:03}", f"head tail {i:03}") for i in range(100)]
    passages = []
    rows = []
    for variant in text_variants(comments):
        item = int(variant.representative_id)
        passages.extend([Passage(variant.id, 0, 4), Passage(variant.id, 5, 9)])
        rows.extend([[0, 1], [1, 0] if item % 2 else [0, -1]])
    embeddings = make_embeddings(comments, passages, rows, EmbeddingModel("test", "1", 2))
    selection = Selection(record_ids=tuple(comment.id for comment in comments[:eligible_count]))
    with build_search_index(comments, embeddings=embeddings) as index:
        small = index.query(mode="semantic", vector=[1, 0], selection=selection, limit=2)
        large = index.query(
            mode="semantic", vector=[1, 0], selection=selection, limit=eligible_count
        )
    assert small.hits == large.hits[:2]
    assert small.hits[0].record_id == "001"
    assert small.hits[0].evidence.text == "tail"


@pytest.mark.parametrize("mode", ["count", "share"])
def test_sparse_stacks_preserve_occupied_buckets_and_denominators(originals, mode):
    duplicates = group_similar_comments(originals)
    options = {"duplicates": duplicates, "stack_by": "document", "top": 1, "mode": mode}
    dense = compute_submission_timeline(originals, **options)
    sparse = compute_submission_timeline(originals, sparse=True, **options)
    assert dense.totals == sparse.totals
    assert any(
        len(bucket.categories) < len(full.categories)
        for bucket, full in zip(sparse.buckets, dense.buckets, strict=True)
    )
    for bucket, full in zip(sparse.buckets, dense.buckets, strict=True):
        assert bucket == replace(
            full,
            categories=tuple(
                category for category in full.categories if category.counts.submissions
            ),
        )


def test_semantic_filter_preserves_disjoint_passage_ranges():
    comments = [Comment("a", "wet land"), Comment("b", "electric bus")]
    variants = text_variants(comments)
    passages = [Passage(v.id, start, end) for v in variants for start, end in [(0, 2), (4, 6)]]
    values = [[1, 0], [0, 1], [-1, 0], [-1, 0]]
    embeddings = make_embeddings(comments, passages, values, EmbeddingModel("test", "1", 2))
    order = [0, 2, 1, 3]
    interleaved = replace(
        embeddings,
        passages=tuple(embeddings.passages[i] for i in order),
        passage_vectors=embeddings.passage_vectors[order],
    )
    with build_search_index(comments, embeddings=interleaved) as index:
        (hit,) = index.query(
            mode="semantic",
            vector=[1, 0],
            selection=Selection(record_ids=(variants[0].representative_id,)),
        ).hits
    assert hit.evidence.passage_id == passages[0].id


def test_statistics_index_matches_standalone_aggregations_for_changing_selections(originals):
    duplicates = group_similar_comments(originals)
    index = StatisticsIndex(originals, duplicates=duplicates)
    for selection in (Selection(), Selection(document_ids=("D1",)), Selection(record_ids=())):
        selected = select_comments(originals, selection, duplicates=duplicates)
        assert index.select(selection) == selected
        assert index.summarize(selection) == summarize_comments(selected, duplicates=duplicates)
        assert index.breakdown("document", selection=selection) == compute_breakdown(
            selected, "document", duplicates=duplicates
        )
        assert index.timeline(
            selection=selection, stack_by="document", sparse=True
        ) == compute_submission_timeline(
            selected, duplicates=duplicates, stack_by="document", sparse=True
        )

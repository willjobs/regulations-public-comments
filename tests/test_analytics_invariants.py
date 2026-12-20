"""Cross-check the search and aggregation paths against small independent oracles."""

from hypothesis import given, settings
from hypothesis import strategies as st

from regulations_public_comments.analytics import (
    Comment,
    EmbeddingModel,
    Passage,
    SearchSettings,
    Selection,
    StatisticsIndex,
    build_search_index,
    group_similar_comments,
    make_embeddings,
    text_variants,
)

_DOCUMENT = st.sampled_from((None, "A", "B", "C"))
_DATE = st.sampled_from((None, "2024-01-01", "2024-01-02"))
_ROWS = st.lists(st.tuples(st.integers(-1, 4), _DOCUMENT, _DATE), max_size=30)


def _records(rows):
    return tuple(
        Comment(
            str(i).zfill(2),
            f"water {text_key}" if text_key >= 0 else None,
            posted_at=day,
            document_id=document,
        )
        for i, (text_key, document, day) in enumerate(rows)
    )


@given(
    rows=_ROWS,
    documents=st.sets(_DOCUMENT),
    top=st.one_of(st.none(), st.integers(0, 4)),
    mode=st.sampled_from(("count", "share")),
)
def test_sparse_timeline_preserves_counts_across_filtered_stacks(rows, documents, top, mode):
    records = _records(rows)
    duplicates = group_similar_comments(records)
    index = StatisticsIndex(records, duplicates=duplicates)
    selection = Selection(document_ids=tuple(documents))
    selected = [record for record in records if record.document_id in documents]
    eligible = [record for record in selected if record.text is not None]
    summary = index.summarize(selection)

    assert summary.submissions == len(selected)
    assert summary.text_eligible == len(eligible)
    assert summary.repeated == sum(
        sum(other.text == record.text for other in records) > 1 for record in eligible
    )
    assert summary.distinct_messages == len({record.text for record in eligible})

    timeline = index.timeline(
        selection=selection, stack_by="document", top=top, sparse=True, mode=mode
    )
    assert timeline.totals == summary
    assert sum(bucket.counts.submissions for bucket in timeline.buckets) == len(selected)
    for bucket in timeline.buckets:
        expected = [r for r in selected if r.posted_at == bucket.key]
        assert bucket.counts.submissions == len(expected)
        assert bucket.counts.distinct_messages == len({r.text for r in expected if r.text})
        assert all(category.counts.submissions > 0 for category in bucket.categories)
        assert sum(category.counts.submissions for category in bucket.categories) == len(expected)


@settings(max_examples=45)
@given(
    rows=_ROWS,
    documents=st.sets(_DOCUMENT),
    collapse=st.booleans(),
    limit=st.integers(0, 10),
)
def test_semantic_top_k_matches_exhaustive_filtered_record_ranking(
    rows, documents, collapse, limit
):
    records = _records(rows)
    duplicates = group_similar_comments(records)
    model = EmbeddingModel("test", "1", 2)
    score_for_text = {f"water {key}": score for key, score in enumerate((1, 0, -1, 1, 0))}
    by_id = {record.id: record for record in records}
    passages = []
    vectors = []
    for variant in text_variants(records):
        text = by_id[variant.representative_id].text
        score = score_for_text[text]
        passages.extend((Passage(variant.id, 0, 5), Passage(variant.id, 6, 7)))
        vectors.extend(([-1, 0], [score, int(score == 0)]))
    embeddings = make_embeddings(records, passages, vectors, model)

    eligible = [
        record for record in records if record.document_id in documents and record.text is not None
    ]
    ordered = sorted(eligible, key=lambda item: (-score_for_text[item.text], item.id))
    winners = {}
    for record in ordered:
        group_id = duplicates.assignments[record.id] if collapse else None
        winners.setdefault(group_id or record.id, record)
    expected = list(winners.values())[:limit]

    with build_search_index(
        records, embeddings=embeddings, duplicates=duplicates, settings=SearchSettings(1)
    ) as index:
        result = index.query(
            mode="semantic",
            vector=[1, 0],
            selection=Selection(document_ids=tuple(documents)),
            collapse_groups=collapse,
            limit=limit,
        )
    assert result.selected_count == sum(record.document_id in documents for record in records)
    assert result.semantic_eligible_count == len(eligible)
    assert [hit.record_id for hit in result.hits] == [record.id for record in expected]
    for rank, (hit, record) in enumerate(zip(result.hits, expected, strict=True), 1):
        assert hit.semantic_rank == rank
        assert hit.score == score_for_text[record.text]
        assert hit.evidence.text == ("water" if hit.score == -1 else record.text[6:7])

"""Synthetic browser workloads executed against the installed analytics wheel."""

import json
from datetime import date, timedelta
from inspect import signature
from time import perf_counter

import numpy as np

from regulations_public_comments import analytics
from regulations_public_comments.analytics import (
    Comment,
    EmbeddingModel,
    Passage,
    ProjectionSettings,
    Selection,
    TopicSettings,
    build_search_index,
    cluster_topics,
    compute_breakdown,
    compute_submission_timeline,
    group_similar_comments,
    make_embeddings,
    project_embeddings,
    select_comments,
    summarize_comments,
    text_variants,
)

_DENSITIES = (1, 10, 50, 90, 100)
_PHRASES = ("wetland buffers", "electric buses", "patient records", "public funding")


def _case(options):
    count = options["records"]
    unique = max(1, round(count * (1 - options["duplicate_fraction"])))
    days = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(365)]
    texts = []
    rng = np.random.default_rng(options["seed"])
    for i in range(unique):
        # Disjoint filler tokens keep the ordinary load from being a MinHash collision test.
        filler = " ".join(f"term{term}" for term in rng.integers(1_000_000, size=16))
        paragraphs = [
            f"Please consider {_PHRASES[i % len(_PHRASES)]} and {filler}."
            for _ in range(options["passages"])
        ]
        texts.append(" ".join(paragraphs))
    comments = tuple(
        Comment(
            f"C{i:07}",
            None if i % 101 == 0 else texts[i % unique],
            posted_at=None if i % 83 == 0 else days[i % len(days)],
            received_at=days[(i + 3) % len(days)],
            document_id=f"D{i % options['documents']:04}",
            attachment_count=None if i % 17 == 0 else int(i % 13 == 0),
        )
        for i in range(count)
    )
    return comments, rng


def _measure(operation):
    start = perf_counter()
    result = operation()
    return result, (perf_counter() - start) * 1000


def _latencies(samples):
    return {
        "cold_ms": samples[0],
        "p50_ms": float(np.quantile(samples[1:] or samples, 0.50)),
        "p95_ms": float(np.quantile(samples[1:] or samples, 0.95)),
        "samples_ms": samples,
    }


def workload(options):
    """Yield between stages and query batches so the worker can sample memory."""
    (comments, rng), duration = _measure(lambda: _case(options))
    yield "generate", {"elapsed_ms": duration}

    duplicates, duration = _measure(lambda: group_similar_comments(comments))
    yield "duplicates", {"elapsed_ms": duration, "groups": len(duplicates.groups)}

    def prepare_embeddings():
        by_id = {record.id: record for record in comments}
        passages = []
        for i, variant in enumerate(text_variants(comments)):
            if i % 47 == 0:
                continue  # Include partial embedding coverage.
            text = by_id[variant.representative_id].text
            chunks = options["passages"]
            offsets = [j * len(text) // chunks for j in range(chunks + 1)]
            passages.extend(
                Passage(variant.id, left, right) for left, right in zip(offsets, offsets[1:])
            )
        matrix = rng.standard_normal((len(passages), options["dimensions"]), dtype=np.float32)
        return make_embeddings(
            comments,
            passages,
            matrix,
            EmbeddingModel("synthetic", "1", options["dimensions"]),
        )

    embeddings, duration = _measure(prepare_embeddings)
    yield (
        "embeddings",
        {
            "elapsed_ms": duration,
            "indexed_records": len(embeddings.indexed_record_ids),
            "passages": len(embeddings.passages),
            "matrix_bytes": embeddings.passage_vectors.nbytes,
        },
    )

    index, duration = _measure(
        lambda: build_search_index(comments, embeddings=embeddings, duplicates=duplicates)
    )
    yield "search_index", {"elapsed_ms": duration}

    with index:
        queries = rng.standard_normal((options["queries"], options["dimensions"]), dtype=np.float32)
        for percent in _DENSITIES:
            cutoff = max(1, round(percent * options["documents"] / 100))
            selection = Selection(
                document_ids=tuple(f"D{i:04}" for i in range(cutoff)) if percent < 100 else None
            )
            for mode in ("keyword", "semantic", "smart"):
                times = []
                first_hit_ids = []
                for i, vector in enumerate(queries):
                    result, elapsed = _measure(
                        lambda: index.query(
                            _PHRASES[i % len(_PHRASES)],
                            vector=vector if mode != "keyword" else None,
                            selection=selection,
                            mode=mode,
                        )
                    )
                    times.append(elapsed)
                    first_hit_ids.append(result.hits[0].record_id if result.hits else None)
                    if i % 5 == 4:
                        yield "sample", {}
                yield (
                    f"{mode}_{percent}",
                    {
                        **_latencies(times),
                        "selected_count": result.selected_count,
                        "first_hit_ids": first_hit_ids,
                    },
                )

    statistics_options = (
        ("filter", lambda: select_comments(comments, Selection(document_ids=("D0000",)))),
        ("summary", lambda: summarize_comments(comments, duplicates=duplicates)),
        (
            "document_breakdown",
            lambda: compute_breakdown(comments, "document", duplicates=duplicates),
        ),
        ("timeline", lambda: compute_submission_timeline(comments, duplicates=duplicates)),
        (
            "timeline_top_documents",
            lambda: compute_submission_timeline(
                comments, duplicates=duplicates, stack_by="document", top=10
            ),
        ),
    )
    for name, operation in statistics_options:
        times = []
        for _ in range(min(10, options["queries"])):
            _, elapsed = _measure(operation)
            times.append(elapsed)
            yield "sample", {}
        yield name, _latencies(times)

    # Older comparison wheels may not expose a reusable statistics collection.
    statistics_type = getattr(analytics, "StatisticsIndex", None)
    if statistics_type is not None:
        statistics, duration = _measure(lambda: statistics_type(comments, duplicates=duplicates))
        yield "statistics_index", {"elapsed_ms": duration}
        for name, operation in (
            ("timeline_indexed", statistics.timeline),
            (
                "timeline_top_documents_indexed",
                lambda: statistics.timeline(stack_by="document", top=10),
            ),
        ):
            times = []
            for _ in range(min(10, options["queries"])):
                _, elapsed = _measure(operation)
                times.append(elapsed)
                yield "sample", {}
            yield name, _latencies(times)

    # Skip allocating the full dense day/document cross-product when it exceeds budget.
    dense_slots = 366 * options["documents"]
    if dense_slots <= options["dense_bucket_budget"]:
        result, duration = _measure(
            lambda: compute_submission_timeline(
                comments, duplicates=duplicates, stack_by="document"
            )
        )
        yield (
            "timeline_all_documents",
            {
                "elapsed_ms": duration,
                "category_buckets": sum(len(bucket.categories) for bucket in result.buckets),
            },
        )
    else:
        yield "timeline_all_documents", {"skipped": "dense bucket budget", "slots": dense_slots}

    # The pre-optimization wheel has no sparse stack output.
    if "sparse" in signature(compute_submission_timeline).parameters:
        result, duration = _measure(
            lambda: compute_submission_timeline(
                comments, duplicates=duplicates, stack_by="document", sparse=True
            )
        )
        yield (
            "timeline_sparse_documents",
            {
                "elapsed_ms": duration,
                "category_buckets": sum(len(bucket.categories) for bucket in result.buckets),
            },
        )

    # Keep compute-heavy fits bounded and report the actual sample size.
    vectors = dict(list(embeddings.vectors_by_record().items())[: options["fit_records"]])
    subset = tuple(comment for comment in comments if comment.id in vectors)
    topics, duration = _measure(lambda: cluster_topics(subset, vectors, settings=TopicSettings()))
    yield (
        "topics",
        {
            "elapsed_ms": duration,
            "fitted_records": len(topics.fitted_ids),
            "topics": len(topics.topics),
        },
    )
    points, duration = _measure(
        lambda: project_embeddings(vectors, settings=ProjectionSettings(method="pca"))
    )
    yield "pca", {"elapsed_ms": duration, "points": len(points.points)}


def next_measurement(iterator):
    return json.dumps(next(iterator, None), allow_nan=False)

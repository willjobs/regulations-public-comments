"""Focused, synthetic-only Phase 1 benchmarks. Run with analytics extras installed."""

import argparse
import json
import platform
import sqlite3
from collections import defaultdict
from dataclasses import asdict
from itertools import combinations
from math import log2
from pathlib import Path
from statistics import mean, median
from time import perf_counter

from regulations_public_comments.analytics import (
    Comment,
    DuplicateSettings,
    EmbeddingModel,
    MiniLMProvider,
    Passage,
    ProjectionSettings,
    SearchSettings,
    Selection,
    TopicSettings,
    build_search_index,
    cluster_topics,
    embed_comments,
    group_similar_comments,
    make_embeddings,
    project_embeddings,
    text_variants,
)

QUALITY_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "analytics" / "quality.json"


def duplicate_quality(records, labels):
    expected = {
        pair for pair in combinations(sorted(labels), 2) if labels[pair[0]] == labels[pair[1]]
    }
    measurements = []
    for kind, size in [("word", 2), ("word", 3), ("word", 4), ("character", 5)]:
        for threshold in (0.8, 0.85, 0.9):
            for bands, rows in ((16, 4), (8, 8)):
                settings = DuplicateSettings(
                    shingle_kind=kind,
                    shingle_size=size,
                    threshold=threshold,
                    bands=bands,
                    rows_per_band=rows,
                )
                result = group_similar_comments(records, settings)
                pairs = {
                    pair for group in result.groups for pair in combinations(group.record_ids, 2)
                }
                true = len(pairs & expected)
                measurements.append(
                    {
                        "settings": asdict(settings),
                        "precision": true / len(pairs) if pairs else None,
                        "recall": true / len(expected),
                        "false_positive_pairs": sorted(pairs - expected),
                        "missed_pairs": sorted(expected - pairs),
                    }
                )
    return {"records": len(records), "expected_pairs": len(expected), "runs": measurements}


def topic_quality(records, labels, embeddings, duplicates):
    from sklearn.metrics import adjusted_rand_score

    vectors = embeddings.vectors_by_record()
    runs = []
    assignments = {}
    for name, settings in (
        ("hdbscan-default", TopicSettings()),
        ("hdbscan-pca", TopicSettings(pca_dimensions=10)),
        ("kmeans", TopicSettings(algorithm="minibatch-kmeans", kmeans_clusters=4)),
        ("kmeans-seed-7", TopicSettings(algorithm="minibatch-kmeans", kmeans_clusters=4, seed=7)),
    ):
        result = cluster_topics(records, vectors, settings=settings, duplicates=duplicates)
        expected = [labels[record.id] or "noise" for record in records]
        observed = [result.assignments[record.id] or "unassigned" for record in records]
        assignments[name] = observed
        runs.append(
            {
                "name": name,
                "settings": asdict(settings),
                "adjusted_rand_index": adjusted_rand_score(expected, observed),
                "assigned_share": mean(label != "unassigned" for label in observed),
                "noise_recall": mean(
                    actual == "unassigned"
                    for wanted, actual in zip(expected, observed, strict=True)
                    if wanted == "noise"
                ),
                "keywords": [topic.keywords for topic in result.topics],
            }
        )
    return {
        "runs": runs,
        "kmeans_seed_agreement_ari": adjusted_rand_score(
            assignments["kmeans"], assignments["kmeans-seed-7"]
        ),
    }


def retrieval_metrics(hits, grades):
    relevance = [grades.get(hit.record_id, 0) for hit in hits]
    ideal = sorted(grades.values(), reverse=True)[:10]
    return {
        "recall_at_20": sum(score > 0 for score in relevance) / len(grades),
        "precision_at_10": sum(score > 0 for score in relevance[:10]) / 10,
        "reciprocal_rank": next((1 / i for i, score in enumerate(relevance, 1) if score), 0.0),
        "ndcg_at_10": (
            sum((2**grade - 1) / log2(i + 2) for i, grade in enumerate(relevance[:10]))
            / sum((2**grade - 1) / log2(i + 2) for i, grade in enumerate(ideal))
        ),
    }


def search_quality(records, queries, provider, embeddings, duplicates):
    vectors = [provider.embed_query(query["query"]) for query in queries]
    runs = []
    for mode, settings in (
        ("keyword", SearchSettings()),
        ("semantic", SearchSettings()),
        ("smart", SearchSettings()),
        ("smart", SearchSettings(candidate_pool=20)),
        ("smart", SearchSettings(rrf_constant=10)),
    ):
        measurements = []
        with build_search_index(
            records, embeddings=embeddings, duplicates=duplicates, settings=settings
        ) as index:
            for query, vector in zip(queries, vectors, strict=True):
                kwargs = {"vector": vector} if mode != "keyword" else {}
                hits = index.query(query["query"], mode=mode, collapse_groups=False, **kwargs).hits
                scores = retrieval_metrics(hits, query["grades"])
                row = {"query": query["query"], **scores}
                if "evidence" in query:
                    collapsed = index.query(query["query"], mode=mode, **kwargs).hits
                    row["matched_collapsed_evidence"] = any(
                        hit.record_id in query["grades"] and query["evidence"] in hit.evidence.text
                        for hit in collapsed[:3]
                    )
                measurements.append(row)
        runs.append(
            {
                "mode": mode,
                "settings": asdict(settings),
                "metrics": {
                    metric: mean(row[metric] for row in measurements)
                    for metric in (
                        "recall_at_20",
                        "precision_at_10",
                        "reciprocal_rank",
                        "ndcg_at_10",
                    )
                },
                "queries": measurements,
            }
        )
    return runs


def quality_benchmark(model_dir):
    data = json.loads(QUALITY_FIXTURE.read_text(encoding="utf8"))
    duplicate_records = [Comment(key, row["text"]) for key, row in data["duplicates"].items()]
    duplicate_labels = {key: row["label"] for key, row in data["duplicates"].items()}
    records = [
        Comment(key, row.get("repeat_prefix", "") * row.get("prefix_repetitions", 0) + row["text"])
        for key, row in data["records"].items()
    ]
    labels = {key: row["topic"] for key, row in data["records"].items()}
    provider = MiniLMProvider(model_dir)
    embeddings = embed_comments(records, provider)
    duplicates = group_similar_comments(records)
    return {
        "model": asdict(provider.model),
        "records": len(records),
        "passages": len(embeddings.passages),
        "retrieval_duplicate_groups": [group.record_ids for group in duplicates.groups],
        "duplicates": duplicate_quality(duplicate_records, duplicate_labels),
        "topics": topic_quality(records, labels, embeddings, duplicates),
        "search": search_quality(records, data["queries"], provider, embeddings, duplicates),
    }


def duplicate_benchmark(scale):
    base = (
        "Restore the wetlands beside the lower river to buffer floodwater and support "
        "salmon habitat through the winter. Increase native sedge plantings along the shore "
        "and report seasonal water quality and sediment measurements after the first year. "
        "Keep the existing footpaths accessible to nearby residents during restoration."
    )
    examples = [
        ("template", base + " Signed Ada."),
        ("template", base + " Signed Ada."),
        ("template", base + " Signed José."),
        (
            "different",
            base.replace("restore", "drain")
            .replace("Restore", "Drain")
            .replace(
                "buffer floodwater and support salmon habitat",
                "build a parking lot and tractor access",
            ),
        ),
        ("polarity", base.replace("Keep the existing", "Do not keep the existing")),
        ("short", "Clean water now."),
        ("short", "  CLEAN water now. "),
        ("other-short", "No clean water now."),
        ("reordered", ". ".join(reversed(base.rstrip(".").split(". "))) + "."),
        (
            "boilerplate",
            "Thank you for your consideration and please read the following comments. "
            "The report describes wetland flood insurance and a seasonal salmon count in the upper basin.",
        ),
        (
            "other-boilerplate",
            "Thank you for your consideration and please read the following comments. "
            "This objection addresses bus depot traffic and electric vehicle charging fees after midnight.",
        ),
    ]
    records = [Comment(str(i), text) for i, (_, text) in enumerate(examples)]
    labels = {record.id: examples[i][0] for i, record in enumerate(records)}
    records += [Comment(f"volume-{i:06}", examples[i % 3][1]) for i in range(scale)]
    expected = {
        frozenset((left, right))
        for left, right in combinations(labels, 2)
        if labels[left] == labels[right]
    }
    measurements = []
    for method, size in [("word", 3), ("character", 5)]:
        for threshold in [0.80, 0.85, 0.90]:
            settings = DuplicateSettings(
                shingle_kind=method, shingle_size=size, threshold=threshold
            )
            start = perf_counter()
            result = group_similar_comments(records, settings)
            predictions = set()
            for group in result.groups:
                labeled = [record_id for record_id in group.record_ids if record_id in labels]
                predictions.update(frozenset(pair) for pair in combinations(labeled, 2))
            true = len(predictions & expected)
            measurements.append(
                {
                    "settings": asdict(settings),
                    "elapsed_ms": (perf_counter() - start) * 1000,
                    "precision": true / len(predictions) if predictions else None,
                    "recall": true / len(expected),
                    "false_positive_pairs": sorted(sorted(pair) for pair in predictions - expected),
                    "missed_pairs": sorted(sorted(pair) for pair in expected - predictions),
                }
            )
    return {"records": len(records), "labeled_records": len(labels), "runs": measurements}


def search_benchmark(count=10_000, queries=40):
    import numpy as np

    dims = 384
    rng = np.random.default_rng(42)
    corpus = tuple(
        Comment(
            f"C{i:06}",
            f"Submission {i} discusses {['wetland buffers', 'electric buses', 'patient records'][i % 3]} and public funding.",
            document_id=f"D{i % 10}",
        )
        for i in range(count)
    )
    by_id = {item.id: item for item in corpus}
    matrix = rng.standard_normal((count, dims), dtype=np.float32)
    passages = [
        Passage(variant.id, 0, len(by_id[variant.representative_id].text))
        for variant in text_variants(corpus)
    ]
    start = perf_counter()
    embeddings = make_embeddings(corpus, passages, matrix, EmbeddingModel("synthetic", "1", dims))
    vector_ms = (perf_counter() - start) * 1000
    start = perf_counter()
    with build_search_index(
        corpus, embeddings=embeddings, settings=SearchSettings(candidate_pool=100)
    ) as index:
        build_ms = (perf_counter() - start) * 1000
        first = perf_counter()
        index.query("wetland buffers", vector=matrix[0])
        cold_query_ms = (perf_counter() - first) * 1000
        measures = defaultdict(list)
        for query in range(queries):
            text = ["wetland buffers", "electric buses", "patient records"][query % 3]
            for label, config in [
                ("keyword", {"mode": "keyword"}),
                ("semantic", {"mode": "semantic", "vector": matrix[query % count]}),
                ("hybrid", {"vector": matrix[query % count]}),
                (
                    "hybrid_10pct",
                    {
                        "vector": matrix[query % count],
                        "selection": Selection(document_ids=("D3",)),
                    },
                ),
            ]:
                t0 = perf_counter()
                hits = index.query(text, **config).hits
                measures[label].append((perf_counter() - t0) * 1000)
                assert hits
        keyword = index.query("wetland buffers", mode="keyword").hits
        keyword_precision = sum("wetland buffers" in hit.evidence.text for hit in keyword) / len(
            keyword
        )
    return {
        "passages": count,
        "dimensions": dims,
        "queries_per_mode": queries,
        "vector_ms": vector_ms,
        "index_build_ms": build_ms,
        "cold_hybrid_ms": cold_query_ms,
        "keyword_precision_at_20": keyword_precision,
        "matrix_bytes": matrix.nbytes,
        "query_ms": {
            label: {"p50": median(values), "p95": float(np.quantile(values, 0.95))}
            for label, values in measures.items()
        },
    }


def neighborhood_overlap(rows, points, k=10):
    import numpy as np

    def neighbors(values):
        delta = values[:, None, :] - values[None, :, :]
        distance = (delta * delta).sum(axis=2)
        np.fill_diagonal(distance, np.inf)
        return np.argsort(distance, axis=1)[:, :k]

    original, projected = neighbors(rows), neighbors(points)
    return sum(len(set(a) & set(b)) / k for a, b in zip(original, projected, strict=True)) / len(
        rows
    )


def projection_inputs():
    import numpy as np

    rng = np.random.default_rng(42)
    centers = rng.normal(size=(5, 32))
    rows = np.vstack([center + rng.normal(scale=0.6, size=(100, 32)) for center in centers])
    rows /= np.linalg.norm(rows, axis=1, keepdims=True)
    return rows


def topic_benchmark():
    import numpy as np

    rows = projection_inputs()
    generator = np.random.default_rng(7)
    noise = generator.normal(size=(25, 32))
    source = (
        "wetland buffers salmon",
        "electric depot charging",
        "clinic privacy retention",
        "airport aircraft runway",
        "coastal fishing quota",
    )
    records = [
        Comment(f"C{i:06}", f"Please consider {source[i // 100]} and {source[i // 100]}.")
        for i in range(len(rows))
    ]
    records.extend(
        Comment(f"N{i:06}", "Public event schedule and open meeting.") for i in range(len(noise))
    )
    vectors = dict(zip((record.id for record in records), np.vstack((rows, noise)), strict=True))
    results = []
    for settings in (
        TopicSettings(min_cluster_size=15, min_samples=5),
        TopicSettings(min_cluster_size=15, min_samples=5, pca_dimensions=16),
        TopicSettings(min_cluster_size=15, algorithm="minibatch-kmeans", seed=42),
        TopicSettings(min_cluster_size=15, algorithm="minibatch-kmeans", seed=7),
    ):
        start = perf_counter()
        result = cluster_topics(records, vectors, settings=settings)
        results.append(
            {
                "settings": asdict(settings),
                "elapsed_ms": (perf_counter() - start) * 1000,
                "topics": len(result.topics),
                "unassigned": len(result.unassigned_ids),
                "noise_unassigned": sum(key.startswith("N") for key in result.unassigned_ids),
                "keywords": [topic.keywords[:3] for topic in result.topics],
            }
        )
    return {"records": len(records), "dimensions": rows.shape[1], "results": results}


def projection_benchmark():
    import numpy as np

    rows = projection_inputs()
    vectors = {f"C{i:06}": row for i, row in enumerate(rows)}
    results = {}
    for requested in ("pca", "umap", "umap"):
        start = perf_counter()
        result = project_embeddings(vectors, settings=ProjectionSettings(requested))
        elapsed_ms = (perf_counter() - start) * 1000
        points = np.array([(point.x, point.y) for point in result.points])
        label = requested if requested not in results else "umap_warm"
        results[label] = {
            "actual_method": result.method,
            "reason": result.fallback_reason,
            "elapsed_ms": elapsed_ms,
            "neighbor_overlap_at_10": neighborhood_overlap(rows, points),
        }
    return {"records": len(rows), "dimensions": rows.shape[1], "results": results}


def inference_benchmark(model_dir):
    source = [
        Comment("wetland", "Restore wetland buffers and protect tidal salmon habitat."),
        Comment(
            "privacy", "Require clinics to delete confidential patient records after five years."
        ),
        Comment(
            "long",
            "The attached notice sets out the process for filing comments. " * 60
            + "Electric bus depot charging will require overnight grid upgrades.",
        ),
    ]
    start = perf_counter()
    provider = MiniLMProvider(model_dir)
    init_ms = (perf_counter() - start) * 1000
    timings = []
    for _ in range(5):
        start = perf_counter()
        result = embed_comments(source, provider)
        timings.append((perf_counter() - start) * 1000)
    relevant = {
        "wetland": "wetland buffers and salmon",
        "privacy": "privacy of clinical patient records",
        "long": "electric bus overnight charging",
    }
    found = {}
    query_inference = []
    with build_search_index(source, embeddings=result) as index:
        for key, query in relevant.items():
            start = perf_counter()
            vector = provider.embed_query(query)
            query_inference.append((perf_counter() - start) * 1000)
            hit = index.query(vector=vector, mode="semantic", limit=1).hits[0]
            found[key] = {
                "matched": hit.record_id,
                "start": hit.evidence.start,
                "end": hit.evidence.end,
                "expected": hit.record_id == key,
            }
    return {
        "initialization_ms": init_ms,
        "embed_first_ms": timings[0],
        "embed_warm_median_ms": median(timings[1:]),
        "passages": len(result.passages),
        "query_inference_ms": query_inference,
        "checks": found,
    }


if __name__ == "__main__":
    import numpy
    import sklearn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--only", choices=["duplicate", "search", "topics", "projection", "inference", "quality"]
    )
    parser.add_argument("--size", type=int, default=10_000)
    parser.add_argument("--queries", type=int, default=40)
    parser.add_argument("--model-dir", type=Path)
    args = parser.parse_args()
    if args.size < 10 or args.queries < 1:
        parser.error("Use at least 10 records and one query per mode.")
    result = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "numpy": numpy.__version__,
        "sklearn": sklearn.__version__,
        "sqlite": sqlite3.sqlite_version,
    }
    if args.only in (None, "duplicate"):
        result["duplicate"] = duplicate_benchmark(args.size)
    if args.only in (None, "search"):
        result["search"] = search_benchmark(args.size, args.queries)
    if args.only in (None, "topics"):
        result["topics"] = topic_benchmark()
    if args.only in (None, "projection"):
        result["projection"] = projection_benchmark()
    if args.model_dir is not None and args.only in (None, "inference"):
        result["inference"] = inference_benchmark(args.model_dir)
    if args.only == "quality":
        result["quality"] = quality_benchmark(args.model_dir)
    try:
        import resource
    except ImportError:
        pass
    else:
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        result["peak_process_rss_bytes"] = rss if platform.system() == "Darwin" else rss * 1024
    print(json.dumps(result, indent=2, allow_nan=False))

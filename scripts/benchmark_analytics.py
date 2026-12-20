"""Focused, synthetic-only Phase 1 benchmarks. Run with analytics extras installed."""

import argparse
import json
import platform
import sqlite3
from collections import defaultdict
from dataclasses import asdict
from itertools import combinations
from pathlib import Path
from statistics import median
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
        "--only", choices=["duplicate", "search", "topics", "projection", "inference"]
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
    try:
        import resource
    except ImportError:
        pass
    else:
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        result["peak_process_rss_bytes"] = rss if platform.system() == "Darwin" else rss * 1024
    print(json.dumps(result, indent=2, allow_nan=False))

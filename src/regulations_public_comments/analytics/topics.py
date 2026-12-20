"""Cluster distinct messages and label topics with class-based TF-IDF."""

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from importlib import import_module
from typing import TYPE_CHECKING, Literal

from .duplicates import DuplicateResult, normalize_text, text_digest, validate_duplicates
from .embeddings import _unit_rows
from .schema import Comment, has_text

if TYPE_CHECKING:
    from numpy.typing import ArrayLike

TOPIC_VERSION = "ctfidf-2"
_TERMS = re.compile(r"[^\W\d_][^\W_]+")
_GENERIC = frozenset(
    "agency comment comments docket proposal proposed regulation rule thank writing".split()
)


@dataclass(frozen=True)
class TopicSettings:
    min_cluster_size: int = 5
    min_samples: int = 3
    algorithm: Literal["hdbscan", "minibatch-kmeans"] = "hdbscan"
    pca_dimensions: int | None = None
    keyword_count: int = 6
    representative_count: int = 3
    seed: int = 42
    kmeans_clusters: int = 5
    kmeans_min_similarity: float = 0.65
    extra_stop_words: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.min_cluster_size < 2 or self.min_samples < 1:
            raise ValueError("Invalid topic cluster size or sample count")
        if self.algorithm not in ("hdbscan", "minibatch-kmeans"):
            raise ValueError("Unknown topic algorithm")
        if self.pca_dimensions is not None and self.pca_dimensions < 1:
            raise ValueError("PCA dimension must be positive")
        if min(self.keyword_count, self.representative_count, self.kmeans_clusters) < 1:
            raise ValueError("Topic output sizes must be positive")
        if not 0 <= self.kmeans_min_similarity <= 1:
            raise ValueError("K-means similarity must be in [0, 1]")


@dataclass(frozen=True)
class Topic:
    id: str
    keywords: tuple[str, ...]
    representative_ids: tuple[str, ...]
    distinct_message_ids: tuple[str, ...]
    record_ids: tuple[str, ...]


@dataclass(frozen=True)
class TopicResult:
    topics: tuple[Topic, ...]
    assignments: dict[str, str | None]
    fitted_ids: tuple[str, ...]
    missing_embedding_ids: tuple[str, ...]
    unassigned_ids: tuple[str, ...]
    settings: TopicSettings
    version: str = TOPIC_VERSION
    representative_substitutions: dict[str, str] = field(default_factory=dict)


def _terms(text: str, stop_words: frozenset[str]) -> Iterable[str]:
    words = _TERMS.findall(normalize_text(text))
    yield from (word for word in words if word not in stop_words)
    yield from (
        f"{first} {second}"
        for first, second in zip(words, words[1:])
        if first not in stop_words and second not in stop_words
    )


def _labels(matrix: "ArrayLike", settings: TopicSettings) -> list[int]:
    import numpy as np

    values = np.asarray(matrix)
    if len(values) < settings.min_cluster_size or (
        settings.algorithm == "hdbscan" and len(values) < settings.min_samples
    ):
        return [-1] * len(values)
    if np.max(np.ptp(values, axis=0)) <= 1e-6:
        return [-1] * len(values)
    cluster = import_module("sklearn.cluster")
    if settings.pca_dimensions is not None:
        dimensions = min(settings.pca_dimensions, *values.shape)
        if dimensions < values.shape[1]:
            pca = import_module("sklearn.decomposition").PCA(
                n_components=dimensions, svd_solver="full"
            )
            values = pca.fit_transform(values)
    if settings.algorithm == "hdbscan":
        labels = cluster.HDBSCAN(
            min_cluster_size=settings.min_cluster_size,
            min_samples=settings.min_samples,
            n_jobs=1,
            copy=True,
        ).fit_predict(values)
        return list(map(int, labels))

    count = min(settings.kmeans_clusters, len(values) // settings.min_cluster_size)
    if count < 2:
        return [-1] * len(values)
    estimator = cluster.MiniBatchKMeans(
        n_clusters=count, random_state=settings.seed, n_init=3, batch_size=256
    )
    labels = estimator.fit_predict(values)
    centers = estimator.cluster_centers_[labels]
    norms = np.linalg.norm(values, axis=1) * np.linalg.norm(centers, axis=1)
    similarity = np.divide(
        np.einsum("ij,ij->i", values, centers), norms, out=np.zeros(len(values)), where=norms > 0
    )
    return [
        int(label) if score >= settings.kmeans_min_similarity else -1
        for label, score in zip(labels, similarity, strict=True)
    ]


def cluster_topics(
    comments: Iterable[Comment],
    vectors: Mapping[str, "ArrayLike"],
    *,
    duplicates: DuplicateResult | None = None,
    settings: TopicSettings = TopicSettings(),
) -> TopicResult:
    """Fit a topic model on distinct representatives with vectors and propagate group labels."""
    import numpy as np

    from .schema import index_comments

    records = index_comments(comments)
    if vectors.keys() - records.keys():
        raise ValueError("Topic vectors contain unknown comment IDs")
    group_members: dict[str, tuple[str, ...]] = {}
    substitutions: dict[str, str] = {}
    if duplicates is not None:
        validate_duplicates(records, duplicates)
        for group in duplicates.groups:
            canonical = group.representative_id
            chosen = canonical
            if canonical not in vectors:
                chosen = next((key for key in group.record_ids if key in vectors), canonical)
            if chosen != canonical:
                substitutions[canonical] = chosen
            group_members[chosen] = group.record_ids
    distinct = tuple(
        key
        for key, record in records.items()
        if has_text(record)
        and (duplicates is None or duplicates.assignments[key] is None or key in group_members)
    )
    fitted = tuple(key for key in distinct if key in vectors)
    missing = tuple(key for key in distinct if key not in vectors)
    assignments: dict[str, str | None] = dict.fromkeys(records)
    if not fitted:
        return TopicResult(
            (),
            assignments,
            fitted,
            missing,
            distinct,
            settings,
            representative_substitutions=substitutions,
        )

    rows = _unit_rows(np.asarray([vectors[key] for key in fitted], dtype=np.float32))
    buckets: dict[int, list[int]] = defaultdict(list)
    for index, label in enumerate(_labels(rows, settings)):
        if label >= 0:
            buckets[label].append(index)
    groups = [indices for indices in buckets.values() if len(indices) >= settings.min_cluster_size]
    if not groups:
        return TopicResult(
            (),
            assignments,
            fitted,
            missing,
            distinct,
            settings,
            representative_substitutions=substitutions,
        )
    sklearn_stops = import_module("sklearn.feature_extraction.text").ENGLISH_STOP_WORDS
    stops = (
        frozenset(sklearn_stops)
        | _GENERIC
        | frozenset(normalize_text(word) for word in settings.extra_stop_words)
    )
    classes = [
        Counter(
            term for index in indices for term in _terms(records[fitted[index]].text or "", stops)
        )
        for indices in groups
    ]
    global_frequency: Counter[str] = Counter()
    for counter in classes:
        global_frequency.update(counter)
    avg_size = global_frequency.total() / len(classes)
    topics = []
    assigned_representatives: set[str] = set()
    for indices, counts in zip(groups, classes, strict=True):
        size = counts.total()
        keywords = tuple(
            sorted(
                counts,
                key=lambda term: (
                    -counts[term] / size * np.log1p(avg_size / global_frequency[term]),
                    term,
                ),
            )[: settings.keyword_count]
        )
        representative_ids = tuple(fitted[index] for index in indices)
        assigned_representatives.update(representative_ids)
        topic_id = "t-" + text_digest(json.dumps(representative_ids, ensure_ascii=False))
        members = tuple(
            sorted(
                record_id
                for key in representative_ids
                for record_id in group_members.get(key, (key,))
            )
        )
        for key in members:
            assignments[key] = topic_id
        center = rows[indices].mean(axis=0)
        scores = rows[indices] @ center
        leaders = sorted(
            zip(indices, scores, strict=True), key=lambda pair: (-pair[1], fitted[pair[0]])
        )
        examples = tuple(fitted[index] for index, _ in leaders[: settings.representative_count])
        topics.append(Topic(topic_id, keywords, examples, representative_ids, members))
    return TopicResult(
        tuple(sorted(topics, key=lambda topic: (-len(topic.distinct_message_ids), topic.id))),
        assignments,
        fitted,
        missing,
        tuple(key for key in distinct if key not in assigned_representatives),
        settings,
        representative_substitutions=substitutions,
    )

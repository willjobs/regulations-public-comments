"""Model the topics of a library document from the vectors of its distinct messages."""

import re
from collections import Counter
from importlib import import_module

from regulations_public_comments.analytics.duplicates import normalize_text

LIBRARY_TOPIC_VERSION = "library-topics-1"
# A cluster holding more than this share of the distinct messages is divided.
DOMINANT_SHARE = 0.4
SPLIT_CLUSTERS = 8
# Below this cosine silhouette there is no structure worth publishing inside a cluster.
MIN_SILHOUETTE = 0.1
SILHOUETTE_SAMPLE = 4000
SEED = 42
KEYWORD_COUNT = 6
# A keyword must occur in this many distinct messages, so a rare name or town cannot label
# a topic.
KEYWORD_SUPPORT = 5
_TERMS = re.compile(r"[^\W\d_][^\W_]+")
_GENERIC = (
    "agency com comment comments docket http https proposal proposed regulation rule thank "
    "writing www"
).split()


def _split(rows, min_size):
    """Divide one cluster with the k-means solution that has the best silhouette."""
    cluster = import_module("sklearn.cluster")
    metrics = import_module("sklearn.metrics")
    best, chosen = MIN_SILHOUETTE, None
    for count in range(2, min(SPLIT_CLUSTERS, len(rows) // min_size) + 1):
        labels = cluster.KMeans(count, random_state=SEED, n_init=4).fit_predict(rows)
        if len(set(labels)) < 2:
            continue
        score = metrics.silhouette_score(
            rows,
            labels,
            metric="cosine",
            sample_size=min(SILHOUETTE_SAMPLE, len(rows)),
            random_state=SEED,
        )
        if score > best:
            best, chosen = score, labels
    return chosen


def cluster_messages(vectors, *, min_cluster_size, min_samples):
    """Return the row indices of each cluster, largest first.

    HDBSCAN finds the clusters. One that holds more than DOMINANT_SHARE of all rows is
    divided with k-means when a division has enough silhouette support. Rows in no cluster
    are left out.
    """
    np = import_module("numpy")
    rows = np.asarray(vectors, dtype=np.float32)
    if len(rows) < max(min_cluster_size, min_samples):
        return []
    norms = np.linalg.norm(rows, axis=1, keepdims=True)
    rows = rows / np.where(norms > 0, norms, 1)
    if np.max(np.ptp(rows, axis=0)) <= 1e-6:
        return []
    labels = (
        import_module("sklearn.cluster")
        .HDBSCAN(min_cluster_size=min_cluster_size, min_samples=min_samples, n_jobs=1, copy=True)
        .fit_predict(rows)
    )
    pending = [np.flatnonzero(labels == label) for label in sorted(set(labels) - {-1})]
    clusters = []
    while pending:
        members = pending.pop(0)
        parts = None
        if len(members) > DOMINANT_SHARE * len(rows):
            parts = _split(rows[members], min_cluster_size)
        if parts is None:
            clusters.append(members)
            continue
        divided = [members[parts == part] for part in sorted(set(parts))]
        pending.extend(part for part in divided if len(part) >= min_cluster_size)
    result = []
    for members in clusters:
        # Nearest to the centre first, so that examples are typical of the cluster.
        scores = rows[members] @ rows[members].mean(axis=0)
        order = sorted(range(len(members)), key=lambda i: (-scores[i], members[i]))
        result.append([int(members[i]) for i in order])
    return sorted(result, key=lambda members: (-len(members), min(members)))


def _document_terms(text, stops):
    words = _TERMS.findall(normalize_text(text))
    terms = {word for word in words if word not in stops}
    terms.update(
        f"{first} {second}"
        for first, second in zip(words, words[1:])
        if first not in stops and second not in stops
    )
    return terms


def topic_keywords(texts, clusters, *, stop_words=()):
    """Label each cluster with terms that set its messages apart from the other messages."""
    np = import_module("numpy")
    stops = (
        frozenset(import_module("sklearn.feature_extraction.text").ENGLISH_STOP_WORDS)
        | frozenset(_GENERIC)
        | frozenset(normalize_text(word) for word in stop_words)
    )
    documents = [_document_terms(text, stops) for text in texts]
    total = Counter(term for terms in documents for term in terms)
    result = []
    for members in clusters:
        inside = Counter(term for index in members for term in documents[index])
        outside = max(1, len(documents) - len(members))
        scores = {}
        for term, count in inside.items():
            if total[term] >= KEYWORD_SUPPORT:
                here, elsewhere = count / len(members), (total[term] - count) / outside
                scores[term] = here * np.log((here + 0.01) / (elsewhere + 0.01))
        chosen, used = [], set()
        for term in sorted(scores, key=lambda term: (-scores[term], -len(term.split()), term)):
            # Each word appears in one keyword only.
            if used.isdisjoint(words := term.split()):
                chosen.append(term)
                used.update(words)
            if len(chosen) == KEYWORD_COUNT:
                break
        result.append(chosen)
    return result

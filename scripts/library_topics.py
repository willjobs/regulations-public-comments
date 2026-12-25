"""Model the topics of a library document from the vectors of its distinct messages."""

import re
from collections import Counter
from importlib import import_module
from os.path import commonprefix

from regulations_public_comments.analytics.duplicates import normalize_text

LIBRARY_TOPIC_VERSION = "library-topics-2"
# A cluster holding more than this share of the distinct messages is divided.
DOMINANT_SHARE = 0.4
SPLIT_CLUSTERS = 8
# Below this cosine silhouette there is no structure worth publishing inside a cluster.
MIN_SILHOUETTE = 0.1
SILHOUETTE_SAMPLE = 4000
SEED = 42
KEYWORD_COUNT = 4
# A keyword also occurs in this share of its topic, and a phrase counts for more than a word.
KEYWORD_SHARE = 0.2
PHRASE_WEIGHT = 1.2
REPEAT_WEIGHT = 0.7
REPEAT_CAP = 6
REUSE_WEIGHT = 0.4
# A keyword must occur in this many distinct messages, so a rare name or town cannot label
# a topic.
KEYWORD_SUPPORT = 5
_TERMS = re.compile(r"[^\W\d_][^\W_]+")
_WORDS = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
_SEGMENTS = re.compile(r"[.!?;:,()\[\]{}\"“”\n\r/|—–…•*]+|[ \t]-+[ \t]")
# Words about commenting itself, and common verbs and adverbs that say little about a subject.
_GENERIC = (
    "agency com comment comments docket http https proposal proposed regulation rule thank "
    "writing www don doesn isn aren won just like really make makes making need needs want "
    "blm blms oppose support strongly urge ask asks believe believes look let know think keep "
    "feel help helps say says said actually intend include includes including instead provide "
    "provides ensure ensures continue allow allows use uses using new way ways time year years "
    "today long matters follow depend relied rely move moves opposite direction happens "
    "proposing virtually"
).split()
# Single words with these endings are adverbs or past forms far more often than subjects.
_WEAK_ENDINGS = ("ly", "ed")
_STRONG = frozenset("breed family feed seed shed supply watershed weed".split())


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


def _stem(word):
    if len(word) > 3 and word.endswith("ies"):
        return word[:-3] + "y"
    return word[:-1] if len(word) > 3 and word.endswith("s") and word[-2] != "s" else word


def _similar(first, second):
    """Whether two words are forms of one another, such as "tribes" and "tribal"."""
    first, second = _stem(first), _stem(second)
    if first == second:
        return True
    shared = len(commonprefix((first, second)))
    return shared >= 4 and shared >= min(len(first), len(second)) - 1


def _document_terms(text, stops):
    """Words and two-word phrases that occur as written.

    A phrase never crosses punctuation, a line break, a number or a removed word.
    """
    terms = Counter()
    for segment in _SEGMENTS.split(text):
        previous = None
        for match in _WORDS.finditer(normalize_text(segment)):
            word = match[0].removesuffix("'s").removesuffix("’s")
            weak = word.endswith(_WEAK_ENDINGS) and word not in _STRONG
            if weak or word in stops or not _TERMS.fullmatch(word):
                previous = None
                continue
            terms[word] += 1
            if previous:
                terms[f"{previous} {word}"] += 1
            previous = word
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
    total = Counter(term for terms in documents for term in terms.keys())
    result, taken = [], set()
    for members in clusters:
        inside = Counter(term for index in members for term in documents[index].keys())
        occurrences = Counter()
        for index in members:
            occurrences.update(documents[index])
        outside = max(1, len(documents) - len(members))
        needed = max(2, int(-(-len(members) * KEYWORD_SHARE // 1)))
        scores = {}
        for term, count in inside.items():
            if total[term] >= KEYWORD_SUPPORT and count >= needed:
                here, elsewhere = count / len(members), (total[term] - count) / outside
                score = here * np.log((here + 0.01) / (elsewhere + 0.01))
                # A subject is mentioned more than once, and a phrase says more than a word.
                score *= min(occurrences[term] / count, REPEAT_CAP) ** REPEAT_WEIGHT
                scores[term] = score * (PHRASE_WEIGHT if " " in term else 1)
        chosen, used = [], []
        # Terms that name a larger topic are worth less, so topics get distinct names.
        for term in taken & scores.keys():
            scores[term] *= REUSE_WEIGHT
        for term in sorted(scores, key=lambda term: (-scores[term], -len(term.split()), term)):
            words = term.split()
            if not any(_similar(word, other) for word in words for other in used):
                chosen.append(term)
                used.extend(words)
            if len(chosen) == KEYWORD_COUNT:
                break
        taken.update(chosen)
        result.append(chosen)
    return result

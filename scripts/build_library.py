"""Build the pre-computed library of featured analyses from the public Mirrulations archive.

Every published comment on a document is analyzed, using its submitted text and then the text of
its attachments. The published snapshot holds a uniform random sample of comments plus exact
numbers over all of them. Comments whose submitted text has contact details or addresses are
counted but never quoted, listed or linked. Such details in attachment text are masked.
"""

import argparse
import hashlib
import heapq
import json
import os
import re
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

import library_attachments
import requests
from automatic_featured import (
    agency_first,
    encode,
    load_package,
    package_entry,
    published_total,
    write_package,
)
from discovery_assets import MAX_SNAPSHOT
from library_text import (
    SIGNATURE_MASK,
    analysis_text,
    attachment_analysis_text,
    body_start,
    has_contact,
    has_signature,
    hide_signature,
    is_placeholder,
    mask_attachment,
    shared_wording,
    shown_attachments,
    without_repeats,
)
from library_topics import LIBRARY_TOPIC_VERSION, SEED, cluster_messages, topic_keywords
from prepare_explorer_snapshot import (
    COLORS,
    DOCUMENT_ID,
    MARKUP_TERMS,
    ROOT,
    explorer_comments,
    explorer_record,
    unit_positions,
)
from refresh_discovery import CURATED_SAMPLE, posted_counts

from regulations_public_comments._mirrulations import MIRROR
from regulations_public_comments.analytics import (
    MiniLMProvider,
    ProjectionSettings,
    embed_comments,
    group_similar_comments,
    project_embeddings,
)
from regulations_public_comments.analytics._words import WORDS_VERSION, standout_words
from regulations_public_comments.analytics.duplicates import DUPLICATE_VERSION
from regulations_public_comments.analytics.embeddings import MINILM_REVISION
from regulations_public_comments.analytics.schema import calendar_date, has_text

DOCKETS = ROOT / "library/dockets.json"
# Stored analyses are reused until this, the topic, duplicate, word or embedding version, the docket
# entry or the archive listing changes. Editing the code or uv.lock alone rebuilds nothing, so
# bump this with any change to what the analysis or the screening of comments puts out,
# including one that comes from a dependency upgrade. A rebuild of every docket takes hours.
LIBRARY_ANALYSIS_VERSION = "library-analysis-3"
MAX_LIBRARY_ENTRIES = 60
MAX_LIBRARY_MANIFEST = 256_000
MAX_LIBRARY_PACKAGE = 60_000_000
# Uncompressed snapshots are what the site serves.
MAX_LIBRARY_SITE = 150_000_000
# A weekly library tolerates several missed or failed runs.
LIBRARY_MAX_AGE = timedelta(days=45)
LIBRARY_LIMITS = {
    "max_entries": MAX_LIBRARY_ENTRIES,
    "max_age": LIBRARY_MAX_AGE,
    "max_size": MAX_LIBRARY_PACKAGE,
    "max_manifest": MAX_LIBRARY_MANIFEST,
}

THREADS = 32
ATTEMPTS = 4
DOWNLOAD_SECONDS = 900
MAX_LIST_BYTES = 2_000_000
MAX_COMMENT_BYTES = 2_000_000
MAX_KEYS = 500_000
# The share of listed files that may fail before a docket is rejected.
FAILURE_RATE = 0.001
MAX_TOPICS = 12
MAX_GROUPS = 20
# Beyond this many distinct messages, larger clusters keep the topic list readable.
DISTINCT_PER_CLUSTER_STEP = 2000
# How many members of a group are tried for a copy that does not end in a name.
UNSIGNED_SEARCH = 200
# What the dataset description says about text that the analysis leaves out.
ATTACHMENT_NOTE = "Attachment text is not analyzed."
# How much of one comment's attachments is embedded, which keeps the cost of long documents
# bounded. Grouping reads all of it.
EMBEDDED_ATTACHMENT_CHARS = 8000
# Keywords are read from this much of one comment, which bounds memory.
KEYWORD_CHARS = 20_000
# Attachment text shown for one comment, lowered in turn while a snapshot is too large.
SHOWN_ATTACHMENT_CHARS = (6000, 3000, 1500)
SIGNATURE_NOTE = (
    "Signatures are removed where the code recognized them. The official record linked from "
    "each comment has the full text."
)
MIN_CLUSTER_SIZE = 5
MIN_SAMPLES = 3
TOPIC_COLORS = (*COLORS, "#a3324f", "#3f7d3a", "#6b5b2e", "#2b5f9e", "#8a4b7a", "#4f5d66")
STOP_WORDS = (*MARKUP_TERMS, "ndash", "mdash", "hellip", "apos")
UNREADABLE = (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, OSError)
_FOLDER = re.compile(r"[A-Z0-9]+(?:[-_][A-Z0-9]+)*")


def load_dockets(path):
    """Read and strictly validate the list of documents that the library covers."""
    entries = json.loads(path.read_bytes())
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_LIBRARY_ENTRIES:
        raise ValueError(f"Expected 1 to {MAX_LIBRARY_ENTRIES} dockets")
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or not (
            {"document", "agency", "title"}
            <= entry.keys()
            <= {"document", "agency", "title", "mirrorFolder"}
        ):
            raise ValueError(
                "Each docket needs document, agency, title and optionally mirrorFolder"
            )
        if not all(isinstance(value, str) and value.strip() == value for value in entry.values()):
            raise ValueError("Docket values must be trimmed text")
        document = entry["document"]
        if not DOCUMENT_ID.fullmatch(document) or len(document) > 64 or document in seen:
            raise ValueError(f"Invalid or repeated document ID: {document!r}")
        if not 0 < len(entry["agency"]) <= 20 or not 0 < len(entry["title"]) <= 200:
            raise ValueError(f"Invalid agency or title for {document}")
        if "mirrorFolder" in entry and not _FOLDER.fullmatch(entry["mirrorFolder"]):
            raise ValueError(f"Invalid mirror folder for {document}")
        seen.add(document)
    return entries


class Mirror:
    """Read the public archive over HTTPS with one session for each thread."""

    def __init__(self):
        self._local = threading.local()

    def __reduce__(self):
        # Sessions stay behind when the reader is passed to a worker process.
        return type(self), ()

    def _session(self):
        if not hasattr(self._local, "session"):
            self._local.session = requests.Session()
        return self._local.session

    def save(self, url, path, limit, *, truncate=False, seconds=300):
        """Stream one archive object to a file, refusing other hosts and redirects."""
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != urlsplit(MIRROR).netloc:
            raise ValueError("Not an archive address")
        deadline = time.monotonic() + seconds
        with self._session().get(
            url, timeout=(10, 30), stream=True, allow_redirects=False
        ) as response:
            if response.status_code != 200:
                raise ValueError(f"The archive answered {response.status_code}")
            left = limit
            with path.open("wb") as output:
                for chunk in response.iter_content(131072):
                    if len(chunk) > left:
                        if not truncate:
                            raise ValueError("Oversized archive response")
                        output.write(chunk[:left])
                        return
                    if time.monotonic() >= deadline:
                        raise ValueError("The download took too long")
                    output.write(chunk)
                    left -= len(chunk)

    def get(self, url, params=None, limit=MAX_COMMENT_BYTES):
        with self._session().get(url, params=params, timeout=(10, 30), stream=True) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_content(65536):
                body += chunk
                if len(body) > limit:
                    raise ValueError("Oversized archive response")
            return bytes(body)


def with_retries(action, sleep=time.sleep):
    for attempt in range(ATTEMPTS):
        try:
            return action()
        except UNREADABLE:
            if attempt == ATTEMPTS - 1:
                raise
            sleep(2**attempt)


def parse_listing(raw):
    """Parse one S3 listing page, refusing document type declarations and entities."""
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError("Unexpected declaration in an archive listing")
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as error:
        raise ValueError("Malformed archive listing") from error
    space = root.tag.partition("}")[0] + "}" if root.tag.startswith("{") else ""
    if root.tag != f"{space}ListBucketResult":
        raise ValueError("Unexpected archive listing")
    keys = [
        tuple(
            item.findtext(f"{space}{name}", "") for name in ("Key", "Size", "ETag", "LastModified")
        )
        for item in root.findall(f"{space}Contents")
    ]
    token = None
    if root.findtext(f"{space}IsTruncated") == "true":
        token = root.findtext(f"{space}NextContinuationToken")
        if not token:
            raise ValueError("Truncated archive listing without a continuation token")
    return keys, token


def comment_prefix(entry):
    document = entry["document"]
    docket = document.rsplit("-", 1)[0]
    folder = entry.get("mirrorFolder", document.partition("-")[0])
    return f"raw-data/{folder}/{docket}/text-{docket}/comments/"


def list_keys(mirror, prefix, *, sleep=time.sleep):
    keys, token, seen = [], None, set()
    while True:
        params = {"list-type": "2", "prefix": prefix}
        if token:
            params["continuation-token"] = token
        page, token = with_retries(
            lambda params=params: parse_listing(
                mirror.get(f"{MIRROR}/", params, limit=MAX_LIST_BYTES)
            ),
            sleep,
        )
        keys += [item for item in page if item[0].startswith(prefix)]
        if len(keys) > MAX_KEYS:
            raise ValueError("Archive listing is larger than expected")
        if not token:
            return sorted(keys)
        if token in seen:
            raise ValueError("Archive listing repeats a continuation token")
        seen.add(token)


def list_comments(mirror, prefix, *, sleep=time.sleep):
    return [
        item
        for item in list_keys(mirror, prefix, sleep=sleep)
        if item[0].endswith(".json") and "/" not in item[0].removeprefix(prefix)
    ]


def list_inputs(mirror, entry, *, sleep=time.sleep):
    """List the comment files of a docket, then its attachments and their extracted text."""
    prefix = comment_prefix(entry)
    listing = list_comments(mirror, prefix, sleep=sleep)
    if listing:
        for other in library_attachments.prefixes(prefix):
            listing += list_keys(mirror, other, sleep=sleep)
    return listing


def public_slots(files):
    """The numbers of the attachments that a record lists and does not restrict."""
    slots = set()
    for item in files:
        attributes = item.get("attributes") or {}
        if attributes.get("restrictReasonType"):
            continue
        for variant in attributes.get("fileFormats") or ():
            name = str(variant.get("fileUrl") or "").rsplit("/", 1)[-1]
            if match := re.fullmatch(r"attachment_(\d{1,3})\.\w{1,5}", name):
                slots.add(int(match[1]))
    return sorted(slots)


def slim_row(raw):
    """Keep only the public fields that the analysis uses."""
    resource = json.loads(raw)
    data = resource["data"]
    attributes = data["attributes"]
    identifier = data["id"]
    if not isinstance(identifier, str) or not re.fullmatch(r"[A-Z0-9_-]+", identifier):
        raise ValueError("Unexpected comment ID")
    row = {"commentId": identifier}
    for name in (
        "comment",
        "postedDate",
        "receiveDate",
        "modifyDate",
        "docketId",
        "commentOnDocumentId",
        "commentOn",
    ):
        if isinstance(value := attributes.get(name), str):
            row[name] = value
    row["withdrawn"] = attributes.get("withdrawn")
    for name in ("postedDate", "receiveDate"):
        calendar_date(row.get(name) or None)
    files = resource.get("included")
    linked = (data.get("relationships") or {}).get("attachments", {}).get("data")
    if isinstance(files, list):
        row["attachmentCount"] = len(files)
        row["attachmentSlots"] = public_slots(files)
    elif isinstance(linked, list):
        row["attachmentCount"] = len(linked)
    return row


def withdrawn(row):
    return row.get("withdrawn") not in (None, False, 0, "false", "0")


def download_comments(
    mirror, keys, *, cache=None, threads=THREADS, seconds=DOWNLOAD_SECONDS, sleep=time.sleep
):
    """Fetch every listed file, returning the parsed rows and the number that failed."""
    deadline = time.monotonic() + seconds
    allowed = int(len(keys) * FAILURE_RATE)
    failed = []

    def fetch(item):
        key, _, etag, _ = item
        if len(failed) > allowed or time.monotonic() >= deadline:
            failed.append(key)
            return None
        cached = cache / hashlib.sha256(f"{key}\n{etag}".encode()).hexdigest() if cache else None
        try:
            if cached and cached.is_file():
                return slim_row(cached.read_bytes())
            url = f"{MIRROR}/{quote(key, safe='/')}"
            raw, row = with_retries(
                lambda: (body := mirror.get(url), slim_row(body)),
                sleep,
            )
        except UNREADABLE:
            failed.append(key)
            return None
        if cached:
            # An interrupted run must not leave a partial file behind.
            temporary = cached.with_suffix(".tmp")
            temporary.write_bytes(raw)
            temporary.replace(cached)
        return row

    if cache:
        cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=threads) as pool:
        rows = [row for row in pool.map(fetch, keys) if row is not None]
    if time.monotonic() >= deadline and failed:
        raise ValueError("Download time limit reached")
    if len(failed) > allowed:
        raise ValueError(f"Could not read {len(failed)} or more of {len(keys)} archive files")
    return rows, len(failed)


def document_comments(rows, document):
    """Deduplicate by comment ID and keep the comments on this document."""
    latest = {}
    for row in rows:
        # The archive repeats files. The newest revision wins, and a withdrawal wins a tie.
        rank = (row.get("modifyDate", ""), withdrawn(row), json.dumps(row, sort_keys=True))
        key = row["commentId"]
        if key not in latest or rank > latest[key][0]:
            latest[key] = rank, row
    unique = [row for _, row in latest.values()]
    # Where the parent ID is absent, accept the internal ID that the document's other
    # comments use.
    objects = {
        row["commentOn"]
        for row in unique
        if row.get("commentOnDocumentId") == document and "commentOn" in row
    }
    return sorted(
        (
            row
            for row in unique
            if row.get("commentOnDocumentId") == document
            or ("commentOnDocumentId" not in row and row.get("commentOn") in objects)
        ),
        key=lambda row: row["commentId"],
    )


def clip(text, limit):
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0].rstrip() + "…"


def shown_text(text, limit):
    """A quotation as the library shows it, without a signature and within the limit."""
    masked = hide_signature(text)
    if len(masked) > limit:
        masked = masked.removesuffix(SIGNATURE_MASK).rstrip()
    return clip(masked, limit)


@dataclass(frozen=True)
class Topic:
    id: str
    keywords: tuple[str, ...]
    # Distinct messages, nearest to the centre first.
    distinct_message_ids: tuple[str, ...]
    record_ids: tuple[str, ...]


def combine(rows, attachments):
    """Prepare the text of each comment for analysis, and its attachments for display.

    `attachments` maps comment IDs to the extracted text of each attachment. Returns the text
    to compare for each comment, the shorter text to embed where that differs, and the masked
    attachments of each comment that add to its submitted text.
    """
    texts, embedded, masked = {}, {}, {}
    for row in rows:
        key = row["commentId"]
        inline = row.get("comment") or ""
        text = analysis_text(inline)
        parts = []
        if extracted := attachments.get(key):
            shown = [mask_attachment(part) for part in without_repeats(inline, extracted)]
            found = [(part, words) for part in shown if (words := attachment_analysis_text(part))]
            if found:
                masked[key] = [part for part, _ in found]
                parts = [words for _, words in found]
        if parts:
            # "See attached" says nothing once the attachment has been read.
            own = "" if is_placeholder(text) else text
            joined = "\n".join(parts)
            text = "\n".join(filter(None, (own, joined)))
            if len(joined) > EMBEDDED_ATTACHMENT_CHARS:
                short = joined[:EMBEDDED_ATTACHMENT_CHARS].rsplit(" ", 1)[0]
                embedded[key] = "\n".join(filter(None, (own, short)))
        texts[key] = text
    return texts, embedded, masked


def analyze(rows, provider, *, cache=None, attachments=None):
    """Group all comments as cleaned text, then model topics on the distinct messages."""
    timings = {}
    started = time.monotonic()
    texts, embedded, masked = combine(rows, attachments or {})
    timings["masking"] = time.monotonic() - started
    comments = explorer_comments([{**row, "comment": texts[row["commentId"]]} for row in rows])
    # A comment that only points to a file has nothing to compare, group or model.
    attached = {row["commentId"] for row in rows if row.get("attachmentCount")}
    attachment_only = {
        comment.id
        for comment in comments
        if comment.id not in masked
        and (is_placeholder(comment.text) if has_text(comment) else comment.id in attached)
    }
    compared = tuple(comment for comment in comments if comment.id not in attachment_only)
    started = time.monotonic()
    duplicates = group_similar_comments(compared)
    timings["grouping"] = time.monotonic() - started
    representatives = {group.representative_id for group in duplicates.groups}
    distinct = tuple(
        comment
        for comment in compared
        if has_text(comment)
        and (duplicates.assignments[comment.id] is None or comment.id in representatives)
    )
    if not distinct:
        raise ValueError("No comment has usable text")
    started = time.monotonic()
    embeddings = embed_comments(
        tuple(replace(c, text=embedded[c.id]) if c.id in embedded else c for c in distinct),
        provider,
        cache=cache,
    )
    vectors = embeddings.vectors_by_record()
    timings["embedding"] = time.monotonic() - started
    started = time.monotonic()
    fitted = [c for c in distinct if c.id in vectors]
    min_cluster_size = max(MIN_CLUSTER_SIZE, round(len(distinct) / DISTINCT_PER_CLUSTER_STEP))
    clusters = cluster_messages(
        [vectors[comment.id] for comment in fitted],
        min_cluster_size=min_cluster_size,
        min_samples=MIN_SAMPLES,
    )
    labels = topic_keywords(
        [comment.text[:KEYWORD_CHARS] for comment in fitted], clusters, stop_words=STOP_WORDS
    )
    members = {group.representative_id: group.record_ids for group in duplicates.groups}
    topics = []
    for indices, keywords in zip(clusters, labels, strict=True):
        if not keywords:
            continue
        keys = tuple(fitted[index].id for index in indices)
        topics.append(
            Topic(
                "t-" + hashlib.sha256(encode(sorted(keys))).hexdigest(),
                tuple(keywords),
                keys,
                tuple(sorted(i for key in keys for i in members.get(key, (key,)))),
            )
        )
    topics.sort(key=lambda topic: (-len(topic.record_ids), topic.id))
    timings["topics"] = time.monotonic() - started
    return {
        "comments": comments,
        "duplicates": duplicates,
        "distinct": distinct,
        "embeddings": embeddings,
        "vectors": vectors,
        "topics": topics,
        "min_cluster_size": min_cluster_size,
        "attachment_only": attachment_only,
        "masked": masked,
    }, timings


def sample_order(comment_id):
    return hashlib.sha256(comment_id.encode()).digest()


def compose(inline, masked, limit, *, quoting=False):
    """The submitted text followed by the attachment text that may be shown.

    Returns None when no attachment text can be added. A quotation starts an attachment at the
    substance of its letter.
    """
    shown = [part for part in masked if not has_contact(part)]
    if quoting:
        shown = [body_start(part) for part in shown]
    if not shown:
        return None
    block = shown_attachments(shown, limit)
    # A last check of exactly what would be published.
    if has_contact(block):
        return None
    return "\n\n".join(filter(None, (hide_signature(inline) if inline.strip() else "", block)))


def build_snapshot(entry, rows, provider, *, failed=0, cache=None, attachments=None):
    """Analyze the deduplicated comments of one document and describe them in a snapshot."""
    document = entry["document"]
    docket = document.rsplit("-", 1)[0]
    today = datetime.now(UTC).date().isoformat()
    published = [row for row in rows if not withdrawn(row)]
    # Only these comments may be quoted, listed or linked.
    screened = [row for row in published if not has_contact(str(row.get("comment") or ""))]
    if not screened:
        raise ValueError("No publishable comments")
    analysis, timings = analyze(
        published, provider, cache=cache, attachments=attachments.texts if attachments else None
    )
    comments, duplicates = analysis["comments"], analysis["duplicates"]
    distinct, embeddings, vectors = (
        analysis["distinct"],
        analysis["embeddings"],
        analysis["vectors"],
    )
    by_id = {comment.id: comment for comment in comments}
    public = {comment.id: comment for comment in explorer_comments(screened)}
    # The attachments of comments that may be shown, each with its submitted text.
    masked = analysis["masked"]
    inline = {key: public[key].text or "" for key in public if key in masked}
    quotes = {}
    for key, text in inline.items():
        if (full := compose(text, masked[key], SHOWN_ATTACHMENT_CHARS[0])) is not None:
            quoting = compose(text, masked[key], SHOWN_ATTACHMENT_CHARS[0], quoting=True)
            quotes[key] = quoting or full
            public[key] = replace(public[key], text=full)
    attachment_only = analysis["attachment_only"]
    analyzed = sum(has_text(c) and c.id not in attachment_only for c in comments)

    kept = analysis["topics"][:MAX_TOPICS]
    kept_ids = {topic.id for topic in kept}
    topic_of = {key: topic.id for topic in analysis["topics"] for key in topic.record_ids}
    group_by_id = {group.id: group for group in duplicates.groups}

    def posted(comment_id):
        value = calendar_date(by_id[comment_id].posted_at)
        return value.isoformat() if value else None

    def quoted(comment_id, limit, **extra):
        text = quotes.get(comment_id, public[comment_id].text)
        return {"id": comment_id, "text": shown_text(text, limit), **extra}

    def quotable(comment_id):
        """The message itself or a member of its group that has no contact details."""
        """The message itself or a member of its group that has no contact details.

        A copy that does not end in a name or signature is preferred.
        """
        group_id = duplicates.assignments[comment_id]
        keys = (comment_id,)
        if group_id:
            keys += group_by_id[group_id].record_ids
        found = (key for key in keys if key in public and has_text(public[key]))
        candidates = list(islice(found, UNSIGNED_SEARCH))
        unsigned = (key for key in candidates if not has_signature(public[key].text))
        return next(unsigned, candidates[0] if candidates else None)

    def examples(topic):
        found = (key for message in topic.distinct_message_ids if (key := quotable(message)))
        return [quoted(key, 600) for key in islice(found, 3)]

    def representative(group):
        if key := quotable(group.representative_id):
            return quoted(key, 2000, **({"posted": posted(key)} if posted(key) else {}))
        if text := shared_wording([by_id[key].text for key in group.record_ids]):
            return {"sharedWording": True, "text": shown_text(text, 2000)}
        return None

    full_topics = [
        {
            "id": topic.id,
            "keywords": list(topic.keywords),
            "submissions": len(topic.record_ids),
            "messages": len(topic.distinct_message_ids),
            "examples": examples(topic),
        }
        for topic in kept
    ]
    largest_groups = [(group, representative(group)) for group in duplicates.groups[:MAX_GROUPS]]

    def build_records(limit, attachment_chars):
        sample = heapq.nsmallest(limit, public, key=sample_order)
        chosen = []
        for key in sorted(sample):
            comment = public[key]
            if key in quotes and attachment_chars != SHOWN_ATTACHMENT_CHARS[0]:
                comment = replace(comment, text=compose(inline[key], masked[key], attachment_chars))
            chosen.append(comment)
        records = [
            explorer_record(comment, docket, document, frozenset(quotes)) for comment in chosen
        ]
        for record in records:
            if "text" in record and record["id"] not in quotes:
                record["text"] = hide_signature(record["text"])
        return records

    shown_chars = SHOWN_ATTACHMENT_CHARS[0]
    records = build_records(CURATED_SAMPLE, shown_chars)

    def vector_of(comment_id):
        group_id = duplicates.assignments.get(comment_id)
        if group_id is None:
            return vectors.get(comment_id)
        return vectors.get(group_by_id[group_id].representative_id)

    def describe(records):
        shown = [record["id"] for record in records if "text" in record]
        members = {}
        for key in shown:
            members.setdefault(duplicates.assignments.get(key) or key, []).append(key)
        messages, message_vectors = [], {}
        for key, ids in members.items():
            group = group_by_id.get(key)
            chosen = group.representative_id if group else key
            if chosen not in ids:
                chosen = ids[0]
            # A lone member of a larger group cannot carry a group ID in schema 1.
            message = {
                "representative": chosen,
                **({"groupId": key} if len(ids) > 1 else {}),
                "members": ids,
            }
            if (topic := topic_of.get(chosen)) in kept_ids:
                message["topic"] = topic
            if (vector := vector_of(chosen)) is not None:
                message_vectors[chosen] = vector
            messages.append(message)
        if not message_vectors:
            raise ValueError("This collection did not yield a map")
        projection = project_embeddings(message_vectors, settings=ProjectionSettings(method="pca"))
        positions = unit_positions(projection.points)
        for message in messages:
            if point := positions.get(message["representative"]):
                message["point"] = point
        entries = []
        for index, topic in enumerate(kept):
            assigned = {m["representative"] for m in messages if m.get("topic") == topic.id}
            if not assigned:
                continue
            item = {
                "id": topic.id,
                "keywords": list(topic.keywords),
                "color": TOPIC_COLORS[index % len(TOPIC_COLORS)],
            }
            nearest = [key for key in topic.distinct_message_ids if key in assigned]
            item["examples"] = (nearest + sorted(assigned - set(nearest)))[:3]
            entries.append(item)
        return messages, entries, projection

    total = len(published)
    excluded = len(published) - len(screened)
    fingerprint = hashlib.sha256(
        encode(
            [
                DUPLICATE_VERSION,
                LIBRARY_TOPIC_VERSION,
                embeddings.model.revision,
                analysis["min_cluster_size"],
                [[c.id, c.text, c.posted_at] for c in comments],
                [topic_of.get(c.id) for c in comments],
            ]
        )
    ).hexdigest()
    submissions = sum(len(topic.record_ids) for topic in kept)
    messages_in_topics = sum(len(topic.distinct_message_ids) for topic in kept)

    attachment_text = None
    if attachments and attachments.found:
        attachment_text = {
            "submissions": len(masked),
            "files": sum(map(len, masked.values())),
            "unreadable": sum(attachments.unreadable.values()),
        }

    words = [
        asdict(word)
        for word in standout_words(
            [comment.text for comment in distinct],
            (
                comment.text
                for comment in comments
                if has_text(comment) and comment.id not in analysis["attachment_only"]
            ),
            context=entry["title"],
        )
    ]

    def snapshot(records):
        messages, topic_entries, projection = describe(records)
        shown_ids = {record["id"] for record in records}
        groups = []
        for group, example in largest_groups:
            dates = sorted(date for key in group.record_ids if (date := posted(key)))
            item = {"id": group.id, "count": group.size, "share": round(group.size / analyzed, 4)}
            if dates:
                item |= {"firstPosted": dates[0], "lastPosted": dates[-1]}
            if example:
                item["representative"] = example
            item["shown"] = [key for key in group.record_ids if key in shown_ids]
            groups.append(item)
        limit = len(records) if len(public) > len(records) else min(CURATED_SAMPLE, total)
        counts = posted_counts([{"attributes": row} for row in published])
        included = sum(bool(record.get("attachmentTextIncluded")) for record in records)
        if attachments and attachments.found:
            compared_text = (
                f"{analyzed:,} comments, using their submitted text and the text of their "
                f"attachments. Includes text from {attachment_text['files']:,} attachments; "
                f"{attachment_text['unreadable']:,} could not be read, such as scanned images. "
                "Comments that are only an attachment that could not be read "
                f"({len(attachment_only):,}) are not compared. "
            )
            notes = (
                "Contact details and addresses in attachment text are masked, and signatures are "
                "removed where the code recognized them. The official record linked from each "
                "comment has the full text and files."
            )
        else:
            compared_text = (
                f"{analyzed:,} comments with inline text. Comments that are only an attachment "
                f"({len(attachment_only):,}) are not compared. "
            )
            notes = f"{ATTACHMENT_NOTE} {SIGNATURE_NOTE}"
        dataset = {
            "origin": "snapshot",
            "title": entry["title"],
            "description": (
                f"{total:,} published comments on {document}, collected from the Mirrulations "
                f"archive on {today}. Repeated wording and topics were computed over "
                + compared_text
                + (
                    f"The records shown here are {len(records):,} comments chosen at random. "
                    if len(records) < len(public)
                    else "The records shown here are every comment that passed screening. "
                )
                + f"{excluded:,} comments with apparent contact details or postal addresses are "
                "counted but not shown. They were compared with those details and signatures "
                "removed. Withdrawn comments are not counted. " + notes
            ),
            "snapshot": today,
            "source": f"https://www.regulations.gov/document/{document}",
            "partial": True,
            "projection": projection.method.upper(),
            **({"postedCounts": counts} if counts else {}),
            "records": records,
            "messages": messages,
            "topics": topic_entries,
            "smartQueries": {},
            "provenance": {
                "scope": "document",
                "recordLimit": limit,
                "sourceTotal": total,
                "sampling": "random",
                "truncated": total > limit,
                "excludedWithdrawalStatus": 0,
                "excludedContactPatterns": min(excluded, limit - len(records)),
                "analysisFingerprint": f"analysis-1:{fingerprint}",
                "embeddingRevision": embeddings.model.revision,
                "passageCount": len(embeddings.passages),
                "projectionSeed": projection.settings.seed,
                "topicSeed": SEED,
                **({"attachmentTextRecords": included} if included else {}),
            },
            "fullAnalysis": {
                "comments": total,
                "analyzed": analyzed,
                "distinct": len(distinct),
                "repeated": sum(group.size for group in duplicates.groups),
                "groupCount": len(duplicates.groups),
                "countedOnly": excluded,
                "attachmentOnly": {"submissions": len(attachment_only)},
                **({"attachmentText": attachment_text} if attachment_text else {}),
                "groups": groups,
                **({"words": words} if words else {}),
                "topics": full_topics,
                "unassigned": {
                    "submissions": analyzed - submissions,
                    "messages": len(distinct) - messages_in_topics,
                },
                "source": "Mirrulations",
                "collected": today,
                "failed": failed,
                "analysisSettings": {
                    "duplicateThreshold": duplicates.settings.threshold,
                    "duplicateMinWords": duplicates.settings.min_words,
                    "minClusterSize": analysis["min_cluster_size"],
                    "minSamples": MIN_SAMPLES,
                    "topicLimit": MAX_TOPICS,
                    "topicsFound": len(analysis["topics"]),
                },
            },
        }
        return {"schemaVersion": 1, "dataset": dataset}

    started = time.monotonic()
    result = snapshot(records)
    # Very long comments can exceed the size limit. Less attachment text is shown first, and
    # then a smaller sample, which is still uniform.
    for shown_chars in SHOWN_ATTACHMENT_CHARS[1:] if quotes else ():
        if len(encode(result)) <= MAX_SNAPSHOT:
            break
        records = build_records(len(records), shown_chars)
        result = snapshot(records)
    while len(encode(result)) > MAX_SNAPSHOT and len(records) > 1:
        records = build_records(len(records) * 4 // 5 or 1, shown_chars)
        result = snapshot(records)
    if len(encode(result)) > MAX_SNAPSHOT:
        raise ValueError("Snapshot exceeds the size limit")
    timings["snapshot"] = time.monotonic() - started
    return result, timings


def percent(count, total):
    """Round a share as the site does, without calling nearly all of them 100%."""
    rounded = int(100 * count / total + 0.5)
    return 99 if rounded == 100 and count < total else rounded


def insight_for(dataset):
    """Lead with a few dominant texts, or else with the words that stand out.

    `wording` in web/src/full.ts applies the same rule. Similar wording alone does not show
    coordination.
    """
    full = dataset["fullAnalysis"]
    analyzed = full["analyzed"]
    largest = [group["count"] for group in full["groups"][:3] if group["count"] >= 0.05 * analyzed]
    if analyzed >= 20 and sum(largest) >= 0.25 * analyzed:
        texts = ("a single text", "one of two texts", "one of three texts")[len(largest) - 1]
        return f"{percent(sum(largest), analyzed)}% of comments closely match {texts}."
    if words := full.get("words"):
        listed = ", ".join(
            f"{word['term']} ({percent(word['count'], analyzed)}%)" for word in words
        )
        return f"Words that stand out: {listed}."
    return f"{analyzed:,} comments analyzed."


def input_fingerprint(entry, listing):
    """Identify what a stored analysis was built from."""
    versions = [
        LIBRARY_ANALYSIS_VERSION,
        LIBRARY_TOPIC_VERSION,
        DUPLICATE_VERSION,
        MINILM_REVISION,
        WORDS_VERSION,
        library_attachments.EXTRACTION_VERSION,
    ]
    return hashlib.sha256(encode([versions, entry, listing])).hexdigest()


def reused(previous):
    """Keep an unchanged analysis, renewing the date it was last confirmed."""
    entry, raw = previous
    return {**entry, "verifiedAt": datetime.now(UTC).isoformat()}, raw


def build_entry(
    entry,
    previous,
    *,
    mirror,
    provider,
    listing=None,
    cache=None,
    threads=THREADS,
    sleep=time.sleep,
):
    """Produce the package asset for one docket, reusing the previous one when unchanged."""
    document = entry["document"]
    timings = {}
    started = time.monotonic()
    if listing is None:
        listing = list_inputs(mirror, entry, sleep=sleep)
    prefix = comment_prefix(entry)
    comment_files = [item for item in listing if item[0].startswith(prefix)]
    if not comment_files:
        raise ValueError("The archive lists no comments")
    timings["listing"] = time.monotonic() - started
    fingerprint = input_fingerprint(entry, listing)
    if previous and previous[0].get("inputFingerprint") == fingerprint:
        return reused(previous), {**timings, "reused": True}
    started = time.monotonic()
    rows, failed = download_comments(
        mirror, comment_files, cache=cache, threads=threads, sleep=sleep
    )
    timings["download"] = time.monotonic() - started
    rows = document_comments(rows, document)
    started = time.monotonic()
    attachments = library_attachments.collect(
        mirror,
        prefix,
        listing,
        {row["commentId"]: row.get("attachmentSlots") for row in rows if not withdrawn(row)},
        cache=cache,
        sleep=sleep,
    )
    timings["attachments"] = time.monotonic() - started
    if attachments.found:
        print(
            f"{document}: {attachments.found:,} attachments, {attachments.derived:,} read from "
            f"the archive's text, {attachments.extracted:,} extracted here, unreadable "
            f"{dict(sorted(attachments.unreadable.items()))}"
        )
    snapshot, analysis = build_snapshot(
        entry, rows, provider(), failed=failed, attachments=attachments
    )
    dataset = snapshot["dataset"]
    raw = encode(snapshot)
    asset = (
        package_entry(document, entry["agency"], snapshot, raw, fingerprint, insight_for(dataset)),
        raw,
    )
    full = dataset["fullAnalysis"]
    print(
        f"{document}: {len(comment_files):,} files, {full['comments']:,} published, "
        f"{full['analyzed']:,} analyzed, {full['distinct']:,} distinct, "
        f"{full['groupCount']:,} groups, {full['analysisSettings']['topicsFound']} topics found, "
        f"{failed} failed, {len(raw):,} bytes. {asset[0]['insight']}"
    )
    return asset, {**timings, **analysis}


def save_package(destination, assets):
    """Write the assets within the site and package limits, returning those kept."""
    assets = agency_first(
        assets,
        published_total,
        lambda asset: asset[0]["document"],
        lambda asset: asset[0]["agency"],
    )
    while sum(len(raw) for _, raw in assets) > MAX_LIBRARY_SITE:
        print(f"Left out {assets.pop()[0]['document']} to stay within the site size limit.")
    if assets:
        write_package(destination, assets)
        if destination.stat().st_size > MAX_LIBRARY_PACKAGE:
            destination.unlink()
            raise ValueError("Library package exceeds the size limit")
    return assets


def build_library(dockets, prior, destination, *, only=(), **options):
    """Write a package covering the listed dockets. A failed docket keeps its earlier entry."""
    unknown = set(only) - {entry["document"] for entry in dockets}
    if unknown:
        raise ValueError(f"Not in the dockets file: {', '.join(sorted(unknown))}")
    try:
        cached = {
            entry["document"]: (entry, raw) for entry, raw in load_package(prior, **LIBRARY_LIMITS)
        }
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as error:
        print(f"Ignoring the previous package ({type(error).__name__}).")
        cached = {}
    assets, failures, summary = [], [], []
    for entry in dockets:
        document = entry["document"]
        previous = cached.get(document)
        if only and document not in only:
            if previous:
                assets.append(previous)
            continue
        started = time.monotonic()
        try:
            asset, timings = build_entry(entry, previous, **options)
        except Exception as error:
            print(f"Failed {document}: {type(error).__name__}: {error}")
            failures.append(document)
            if previous:
                assets.append(previous)
            continue
        assets.append(asset)
        seconds = ", ".join(
            f"{name} {value:.1f} s" for name, value in timings.items() if name != "reused"
        )
        state = "reused" if timings.get("reused") else "built"
        summary.append(f"{document}: {state} in {time.monotonic() - started:.1f} s ({seconds})")
    assets = save_package(destination, assets)
    for line in summary:
        print(line)
    print(
        f"Packaged {len(assets)} analyses, {sum(len(raw) for _, raw in assets):,} bytes of "
        f"snapshots, {len(failures)} failed."
    )
    return assets, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Package to write, usually featured.zip")
    parser.add_argument("--prior", type=Path, help="Earlier package to reuse")
    parser.add_argument("--dockets", type=Path, default=DOCKETS)
    parser.add_argument("--only", action="append", default=[], help="Build this document only")
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument(
        "--cache", type=Path, help="Directory for raw comment files and extracted text"
    )
    parser.add_argument("--threads", type=int, default=os.cpu_count() or 1)
    args = parser.parse_args()
    for path in (args.output, args.cache):
        if path and path.resolve().is_relative_to(ROOT):
            if not path.resolve().is_relative_to(ROOT / "build"):
                parser.error("Write outside the checkout or under its ignored build directory")
    if tools := library_attachments.missing_tools():
        parser.error(f"Install the tools that read attachments: {', '.join(tools)}")
    providers = []

    def provider():
        if not providers:
            providers.append(MiniLMProvider(args.model_dir, threads=args.threads))
        return providers[0]

    options = {"mirror": Mirror(), "provider": provider, "cache": args.cache}
    try:
        dockets = load_dockets(args.dockets)
        _, failures = build_library(
            dockets, args.prior or args.output, args.output, only=args.only, **options
        )
    except ValueError as error:
        parser.error(str(error))
    attempted = len(args.only or dockets)
    if failures and len(failures) == attempted:
        sys.exit(1)


if __name__ == "__main__":
    main()

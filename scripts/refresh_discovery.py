"""Refresh the Explorer's aggregate feed and its private-to-the-build checkpoint."""

import argparse
import hashlib
import heapq
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict, deque
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from explorer_attachments import (
    refresh_attachment_text,
    rows_with_attachment_text,
    setup_attachment_cache,
)

from regulations_public_comments import CommentsDownloader
from regulations_public_comments._config import API_BASE, FILTER_TIME_ZONE
from regulations_public_comments._errors import InvalidResponseError, PaginationError
from regulations_public_comments._official_summary import official_summary
from regulations_public_comments._pagination import iter_header_pages
from regulations_public_comments._validation import detail_resource, search_page
from regulations_public_comments.analytics import comments_from_rows, group_similar_comments
from regulations_public_comments.analytics.embeddings import (
    AnalysisCancelled,
    MiniLMProvider,
    embed_comments,
)
from regulations_public_comments.analytics.schema import calendar_date, has_text
from regulations_public_comments.analytics.topics import cluster_topics

CATEGORIES = ("active", "emerging", "repeated", "diverse")
PUBLIC_ID = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)+")
DOCUMENT_ID = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{4}(?:-[A-Z]+)?-\d{4,}-\d{4,}")
MAX_SCOPE = 3000
CURATED_SAMPLE = 500
# Completed discovery corpora with at least this many comments also get a published analysis.
FEATURED_MINIMUM = 50
# Proposed rules with a deadline this close are counted to find documents worth analysing. Counts are
# spread over several runs and reused, and the most commented documents join the candidates.
DEADLINE_WINDOW = timedelta(days=21)
COUNTS_PER_RUN = 60
COUNT_REUSE = timedelta(days=5)
POPULAR_LIMIT = 15
# Requests held back so that those documents can get their agency summary and status.
OFFICIAL_RESERVE = 40
# Newly unavailable details that one run may replace, and how long before asking for one again.
SUBSTITUTION_CAP = 10
UNAVAILABLE_RETRY = timedelta(days=7)
MAX_RULE_TITLE = 500
CURATED_DOCUMENTS = (
    ("APHIS-2026-1387-0001", "APHIS", "Herbicide-resistant MON 96012 cotton", "09000064b959dc0b"),
    ("BLM-2026-0001-0001", "BLM", "Grazing administration regulations", "09000064b92d0aa0"),
    ("ICEB-2026-0100-0001", "ICEB", "Optional Practical Training fees", "09000064b9651f17"),
    (
        "NOAA-NMFS-2026-0496-0005",
        "NOAA",
        "South Atlantic exempted fishing permits",
        "09000064b91abd56",
    ),
)
CURATED_IDS = frozenset(document for document, *_ in CURATED_DOCUMENTS)
CURATED_PLACEHOLDERS = ", ".join("?" for _ in CURATED_IDS)
MAX_CHECKPOINT = 300_000_000
# Reserve space under the artifact limit for the featured package, feed and ZIP overhead.
MAX_CHECKPOINT_DB = 270_000_000


class BudgetExceeded(Exception):
    """The run needs to save its progress."""


class BudgetSession(requests.Session):
    def __init__(self, limit, seconds):
        super().__init__()
        self.limit = limit
        self.deadline = time.monotonic() + seconds
        self.collection_deadline = self.deadline - min(150, seconds / 4)
        self.used = 0
        self.rate_limited = False

    def get(self, url, **kwargs):
        remaining = self.collection_deadline - time.monotonic()
        if self.rate_limited or self.used >= self.limit or remaining < 2:
            raise BudgetExceeded
        self.used += 1
        timeout = min(8, remaining / 2)
        response = super().get(url, **{**kwargs, "timeout": (timeout, timeout)})
        self.rate_limited = response.status_code == 429
        return response


class DiscoveryClient(CommentsDownloader):
    def __init__(self, key, limit, seconds):
        super().__init__(key, rate_limit_wait_seconds=0)
        self._session.close()
        self.budget = BudgetSession(limit, seconds)
        self._session = self.budget


def window_params(start, end):
    # API timestamps use a local calendar filter. UTC midnight falls on the
    # preceding Eastern date, so overfetch that date and check UTC locally.
    return {
        "filter[postedDate][ge]": (start - timedelta(days=1)).isoformat(),
        "filter[postedDate][le]": end.isoformat(),
    }


def posting_date(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC).date() if stamp.tzinfo else None
    except ValueError:
        return None


def public_candidate(row):
    attrs = row["attributes"]
    key = row["id"]
    if not DOCUMENT_ID.fullmatch(key) or not attrs.get("objectId") or not attrs.get("title"):
        return None
    return {
        "id": key,
        "title": attrs["title"],
        "agency": attrs.get("agencyId") or key.split("-")[0],
        "objectId": attrs["objectId"],
        "scope": "document",
        "url": f"https://www.regulations.gov/document/{key}",
    }


def initial_candidates(api, today):
    documents = f"{API_BASE}/documents"
    comments = f"{API_BASE}/comments"
    result = []
    docket_documents = {}
    for collection, endpoint, params in (
        ("proposed rule", documents, {"filter[documentType]": "Proposed Rule", "page[size]": 60}),
        (
            "recent comment",
            comments,
            {**window_params(today - timedelta(days=7), today), "page[size]": 15},
        ),
    ):
        page = search_page(
            api.get_request_json(endpoint, {**params, "sort": "-postedDate"}), endpoint, 1
        )
        for row in page["data"]:
            if endpoint == comments:
                if not PUBLIC_ID.fullmatch(row["id"]):
                    continue
                detail = api._fetch_detail("comments", row["id"], False, None, skip_missing=True)
                if not isinstance(detail, dict) or not detail.get("commentOn"):
                    continue
                docket = detail.get("docketId")
                if not isinstance(docket, str) or not PUBLIC_ID.fullmatch(docket):
                    continue
                if docket not in docket_documents:
                    docket_documents[docket] = search_page(
                        api.get_request_json(documents, {"filter[docketId]": docket}),
                        documents,
                        1,
                    )["data"]
                row = next(
                    (
                        parent
                        for parent in docket_documents[docket]
                        if parent["attributes"].get("objectId") == detail["commentOn"]
                    ),
                    None,
                )
                if row is None:
                    continue
            candidate = public_candidate(row)
            if candidate:
                candidate["foundBy"] = collection
                result.append(candidate)
    by_agency = defaultdict(deque)
    # Activity can surface old documents that do not appear in the proposed-rule list.
    for candidate in sorted(result, key=lambda item: item["foundBy"] != "recent comment"):
        by_agency[candidate["agency"]].append(candidate)
    balanced = []
    while by_agency:
        for agency in list(by_agency):
            balanced.append(by_agency[agency].popleft())
            if not by_agency[agency]:
                del by_agency[agency]
    return list({item["id"]: item for item in balanced}.values())[:40]


def popular_candidates(api, db, today):
    """Return the most commented proposed rules whose comment period is closing or just closed.

    The newest proposed rules rarely have comments yet. This costs one listing request and one
    count request for each document not counted recently, nearest deadline first.
    """
    documents = f"{API_BASE}/documents"
    comments = f"{API_BASE}/comments"
    params = {
        "filter[documentType]": "Proposed Rule",
        "filter[commentEndDate][ge]": (today - DEADLINE_WINDOW).isoformat(),
        "filter[commentEndDate][le]": (today + DEADLINE_WINDOW).isoformat(),
        "sort": "commentEndDate",
        "page[size]": 250,
    }
    rows = search_page(api.get_request_json(documents, params), documents, 1)["data"]
    found = {}
    for row in rows:
        deadline = eastern_date(row["attributes"].get("commentEndDate"))
        candidate = public_candidate(row)
        if candidate and deadline and candidate["id"] not in CURATED_IDS:
            found[candidate["id"]] = (
                abs((deadline - today).days),
                {**candidate, "foundBy": "comment deadline"},
            )
    now = datetime.now(UTC)
    with db:
        db.execute(
            "DELETE FROM comment_totals WHERE checked < ?", ((now - COUNT_REUSE).isoformat(),)
        )
    totals = dict(db.execute("SELECT scope, total FROM comment_totals"))
    uncounted = sorted(found.keys() - totals.keys(), key=lambda key: (found[key][0], key))
    for key in uncounted[:COUNTS_PER_RUN]:
        params = {"filter[commentOnId]": found[key][1]["objectId"], "page[size]": 5}
        try:
            totals[key] = search_page(api.get_request_json(comments, params), comments, 1)["total"]
        except BudgetExceeded:
            break
        except requests.RequestException as error:
            if is_rate_limit(error):
                raise
            continue
        with db:
            db.execute(
                "INSERT OR REPLACE INTO comment_totals VALUES (?, ?, ?)",
                (key, totals[key], now.isoformat()),
            )
    eligible = [
        key for key in found if key in totals and FEATURED_MINIMUM <= totals[key] <= MAX_SCOPE
    ]
    eligible.sort(key=lambda key: (-totals[key], key))
    return [found[key][1] for key in eligible[:POPULAR_LIMIT]]


def comment_headers(api, params, limit=None):
    return [
        row
        for page in iter_header_pages(api.get_request_json, "comments", params, max_items=limit)
        for row in page
    ]


def posted_counts(headers):
    """Count comments by posted date, or return None when any date is unavailable."""
    days = Counter()
    for row in headers:
        value = row["attributes"].get("postedDate")
        if not isinstance(value, str):
            return None
        try:
            # Match the calendar date that snapshot records report as "posted".
            days[calendar_date(value).isoformat()] += 1
        except ValueError:
            return None
    return [[day, count] for day, count in sorted(days.items())]


def sample_headers(api, object_id, limit, listed=None):
    """Draw a reproducible random sample from every comment header on a large document.

    Returns the published total, the sampled headers and the exact daily posted counts.
    Documents under 5,000 comments return no sample. The sample is the headers whose
    comment IDs have the smallest SHA-256 digests, so it is stable as comments arrive.
    Every listed comment ID is added to `listed` when it is given.
    """
    endpoint = f"{API_BASE}/comments"
    parent = {"filter[commentOnId]": object_id}
    total = search_page(api.get_request_json(endpoint, {**parent, "page[size]": 5}), endpoint, 1)[
        "total"
    ]
    if total < 5000:
        return total, [], None
    headers = comment_headers(api, parent)
    if len(headers) != total:
        raise PaginationError("Curated inventory does not match the published comment total")
    if listed is not None:
        listed.update(row["id"] for row in headers)
    sample = heapq.nsmallest(
        limit, headers, key=lambda row: hashlib.sha256(row["id"].encode()).digest()
    )
    return total, sample, posted_counts(headers)


def eastern_date(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp.astimezone(ZoneInfo(FILTER_TIME_ZONE)).date() if stamp.tzinfo else None


def later_rule(rows, docket, source_posted):
    """Choose the newest document of type "Rule" posted in the docket after the source."""
    newest = None
    for row in rows:
        attributes = row["attributes"]
        title = attributes.get("title")
        value = attributes.get("postedDate")
        if (
            attributes.get("documentType") != "Rule"
            or not DOCUMENT_ID.fullmatch(row["id"])
            or not row["id"].startswith(f"{docket}-")
            or not isinstance(title, str)
            or not title.strip()
            or not isinstance(value, str)
        ):
            continue
        try:
            posted = datetime.fromisoformat(value)
            if posted <= source_posted or (newest and posted <= newest[0]):
                continue
        except (TypeError, ValueError):
            continue
        newest = posted, row["id"], title.strip()[:MAX_RULE_TITLE], calendar_date(value)
    if newest is None:
        return None
    return {"id": newest[1], "title": newest[2], "posted": newest[3].isoformat()}


def official_status(request, docket, document):
    """Read the document type, comment deadline and any later rule in at most two requests.

    Any failure returns None so that the status never affects whether a snapshot is published.
    """
    try:
        url = f"{API_BASE}/documents/{document}"
        attributes = detail_resource(request(url), url, document)["attributes"]
        kind = attributes.get("documentType")
        if not isinstance(kind, str) or not kind.strip():
            return None
        status = {"documentType": kind.strip()[:100]}
        if end := eastern_date(attributes.get("commentEndDate")):
            status["commentEnd"] = end.isoformat()
        source_posted = datetime.fromisoformat(attributes["postedDate"])
        documents = f"{API_BASE}/documents"
        rows = search_page(
            request(
                documents,
                {
                    "filter[docketId]": docket,
                    "filter[documentType]": "Rule",
                    "sort": "-postedDate",
                    "page[size]": 25,
                },
            ),
            documents,
            1,
        )["data"]
        if rule := later_rule(rows, docket, source_posted):
            status["laterRule"] = rule
        return status
    except (requests.RequestException, InvalidResponseError, KeyError, TypeError, ValueError):
        return None


def activity_inventory(api, candidate, today):
    parent = {"filter[commentOnId]": candidate["objectId"]}
    total = api.get_items_count("comments", {**parent, "page[size]": 5})
    if not total:
        return total, []
    # Large windows can consume the entire discovery budget. Use a capped
    # inventory and withhold counts when the full window was not enumerated.
    rows = comment_headers(api, {**parent, **window_params(today - timedelta(days=30), today)}, 501)
    return total, rows if len(rows) <= 500 else None


def write_json(path, obj):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def schema(db):
    setup_attachment_cache(db)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS scopes (
            id TEXT PRIMARY KEY, candidate TEXT NOT NULL, observed TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS records (
            scope TEXT NOT NULL, id TEXT NOT NULL, revision TEXT NOT NULL, row TEXT NOT NULL,
            PRIMARY KEY (scope, id)
        );
        CREATE TABLE IF NOT EXISTS analyses (
            scope TEXT PRIMARY KEY, revision TEXT NOT NULL, metrics TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS topic_runs (
            scope TEXT PRIMARY KEY, fit TEXT NOT NULL, inputs TEXT NOT NULL, metrics TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS scope_progress (
            scope TEXT PRIMARY KEY, complete INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS comment_totals (
            scope TEXT PRIMARY KEY, total INTEGER NOT NULL, checked TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS unavailable (
            scope TEXT NOT NULL, id TEXT NOT NULL, revision TEXT NOT NULL, checked TEXT NOT NULL,
            PRIMARY KEY (scope, id)
        );
        CREATE TABLE IF NOT EXISTS attempts (
            scope TEXT PRIMARY KEY, attempted TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS embeddings (
            scope TEXT NOT NULL, key TEXT NOT NULL, vector BLOB NOT NULL,
            PRIMARY KEY (scope, key)
        );
    """)


def collect_one(api, db, scope, header):
    row = api._fetch_detail("comments", header["id"], False, None, skip_missing=True)
    if not isinstance(row, dict):
        return False
    with db:
        db.execute(
            "INSERT OR REPLACE INTO records VALUES (?, ?, ?, ?)",
            (scope, header["id"], revision(header), json.dumps(row, ensure_ascii=False)),
        )
    return True


def revision(header):
    return str(header["attributes"].get("lastModifiedDate") or "")


def activity_counts(rows, today):
    days = Counter(posting_date(row["attributes"].get("postedDate")) for row in rows)
    if None in days:
        return None, None, None
    history = [days[today - timedelta(days=offset)] for offset in range(30, 0, -1)]
    return history, sum(history[-7:]), sum(history[-14:-7])


def analyze(db, scope, provider, deadline, *, topic_days=7, topic_change=0.10):
    rows = list(rows_with_attachment_text(db, scope))
    fingerprint = hashlib.sha256(
        json.dumps(["discovery-4", bool(provider), rows]).encode()
    ).hexdigest()
    saved = db.execute(
        "SELECT metrics FROM analyses WHERE scope = ? AND revision = ?", (scope, fingerprint)
    ).fetchone()
    if saved:
        metrics = json.loads(saved[0])
        if not metrics.get("topicDeferred"):
            return metrics
    if time.monotonic() >= deadline:
        raise AnalysisCancelled("Out of time for text analysis")
    public = [row for _, _, row in rows if row.get("withdrawn") in (None, False, 0, "false", "0")]
    comments = comments_from_rows(public)
    analyzable_comments = tuple(comment for comment in comments if has_text(comment))
    groups = group_similar_comments(analyzable_comments)
    repeated = sum(len(group.record_ids) for group in groups.groups)
    distinct = len(groups.groups) + len(groups.ungrouped_ids)
    analyzable = len(analyzable_comments)
    metrics = {
        "analyzable": analyzable,
        "repeated": repeated,
        "distinct": distinct,
        "missingText": len(comments) - analyzable,
        "missingInlineText": sum(not row.get("hasInlineText") for row in public),
        "withAttachmentText": sum(bool(row.get("attachmentTextsIncluded")) for row in public),
        "withdrawn": len(rows) - len(comments),
        "withAttachments": sum(bool(comment.attachment_count) for comment in comments),
        "groupCount": len(groups.groups),
        "largestGroup": max((len(group.record_ids) for group in groups.groups), default=0),
        "topicCount": None,
        "assigned": None,
        "effectiveTopics": None,
        "analysisVersion": "discovery-4",
        "analyzedAt": datetime.now(UTC).isoformat(),
    }
    topic_inputs = {}
    if provider and distinct >= 50:
        topic_inputs = {
            comment.id: hashlib.sha256(comment.text.encode()).hexdigest()
            for comment in analyzable_comments
        }
    now = datetime.now(UTC)
    last_fit = db.execute(
        "SELECT fit, inputs, metrics FROM topic_runs WHERE scope = ?", (scope,)
    ).fetchone()
    reuse_topics = False
    if topic_inputs and last_fit:
        previous = json.loads(last_fit[1])
        changed = sum(
            previous.get(key) != topic_inputs.get(key)
            for key in previous.keys() | topic_inputs.keys()
        )
        reuse_topics = changed == 0
        if reuse_topics:
            cached_topics = json.loads(last_fit[2])
            metrics.update(
                {key: cached_topics[key] for key in ("topicCount", "assigned", "effectiveTopics")}
            )
            metrics["topicAnalyzedAt"] = last_fit[0]
        else:
            metrics["topicDeferred"] = now - datetime.fromisoformat(last_fit[0]) < timedelta(
                days=topic_days
            ) and changed < max(10, math.ceil(len(previous) * topic_change))

    if topic_inputs and not reuse_topics and not metrics.get("topicDeferred"):
        import numpy as np

        class UsedVectors(dict):
            def __init__(self, pairs):
                super().__init__(pairs)
                self.used = set()
                self.new = set()

            def __getitem__(self, key):
                self.used.add(key)
                return super().__getitem__(key)

            def __setitem__(self, key, vector):
                self.new.add(key)
                self.used.add(key)
                super().__setitem__(key, vector)

        vectors = UsedVectors(
            (key, np.frombuffer(vector, dtype="<f4"))
            for key, vector in db.execute(
                "SELECT key, vector FROM embeddings WHERE scope = ?", (scope,)
            )
        )
        try:
            embeddings = embed_comments(
                analyzable_comments,
                provider,
                cache=vectors,
                cancelled=lambda: time.monotonic() >= deadline,
            )
        finally:
            with db:
                db.executemany(
                    "INSERT OR REPLACE INTO embeddings VALUES (?, ?, ?)",
                    (
                        (scope, key, vectors[key].astype("<f4", copy=False).tobytes())
                        for key in sorted(vectors.new)
                    ),
                )
        if time.monotonic() >= deadline:
            raise AnalysisCancelled("Out of time for topic fitting")
        with db:
            db.executemany(
                "DELETE FROM embeddings WHERE scope = ? AND key = ?",
                ((scope, key) for key in vectors.keys() - vectors.used),
            )
        result = cluster_topics(
            analyzable_comments, embeddings.vectors_by_record(), duplicates=groups
        )
        sizes = [len(topic.distinct_message_ids) for topic in result.topics]
        assigned = sum(sizes)
        metrics.update(topicCount=len(sizes), assigned=assigned, topicAnalyzedAt=now.isoformat())
        if len(sizes) >= 2 and assigned >= distinct / 2:
            metrics["effectiveTopics"] = math.exp(
                -sum((n / assigned) * math.log(n / assigned) for n in sizes)
            )
        with db:
            db.execute(
                "INSERT OR REPLACE INTO topic_runs VALUES (?, ?, ?, ?)",
                (scope, now.isoformat(), json.dumps(topic_inputs), json.dumps(metrics)),
            )
    with db:
        db.execute(
            "INSERT OR REPLACE INTO analyses VALUES (?, ?, ?)",
            (scope, fingerprint, json.dumps(metrics)),
        )
    return metrics


def rankings(entries):
    for entry in entries:
        recent, prior = entry["recent"], entry["prior"]
        entry["increase"] = recent - prior if recent is not None and prior is not None else None
        entry["growth"] = (
            entry["increase"] / prior if prior and entry["increase"] is not None else None
        )
        complete = entry.get("coverage") == "complete"
        entry["repeatShare"] = (
            entry["repeated"] / entry["analyzable"]
            if complete and entry.get("analyzable", 0) >= 100
            else None
        )
        entry["eligibility"] = {
            "active": (recent or 0) > 0,
            "emerging": (recent or 0) >= 25 and (entry["increase"] or 0) >= 15,
            "repeated": (entry["repeatShare"] or 0) > 0,
            "diverse": complete and entry.get("effectiveTopics") is not None,
        }

    fields = {
        "active": "recent",
        "emerging": "increase",
        "repeated": "repeatShare",
        "diverse": "effectiveTopics",
    }
    return {
        category: sorted(
            (entry for entry in entries if entry["eligibility"][category]),
            key=lambda entry: (-entry[field], entry["id"]),
        )[:5]
        for category, field in fields.items()
    }


def is_rate_limit(error):
    return (
        isinstance(error, requests.HTTPError)
        and error.response is not None
        and error.response.status_code == 429
    )


def collect_sample(api, db, document, ranked):
    """Fetch details until the sample is full, passing over comments that are unavailable.

    `ranked` is in hash order and extends past the sample to provide substitutes. A detail
    that is gone (HTTP 404 or 410) is remembered and replaced by the next comment, so the
    sample stays deterministic. Other failures leave it incomplete for a later run.
    """
    cached = dict(db.execute("SELECT id, revision FROM records WHERE scope = ?", (document,)))
    gone = {
        key: (old, checked)
        for key, old, checked in db.execute(
            "SELECT id, revision, checked FROM unavailable WHERE scope = ?", (document,)
        )
    }
    retry_before = (datetime.now(UTC) - UNAVAILABLE_RETRY).isoformat()
    chosen, window, replaced, complete = [], CURATED_SAMPLE, 0, True
    for position, row in enumerate(ranked):
        if position >= window:
            break
        key, current = row["id"], revision(row)
        known = gone.get(key)
        if known and known[0] == current and known[1] > retry_before:
            window += 1
            continue
        if cached.get(key) != current:
            try:
                saved = collect_one(api, db, document, row)
            except requests.RequestException as error:
                if is_rate_limit(error):
                    raise
                if getattr(error.response, "status_code", None) != 410:
                    complete = False
                    continue
                saved = False
            if not saved:
                with db:
                    db.execute(
                        "INSERT OR REPLACE INTO unavailable VALUES (?, ?, ?, ?)",
                        (document, key, current, datetime.now(UTC).isoformat()),
                    )
                    db.execute("DELETE FROM records WHERE scope = ? AND id = ?", (document, key))
                if not known:
                    replaced += 1
                if known or replaced <= SUBSTITUTION_CAP:
                    window += 1
                else:
                    complete = False
                continue
        with db:
            db.execute("DELETE FROM unavailable WHERE scope = ? AND id = ?", (document, key))
        chosen.append(key)
    if not complete or len(chosen) != CURATED_SAMPLE:
        return False
    # Only a full sample retires the other details, including substitutes no longer needed.
    cached = [key for (key,) in db.execute("SELECT id FROM records WHERE scope = ?", (document,))]
    with db:
        db.executemany(
            "DELETE FROM records WHERE scope = ? AND id = ?",
            ((document, key) for key in set(cached) - set(chosen)),
        )
    return True


def refresh_curated(api, db):
    """Reconcile featured samples while reserving part of the budget for discovery.

    Each document whose comments were listed gets an entry with the listed IDs, which lets the
    featured package keep an earlier snapshot. Entries marked incomplete are not analysed.
    """
    featured = []
    cached_counts = dict(db.execute("SELECT scope, COUNT(*) FROM records GROUP BY scope"))
    candidates = sorted(
        CURATED_DOCUMENTS,
        key=lambda candidate: cached_counts.get(candidate[0], 0),
        reverse=True,
    )
    request_limit = api.budget.limit
    remaining = request_limit - api.budget.used
    api.budget.limit = request_limit - remaining // 3
    try:
        for document, agency, title, object_id in candidates:
            gone = db.execute(
                "SELECT COUNT(*) FROM unavailable WHERE scope = ?", (document,)
            ).fetchone()[0]
            listed = set()
            try:
                total, ranked, counts = sample_headers(
                    api, object_id, CURATED_SAMPLE + SUBSTITUTION_CAP + gone, listed
                )
            except PaginationError as error:
                print(f"Could not reconcile {document}: {error}")
                continue
            featured.append({"id": document, "incomplete": True, "listed": listed})
            cached = [
                key for (key,) in db.execute("SELECT id FROM records WHERE scope = ?", (document,))
            ]
            with db:
                db.executemany(
                    "DELETE FROM records WHERE scope = ? AND id = ?",
                    ((document, key) for key in set(cached) - {row["id"] for row in ranked}),
                )
            if not ranked:
                continue
            if collect_sample(api, db, document, ranked):
                featured[-1] = {
                    "id": document,
                    "agency": agency,
                    "title": title,
                    "total": total,
                    "sampleLimit": CURATED_SAMPLE,
                    **({"postedCounts": counts} if counts is not None else {}),
                    "listed": listed,
                }
    except BudgetExceeded:
        pass
    except requests.RequestException as error:
        print(f"Curated refresh interrupted ({type(error).__name__}).")
        if is_rate_limit(error):
            request_limit = api.budget.used
    finally:
        api.budget.limit = request_limit
    for scope in featured:
        unavailable = db.execute("SELECT id FROM unavailable WHERE scope = ?", (scope["id"],))
        scope["listed"] = sorted(scope["listed"] - {key for (key,) in unavailable})
    return featured


def hash_sample(keys):
    """Return the comment IDs with the smallest SHA-256 digests, a reproducible random sample."""
    return heapq.nsmallest(
        CURATED_SAMPLE, keys, key=lambda key: hashlib.sha256(key.encode()).digest()
    )


def featured_scope(entry, rows):
    """Describe a collected document for the featured package, sampling one that is too large."""
    scope = {name: entry[name] for name in ("id", "agency", "title", "total")}
    scope["listed"] = sorted(row["id"] for row in rows)
    if entry["total"] > CURATED_SAMPLE:
        scope.update(sampleLimit=CURATED_SAMPLE, sample=sorted(hash_sample(scope["listed"])))
        if counts := posted_counts(rows):
            scope["postedCounts"] = counts
    return scope


def add_official_context(api, scopes):
    """Look up the agency summary and docket status of documents that will be analysed."""
    for scope in scopes:
        if scope.get("incomplete"):
            continue
        document = scope["id"]
        docket = document.rsplit("-", 1)[0]
        try:
            if summary := official_summary(api.get_request_json, docket, document):
                scope["officialSummary"] = summary
            if status := official_status(api.get_request_json, docket, document):
                scope["officialStatus"] = status
        except BudgetExceeded:
            break


def refresh(api, db, today, model_dir, *, topic_days=7, topic_change=0.10, featured_scopes=None):
    schema(db)
    today_iso = today.isoformat()
    total_limit = api.budget.limit
    discovery_limit = min(total_limit, api.budget.used + max(30, total_limit // 4))
    api.budget.limit = discovery_limit
    try:
        discovered = initial_candidates(api, today)
        popular = popular_candidates(api, db, today)
    except (BudgetExceeded, requests.RequestException) as error:
        if is_rate_limit(error):
            total_limit = api.budget.used
        discovered = []
        popular = []
        discovery_interrupted = True
    else:
        discovery_interrupted = False
    with db:
        for candidate in discovered + popular:
            db.execute(
                "INSERT OR REPLACE INTO scopes VALUES (?, ?, ?)",
                (candidate["id"], json.dumps(candidate), today_iso),
            )
        db.execute(
            "DELETE FROM scopes WHERE observed < ?", ((today - timedelta(days=30)).isoformat(),)
        )
        for table in (
            "records",
            "analyses",
            "embeddings",
            "attempts",
            "topic_runs",
            "scope_progress",
        ):
            db.execute(
                f"DELETE FROM {table} WHERE scope NOT IN (SELECT id FROM scopes) "
                f"AND scope NOT IN ({CURATED_PLACEHOLDERS})",
                tuple(CURATED_IDS),
            )
    entries = []
    existing = dict(
        db.execute(
            f"""SELECT records.scope, COALESCE(scope_progress.complete, 0)
           FROM records LEFT JOIN scope_progress ON scope_progress.scope = records.scope
           WHERE records.scope NOT IN ({CURATED_PLACEHOLDERS})
           GROUP BY records.scope""",
            tuple(CURATED_IDS),
        )
    )
    incomplete = {scope for scope, complete in existing.items() if not complete}
    candidates = [
        json.loads(row[0])
        for row in db.execute(
            f"""SELECT scopes.candidate FROM scopes LEFT JOIN attempts ON attempts.scope = scopes.id
            LEFT JOIN scope_progress ON scope_progress.scope = scopes.id
            ORDER BY (scopes.id IN (SELECT scope FROM records) AND COALESCE(scope_progress.complete, 0) = 0) DESC,
            (scopes.id IN ({", ".join("?" for _ in popular)})) DESC,
            attempts.attempted ASC, scopes.observed DESC, scopes.rowid ASC LIMIT 40""",
            [candidate["id"] for candidate in popular],
        )
    ]
    interrupted = discovery_interrupted
    for candidate in candidates:
        try:
            total, activity = activity_inventory(api, candidate, today)
        except PaginationError:
            continue
        except BudgetExceeded:
            break
        except requests.RequestException as error:
            interrupted = True
            if is_rate_limit(error):
                total_limit = api.budget.used
                break
            continue
        with db:
            db.execute(
                "INSERT OR REPLACE INTO attempts VALUES (?, ?)",
                (candidate["id"], datetime.now(UTC).isoformat()),
            )
            if not total and candidate["id"] not in CURATED_IDS:
                db.execute("DELETE FROM records WHERE scope = ?", (candidate["id"],))
        entry = {key: value for key, value in candidate.items() if key != "objectId"}
        entry.update(
            total=total,
            coverage="paused" if total > MAX_SCOPE else "partial",
            recent=None,
            prior=None,
            history=None,
        )
        if activity is not None:
            entry["history"], entry["recent"], entry["prior"] = activity_counts(activity, today)
        entries.append(entry)

    api.budget.limit = total_limit
    if featured_scopes is not None:
        remaining = max(0, total_limit - api.budget.used)
        api.budget.limit -= min(OFFICIAL_RESERVE, remaining // 4)
    listings = {
        entry["id"]: []
        for entry in entries
        if not entry["total"] and entry["id"] not in CURATED_IDS
    }
    queue = []
    reused = 0
    cached_counts = dict(db.execute("SELECT scope, COUNT(*) FROM records GROUP BY scope"))
    selected = sorted(
        (
            entry
            for entry in entries
            if entry["id"] not in CURATED_IDS
            and 0 < entry["total"] <= MAX_SCOPE
            and (entry["total"] >= 50 or entry["recent"] or entry["id"] in cached_counts)
        ),
        key=lambda entry: (
            not (0 < cached_counts.get(entry["id"], 0) < entry["total"]),
            entry["total"] < FEATURED_MINIMUM,
            -(entry["recent"] or 0),
            entry["total"],
            entry["id"],
        ),
    )
    available_new = max(0, 20 - len(incomplete))
    selected = selected[:20]
    sampled = set()
    for entry in selected:
        scope = entry["id"]
        if scope not in existing:
            if not available_new:
                continue
            available_new -= 1
        try:
            rows = comment_headers(
                api,
                {
                    "filter[commentOnId]": next(
                        candidate["objectId"]
                        for candidate in candidates
                        if candidate["id"] == scope
                    )
                },
                MAX_SCOPE + 1,
            )
        except PaginationError:
            continue
        except BudgetExceeded:
            break
        except requests.RequestException as error:
            if is_rate_limit(error):
                api.budget.limit = api.budget.used
                break
            continue
        if len(rows) != entry["total"]:
            continue
        listings[scope] = rows
        cached = dict(db.execute("SELECT id, revision FROM records WHERE scope = ?", (scope,)))
        ids = {row["id"] for row in rows}
        with db:
            db.executemany(
                "DELETE FROM records WHERE scope = ? AND id = ?",
                ((scope, key) for key in cached.keys() - ids),
            )
        pending = [row for row in rows if cached.get(row["id"]) != revision(row)]
        reused += len(rows) - len(pending)
        sample = set(hash_sample(ids))
        needed = [row for row in pending if row["id"] in sample]
        if not needed:
            sampled.add(scope)
        if pending:
            queue.append((entry, needed, [row for row in pending if row["id"] not in sample]))
        else:
            entry["coverage"] = "complete"

    # Finish the shortest backfill first, so that each run completes as many documents as it can.
    # Every sample comes before the remaining comments of any larger document.
    missed = set()
    steps = [
        *((entry, needed, True) for entry, needed, _ in sorted(queue, key=lambda q: len(q[1]))),
        *((entry, rest, False) for entry, _, rest in sorted(queue, key=lambda q: len(q[2]))),
    ]
    try:
        for entry, rows, is_sample in steps:
            for row in rows:
                try:
                    saved = collect_one(api, db, entry["id"], row)
                except requests.RequestException as error:
                    if is_rate_limit(error):
                        raise
                    saved = False
                if not saved:
                    missed.add(entry["id"])
            if entry["id"] not in missed:
                if is_sample:
                    sampled.add(entry["id"])
                else:
                    entry["coverage"] = "complete"
    except (BudgetExceeded, requests.RequestException):
        pass
    print(f"Reused {reused} unchanged details from the checkpoint.")
    with db:
        for entry in selected:
            db.execute(
                "INSERT OR REPLACE INTO scope_progress VALUES (?, ?)",
                (entry["id"], int(entry["coverage"] == "complete")),
            )
        # Evict only completed corpora, and only after new records were saved.
        stored_scopes = db.execute(
            f"""SELECT records.scope, COALESCE(scope_progress.complete, 0)
               FROM records LEFT JOIN scope_progress ON scope_progress.scope = records.scope
               LEFT JOIN attempts ON attempts.scope = records.scope
               WHERE records.scope NOT IN ({CURATED_PLACEHOLDERS})
               GROUP BY records.scope
               ORDER BY COALESCE(scope_progress.complete, 0) ASC, attempts.attempted DESC, records.scope""",
            tuple(CURATED_IDS),
        ).fetchall()
        if not interrupted:
            for scope, complete in stored_scopes[40:]:
                if complete:
                    for table in (
                        "records",
                        "analyses",
                        "embeddings",
                        "topic_runs",
                        "scope_progress",
                    ):
                        db.execute(f"DELETE FROM {table} WHERE scope = ?", (scope,))
    if featured_scopes is not None:
        found = [
            featured_scope(entry, listings[entry["id"]])
            for entry in selected
            if entry["id"] in sampled and entry["total"] >= FEATURED_MINIMUM
        ]
        api.budget.limit = max(total_limit, api.budget.used)
        add_official_context(api, found)
        ready = {scope["id"] for scope in found}
        # Listed IDs let the package retire an earlier snapshot that shows a removed comment.
        featured_scopes += found + [
            {"id": key, "incomplete": True, "listed": sorted(row["id"] for row in rows)}
            for key, rows in listings.items()
            if key not in ready
        ]
    attachment_deadline = min(api.budget.deadline - 60, time.monotonic() + 90)
    refresh_attachment_text(
        db,
        [
            *(entry["id"] for entry in featured_scopes or () if not entry.get("incomplete")),
            *(
                entry["id"]
                for entry in sorted(selected, key=lambda item: item["coverage"] != "complete")
            ),
        ],
        attachment_deadline,
    )
    provider = None
    tried_provider = False
    for entry in entries:
        if entry["coverage"] != "complete" or time.monotonic() >= api.budget.deadline - 60:
            continue
        if model_dir and not tried_provider and entry["total"] >= 50:
            tried_provider = True
            try:
                provider = MiniLMProvider(model_dir)
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                print(f"Topic model unavailable ({type(error).__name__}).")
        try:
            entry.update(
                analyze(
                    db,
                    entry["id"],
                    provider,
                    api.budget.deadline - 45,
                    topic_days=topic_days,
                    topic_change=topic_change,
                )
            )
        except AnalysisCancelled:
            break
        except (OSError, RuntimeError, ValueError) as error:
            print(f"Analysis deferred for {entry['id']} ({type(error).__name__}).")
    return {
        "schemaVersion": 1,
        "generatedAt": datetime.now(UTC).isoformat(),
        "endExclusive": today_iso,
        "windowDays": 7,
        "candidateCount": len(entries),
        "incompleteRefresh": interrupted or not entries,
        "candidatePoolSize": len(candidates),
        "candidateWindowStart": (today - timedelta(days=7)).isoformat(),
        "candidatePoolTruncated": len(candidates) == 40 or len(entries) < len(candidates),
        "coverageCounts": dict(Counter(entry["coverage"] for entry in entries)),
        "categories": rankings(entries),
    }


def compact_checkpoint(db, max_bytes=MAX_CHECKPOINT_DB):
    """Keep the checkpoint restorable, shedding older corpora if reclaiming pages is insufficient."""

    def stats():
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        free = db.execute("PRAGMA freelist_count").fetchone()[0]
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        return pages * page_size, free * page_size

    size, free = stats()
    evicted = 0
    if size - free > max_bytes:
        scopes = db.execute("""
            SELECT DISTINCT records.scope
            FROM records
            LEFT JOIN scope_progress ON scope_progress.scope = records.scope
            LEFT JOIN attempts ON attempts.scope = records.scope
            ORDER BY COALESCE(scope_progress.complete, 0) DESC, attempts.attempted, records.scope
        """).fetchall()
        for (scope,) in scopes:
            with db:
                for table in (
                    "records",
                    "analyses",
                    "embeddings",
                    "topic_runs",
                    "scope_progress",
                    "attachment_bodies",
                ):
                    db.execute(f"DELETE FROM {table} WHERE scope = ?", (scope,))
            evicted += 1
            size, free = stats()
            if size - free <= max_bytes:
                break
    if size > max_bytes or free * 4 > size:
        db.execute("VACUUM")
    if stats()[0] > max_bytes:
        raise ValueError("Cannot fit the discovery database within the restore limit")
    if evicted:
        print(f"Evicted {evicted} stored corpora to keep the discovery checkpoint restorable.")


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--feed", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=900)
    parser.add_argument("--seconds", type=int, default=1500)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--featured-scopes", type=Path)
    parser.add_argument("--topic-days", type=int, default=7)
    parser.add_argument("--topic-change", type=float, default=0.10)
    args = parser.parse_args()
    if (
        args.requests < 1
        or args.seconds < 1
        or args.topic_days < 1
        or not 0 < args.topic_change <= 1
    ):
        parser.error(
            "Budgets and topic cadence must be positive, and topic change must be in (0, 1]."
        )
    started = time.monotonic()
    args.state.mkdir(parents=True, exist_ok=True)
    args.feed.parent.mkdir(parents=True, exist_ok=True)
    database = args.state / "discovery.sqlite3"
    featured_scopes = []
    with (
        closing(sqlite3.connect(database)) as db,
        DiscoveryClient(os.environ["REGULATIONS_GOV_API_KEY"], args.requests, args.seconds) as api,
    ):
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("Invalid checkpoint database")
        schema(db)
        if args.featured_scopes:
            featured_scopes = refresh_curated(api, db)
            add_official_context(api, featured_scopes)
        feed = refresh(
            api,
            db,
            datetime.now(UTC).date(),
            args.model_dir,
            topic_days=args.topic_days,
            topic_change=args.topic_change,
            featured_scopes=featured_scopes if args.featured_scopes else None,
        )
        compact_checkpoint(db)
        if feed["incompleteRefresh"] and args.feed.is_file():
            print("Discovery was interrupted. Retaining the previously verified feed.")
            feed = json.loads(args.feed.read_bytes())
        print(
            f"Observed {feed['candidateCount']} candidates using {api.budget.used} requests in {time.monotonic() - started:.1f}s"
        )
    write_json(args.feed, feed)
    if args.featured_scopes:
        write_json(args.featured_scopes, featured_scopes)
    write_json(
        args.state / "manifest.json",
        {
            "schemaVersion": 1,
            "generatedAt": feed["generatedAt"],
            "size": database.stat().st_size,
            "sha256": file_digest(database),
            "feedSha256": file_digest(args.feed),
        },
    )


if __name__ == "__main__":
    main()

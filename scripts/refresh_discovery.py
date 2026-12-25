"""Refresh the Explorer's comment-count feed and the candidate list it rotates through.

The library builder also imports the API client and collection helpers here.
"""

import argparse
import hashlib
import json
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

from regulations_public_comments import CommentsDownloader
from regulations_public_comments._config import API_BASE, FILTER_TIME_ZONE
from regulations_public_comments._errors import InvalidResponseError, PaginationError
from regulations_public_comments._pagination import iter_header_pages
from regulations_public_comments._validation import detail_resource, search_page
from regulations_public_comments.analytics.schema import calendar_date

CATEGORIES = ("active", "emerging")
# Always empty. Pages built before these rankings were dropped require the lists.
RETIRED_CATEGORIES = ("repeated", "diverse")
PUBLIC_ID = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)+")
DOCUMENT_ID = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{4}(?:-[A-Z]+)?-\d{4,}-\d{4,}")
# The most records that a published snapshot holds. The library builder imports it.
CURATED_SAMPLE = 500
MAX_RULE_TITLE = 500
# Older checkpoints also held comment text, so restoring allows far more than uploading.
MAX_CHECKPOINT = 300_000_000
MAX_CHECKPOINT_DB = 5_000_000
CHECKPOINT_TABLES = {"scopes", "attempts"}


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
    """Create the candidate tables and discard everything else an older checkpoint held."""
    db.execute("PRAGMA secure_delete = ON")
    stored = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for table in set(stored) - CHECKPOINT_TABLES:
        if not table.startswith("sqlite_"):
            db.execute(f'DROP TABLE "{table}"')
    db.executescript("""
        CREATE TABLE IF NOT EXISTS scopes (
            id TEXT PRIMARY KEY, candidate TEXT NOT NULL, observed TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS attempts (
            scope TEXT PRIMARY KEY, attempted TEXT NOT NULL
        );
    """)


def activity_counts(rows, today):
    days = Counter(posting_date(row["attributes"].get("postedDate")) for row in rows)
    if None in days:
        return None, None, None
    history = [days[today - timedelta(days=offset)] for offset in range(30, 0, -1)]
    return history, sum(history[-7:]), sum(history[-14:-7])


def rankings(entries):
    for entry in entries:
        recent, prior = entry["recent"], entry["prior"]
        entry["increase"] = recent - prior if recent is not None and prior is not None else None
        entry["growth"] = (
            entry["increase"] / prior if prior and entry["increase"] is not None else None
        )
        entry["eligibility"] = {
            "active": (recent or 0) > 0,
            "emerging": (recent or 0) >= 25 and (entry["increase"] or 0) >= 15,
        }

    fields = {"active": "recent", "emerging": "increase"}
    ranked = {
        category: sorted(
            (entry for entry in entries if entry["eligibility"][category]),
            key=lambda entry: (-entry[field], entry["id"]),
        )[:5]
        for category, field in fields.items()
    }
    return {**ranked, **{category: [] for category in RETIRED_CATEGORIES}}


def is_rate_limit(error):
    return (
        isinstance(error, requests.HTTPError)
        and error.response is not None
        and error.response.status_code == 429
    )


def refresh(api, db, today):
    schema(db)
    today_iso = today.isoformat()
    interrupted = False
    try:
        discovered = initial_candidates(api, today)
    except (BudgetExceeded, requests.RequestException):
        discovered = []
        interrupted = True
    with db:
        for candidate in discovered:
            db.execute(
                "INSERT OR REPLACE INTO scopes VALUES (?, ?, ?)",
                (candidate["id"], json.dumps(candidate), today_iso),
            )
        db.execute(
            "DELETE FROM scopes WHERE observed < ?", ((today - timedelta(days=30)).isoformat(),)
        )
        db.execute("DELETE FROM attempts WHERE scope NOT IN (SELECT id FROM scopes)")
    candidates = [
        json.loads(row[0])
        for row in db.execute(
            """SELECT scopes.candidate FROM scopes LEFT JOIN attempts ON attempts.scope = scopes.id
            ORDER BY attempts.attempted ASC, scopes.observed DESC, scopes.rowid ASC LIMIT 40"""
        )
    ]
    entries = []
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
                break
            continue
        with db:
            db.execute(
                "INSERT OR REPLACE INTO attempts VALUES (?, ?)",
                (candidate["id"], datetime.now(UTC).isoformat()),
            )
        entry = {key: value for key, value in candidate.items() if key != "objectId"}
        entry.update(total=total, recent=None, prior=None, history=None)
        if activity is not None:
            entry["history"], entry["recent"], entry["prior"] = activity_counts(activity, today)
        entries.append(entry)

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
        "categories": rankings(entries),
    }


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--feed", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=250)
    parser.add_argument("--seconds", type=int, default=300)
    args = parser.parse_args()
    if args.requests < 1 or args.seconds < 1:
        parser.error("Budgets must be positive.")
    started = time.monotonic()
    args.state.mkdir(parents=True, exist_ok=True)
    args.feed.parent.mkdir(parents=True, exist_ok=True)
    database = args.state / "discovery.sqlite3"
    with (
        closing(sqlite3.connect(database)) as db,
        DiscoveryClient(os.environ["REGULATIONS_GOV_API_KEY"], args.requests, args.seconds) as api,
    ):
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("Invalid checkpoint database")
        feed = refresh(api, db, datetime.now(UTC).date())
        # Reclaim the pages that older checkpoints filled with comment text.
        db.execute("VACUUM")
        if feed["incompleteRefresh"] and args.feed.is_file():
            print("Discovery was interrupted. Retaining the previously verified feed.")
            feed = json.loads(args.feed.read_bytes())
            feed["categories"].update({category: [] for category in RETIRED_CATEGORIES})
        print(
            f"Observed {feed['candidateCount']} candidates using {api.budget.used} requests in {time.monotonic() - started:.1f}s"
        )
    write_json(args.feed, feed)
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

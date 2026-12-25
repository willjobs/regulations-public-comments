"""Prepare a bounded, reviewable Explorer snapshot outside the Git checkout."""

import argparse
import json
import os
import re
import time
from dataclasses import replace
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path

from explorer_attachments import contains_contact

from regulations_public_comments import CommentsDownloader
from regulations_public_comments.analytics import (
    Dataset,
    MiniLMProvider,
    ProjectionSettings,
    TopicSettings,
    analyze_dataset,
    comments_from_rows,
    embed_comments,
)
from regulations_public_comments.analytics.schema import calendar_date

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT_ID = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{4}(?:-[A-Z]+)?-\d{4,}-\d{4,}")
MARKUP_TERMS = ("br", "nbsp", "rsquo", "lsquo", "ldquo", "rdquo", "quot", "amp", "lt", "gt", "href")
COLORS = ("#286753", "#9b5229", "#475f92", "#795090", "#997019", "#337085")


def screen_rows(rows):
    """Apply the withdrawal and contact filters to rows about to be published."""
    public = [row for row in rows if row.get("withdrawn") in (None, False, 0, "false", "0")]
    return public, [row for row in public if not contains_contact(str(row.get("comment") or ""))]


def explorer_comments(rows):
    """Keep only the fields needed by Explorer. Inline text can still contain personal information."""
    return tuple(
        replace(comment, source_fields={}, author=None, organization=None, attachment_urls=())
        for comment in comments_from_rows(rows)
    )


def explorer_record(comment, docket, document_id, attachment_ids=frozenset()):
    posted = calendar_date(comment.posted_at)
    received = calendar_date(comment.received_at)
    values = {
        "id": comment.id,
        "text": comment.text if comment.text and comment.text.strip() else None,
        "posted": posted.isoformat() if posted else None,
        "received": received.isoformat() if received else None,
        "docket": docket,
        "parent": document_id,
        "attachmentCount": comment.attachment_count,
        "attachmentTextIncluded": comment.id in attachment_ids if attachment_ids else None,
        "attachmentLinks": [],
        "source": comment.source_url,
    }
    return {key: value for key, value in values.items() if value is not None}


def unit_positions(points):
    """Scale projected points into the unit square that the map draws."""
    x0, x1 = min(p.x for p in points), max(p.x for p in points)
    y0, y1 = min(p.y for p in points), max(p.y for p in points)
    return {
        p.record_id: (
            0.5 if x0 == x1 else (p.x - x0) / (x1 - x0),
            0.5 if y0 == y1 else 1 - (p.y - y0) / (y1 - y0),
        )
        for p in points
    }


def prepare(document_id, title, limit, model_dir):
    started = time.monotonic()
    with CommentsDownloader(
        os.environ["REGULATIONS_GOV_API_KEY"], rate_limit_wait_seconds=0
    ) as api:
        rows = list(
            islice(api.iter_comments_by_document(document_id, skip_missing=False), limit + 1)
        )
    return prepare_rows(
        document_id,
        title,
        limit,
        rows,
        MiniLMProvider(model_dir),
        collection_seconds=time.monotonic() - started,
    )


def prepare_rows(
    document_id,
    title,
    limit,
    rows,
    provider,
    *,
    collection_seconds=0,
    reconciled=False,
    source_total=None,
    posted_counts=None,
    cache=None,
    cancelled=None,
):
    date = datetime.now(UTC).date().isoformat()
    docket = document_id.rsplit("-", 1)[0]
    public, included = screen_rows(rows[:limit])
    attachment_ids = {row["commentId"] for row in included if row.get("attachmentTextsIncluded")}
    attachment_text_records = len(attachment_ids)
    comments = explorer_comments(included)
    started = time.monotonic()
    embeddings = embed_comments(comments, provider, cache=cache, cancelled=cancelled)
    inference_seconds = time.monotonic() - started
    started = time.monotonic()
    result = analyze_dataset(
        Dataset(document_id, "document", comments, collected_at=date, status="partial"),
        embeddings=embeddings,
        topic_settings=TopicSettings(extra_stop_words=MARKUP_TERMS),
        projection_settings=ProjectionSettings(method="pca" if reconciled else "umap"),
    )
    analysis_seconds = time.monotonic() - started
    if not result.topics or not result.projection or not result.projection.points:
        raise ValueError("This collection did not yield a topic map")

    records = [
        explorer_record(comment, docket, document_id, attachment_ids) for comment in comments
    ]
    messages = [
        {
            "representative": group.representative_id,
            "groupId": group.id,
            "members": group.record_ids,
        }
        for group in result.duplicates.groups
    ]
    grouped = {member for message in messages for member in message["members"]}
    messages.extend(
        {"representative": record["id"], "members": [record["id"]]}
        for record in records
        if record.get("text") and record["id"] not in grouped
    )
    points = result.projection.points
    position = unit_positions(points)
    for message in messages:
        representative = message["representative"]
        topic = result.topics.assignments.get(representative)
        if topic is not None:
            message["topic"] = topic
        point = position.get(representative)
        if point is not None:
            message["point"] = point
    # A substitute may have stood in for a group representative during fitting.
    canonical = {
        chosen: original for original, chosen in result.topics.representative_substitutions.items()
    }
    assigned = {message["representative"]: message.get("topic") for message in messages}
    topics = []
    for i, topic in enumerate(result.topics.topics):
        entry = {"id": topic.id, "keywords": topic.keywords, "color": COLORS[i % len(COLORS)]}
        nearest = (canonical.get(key, key) for key in topic.representative_ids)
        if examples := [key for key in nearest if assigned.get(key) == topic.id][:3]:
            entry["examples"] = examples
        topics.append(entry)
    if not reconciled and (not result.duplicates.groups or len(topics) < 2):
        raise ValueError("Choose an example with repeated messages and at least two topics")

    print(
        f"{len(records)} records, {len(result.duplicates.groups)} repeat groups, "
        f"{len(topics)} topics, {len(points)} points, {len(embeddings.passages)} passages. "
        f"Collection {collection_seconds:.2f} s, embedding with model load {inference_seconds:.2f} s, "
        f"analysis including projection {analysis_seconds:.2f} s."
    )
    return {
        "schemaVersion": 1,
        "dataset": {
            "origin": "snapshot",
            "title": title or f"Public comments on {document_id}",
            "description": (
                f"{len(records)} public submissions collected on {date} from one document in {docket}. "
                + (
                    f"The analysis samples {limit:,} of {source_total:,} published submissions, "
                    "chosen at random from all published comments on this document. "
                    if source_total is not None
                    else "The public document inventory was reconciled before publication. "
                    if reconciled
                    else f"Collection visited up to the first {limit} detail records in API traversal order. "
                )
                + "This snapshot excludes records flagged as withdrawn or with apparent email addresses or phone numbers. "
                "It covers only this document within the docket. "
                + (
                    f"The analysis combines submitted text and extracted attachment text for "
                    f"{attachment_text_records} submissions. "
                    "Some attachments may be absent or have no extractable text."
                    if attachment_text_records
                    else "The analysis uses inline comment text."
                )
            ),
            "snapshot": date,
            "source": f"https://www.regulations.gov/document/{document_id}",
            "partial": True,
            "projection": result.projection.method.upper(),
            **(
                {"postedCounts": posted_counts}
                if source_total is not None
                and posted_counts is not None
                and sum(count for _, count in posted_counts) == source_total
                else {}
            ),
            "records": records,
            "messages": messages,
            "topics": topics,
            "smartQueries": {},
            "provenance": {
                "scope": "document",
                "recordLimit": limit,
                **(
                    {"sourceTotal": source_total, "sampling": "random"}
                    if source_total is not None
                    else {}
                ),
                "truncated": len(rows) > limit
                or (source_total is not None and source_total > limit),
                "excludedWithdrawalStatus": min(len(rows), limit) - len(public),
                "excludedContactPatterns": len(public) - len(included),
                "analysisFingerprint": result.analysis_fingerprint,
                "embeddingRevision": embeddings.model.revision,
                "passageCount": len(embeddings.passages),
                "projectionSeed": result.projection.settings.seed,
                "topicSeed": result.topics.settings.seed,
                **(
                    {"attachmentTextRecords": attachment_text_records}
                    if attachment_text_records
                    else {}
                ),
            },
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", help="Public Regulations.gov document ID")
    parser.add_argument("output", type=Path)
    parser.add_argument("--title", help="Display title for the reviewed source")
    parser.add_argument("--limit", type=int, default=250)
    parser.add_argument("--model-dir", required=True, type=Path)
    args = parser.parse_args()
    destination = args.output.resolve()
    if destination.is_relative_to(ROOT) and not destination.is_relative_to(ROOT / "build"):
        parser.error("Write the snapshot outside the checkout or under its ignored build directory")
    if destination.exists():
        parser.error("Choose a fresh output filename")
    if not DOCUMENT_ID.fullmatch(args.document) or not 1 <= args.limit <= 500:
        parser.error("Provide a document ID and a limit between 1 and 500")
    if not os.environ.get("REGULATIONS_GOV_API_KEY"):
        parser.error("Set REGULATIONS_GOV_API_KEY")
    snapshot = prepare(args.document, args.title, args.limit, args.model_dir)
    payload = json.dumps(snapshot, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
    if len(payload.encode()) > 5_000_000:
        parser.error("Snapshot exceeds 5 MB. Choose a smaller example")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Keep a review candidate private regardless of the caller's umask.
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        output.write(payload)


if __name__ == "__main__":
    main()

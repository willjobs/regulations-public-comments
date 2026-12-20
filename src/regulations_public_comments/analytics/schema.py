"""Versioned source records and adapters for downloader exports."""

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from typing import Literal
from urllib.parse import quote

from .._exports.csv import read_csv_rows
from .._models import FilePath, JSONValue

SCHEMA_VERSION = "1.0"


@dataclass(frozen=True)
class Comment:
    id: str
    text: str | None = None
    posted_at: str | None = None
    received_at: str | None = None
    docket_id: str | None = None
    document_id: str | None = None
    document_object_id: str | None = None
    source_url: str | None = None
    author: str | None = None
    organization: str | None = None
    attachment_count: int | None = None
    attachment_urls: tuple[str, ...] = ()
    source_fields: Mapping[str, JSONValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("Comment IDs must be nonblank")
        if self.attachment_count is not None and self.attachment_count < 0:
            raise ValueError("Attachment counts must be nonnegative")
        for value in (self.posted_at, self.received_at):
            calendar_date(value)


@dataclass(frozen=True)
class Source:
    id: str
    title: str | None = None
    url: str | None = None


@dataclass(frozen=True)
class CollectionSummary:
    scope: Literal["docket", "document", "import"]
    collected_count: int
    status: Literal["complete", "partial", "unknown", "error"]
    reported_count: int | None
    collected_at: str | None
    provenance: str | None
    problems: tuple[str, ...]
    docket: Source | None
    documents: tuple[Source, ...]


@dataclass(frozen=True)
class Dataset:
    id: str
    scope: Literal["docket", "document", "import"]
    comments: tuple[Comment, ...] = ()
    docket: Source | None = None
    documents: tuple[Source, ...] = ()
    collected_at: str | None = None
    status: Literal["complete", "partial", "unknown", "error"] = "unknown"
    provenance: str | None = None
    reported_count: int | None = None
    problems: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        index_comments(self.comments)
        calendar_date(self.collected_at)
        if not self.id.strip() or self.schema_version != SCHEMA_VERSION:
            raise ValueError("Invalid dataset ID or unsupported schema version")
        if self.reported_count is not None and self.reported_count < 0:
            raise ValueError("Reported count must be nonnegative")

    @property
    def collected_count(self) -> int:
        return len(self.comments)

    def summary(self) -> CollectionSummary:
        """Preserve collection coverage and provenance without copying comments."""
        return CollectionSummary(
            self.scope,
            self.collected_count,
            self.status,
            self.reported_count,
            self.collected_at,
            self.provenance,
            tuple(self.problems),
            self.docket,
            tuple(self.documents),
        )

    def fingerprint(self) -> str:
        """Fingerprint source data and metadata independently of input comment order."""
        digest = hashlib.sha256()
        digest.update(_canonical_json((self.schema_version, self.id, asdict(self.summary()))))
        for comment in sorted(self.comments, key=lambda record: record.id):
            digest.update(b"\n")
            digest.update(_canonical_json(asdict(comment)))
        return f"dataset-1:{digest.hexdigest()}"


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def index_comments(comments: Iterable[Comment]) -> dict[str, Comment]:
    """Index records in stable ID order and reject ambiguous source identities."""
    indexed = {}
    for comment in comments:
        if comment.id in indexed:
            raise ValueError(f"Duplicate comment ID: {comment.id!r}")
        indexed[comment.id] = comment
    return dict(sorted(indexed.items()))


def has_text(comment: Comment) -> bool:
    return bool(comment.text and comment.text.strip())


def calendar_date(value: str | None) -> date | None:
    """Use UTC for offset-aware timestamps and treat naive timestamps as UTC."""
    if value is None:
        return None
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Invalid ISO date or timestamp: {value!r}") from exc
    if timestamp.tzinfo is not None:
        timestamp = timestamp.astimezone(UTC)
    return timestamp.date()


def _string(row: Mapping[str, JSONValue], key: str) -> str | None:
    value = row.get(key)
    return value if isinstance(value, str) else None


def _attachment_count(row: Mapping[str, JSONValue]) -> int | None:
    attachments = row.get("attachments")
    if isinstance(attachments, str) and attachments.strip():
        attachments = json.loads(attachments)
    if isinstance(attachments, list):
        return len(attachments)
    count = row.get("attachmentCount")
    if isinstance(count, int) and not isinstance(count, bool):
        return count
    if isinstance(count, str) and count.isdecimal():
        return int(count)
    return None


def comments_from_rows(rows: Iterable[Mapping[str, JSONValue]]) -> tuple[Comment, ...]:
    """Adapt normalized downloader rows, CSV dictionaries or API detail resources."""
    comments = []
    for row in rows:
        fields: Mapping[str, JSONValue]
        attributes = row.get("attributes")
        if isinstance(attributes, dict):
            fields = {**attributes, "commentId": row.get("id")}
        else:
            fields = row
        record_id = _string(fields, "commentId")
        if not record_id:
            raise ValueError("Expected commentId or a comment detail resource")
        author = " ".join(
            name for key in ("firstName", "lastName") if (name := _string(fields, key))
        )
        links = _string(fields, "attachmentLinks")
        comments.append(
            Comment(
                id=record_id,
                text=_string(fields, "comment") or None,
                posted_at=_string(fields, "postedDate") or None,
                received_at=_string(fields, "receiveDate") or None,
                docket_id=_string(fields, "docketId") or None,
                document_id=_string(fields, "commentOnDocumentId") or None,
                document_object_id=_string(fields, "commentOn") or None,
                source_url=f"https://www.regulations.gov/comment/{quote(record_id, safe='')}",
                author=author or None,
                organization=_string(fields, "organization") or None,
                attachment_count=_attachment_count(fields),
                attachment_urls=tuple(link for link in (links or "").split("|") if link),
                source_fields=dict(row),
            )
        )
    return tuple(index_comments(comments).values())


def comments_from_csv(path: FilePath) -> tuple[Comment, ...]:
    """Load a downloader CSV, including large fields and an optional UTF-8 BOM."""
    return comments_from_rows(read_csv_rows(path))

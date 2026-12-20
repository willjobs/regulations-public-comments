"""Pure selections, submission counts, and distinct-message aggregations."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from .duplicates import DuplicateResult
from .schema import Comment, calendar_date, has_text, index_comments

DateField = Literal["posted_at", "received_at"]
Granularity = Literal["day", "week", "month"]
BreakdownField = Literal["document", "group", "topic"]
CountMode = Literal["count", "share"]


@dataclass(frozen=True)
class Selection:
    record_ids: tuple[str, ...] | None = None
    document_ids: tuple[str | None, ...] | None = None
    group_ids: tuple[str | None, ...] | None = None
    topic_ids: tuple[str | None, ...] | None = None
    has_inline_text: bool | None = None
    has_attachments: bool | None = None
    date_field: DateField = "posted_at"
    start: str | None = None
    end: str | None = None
    unknown_date: bool = False


@dataclass(frozen=True)
class Counts:
    submissions: int = 0
    text_eligible: int = 0
    repeated: int = 0
    distinct_messages: int = 0
    with_attachments: int = 0
    attachment_count_unknown: int = 0

    @property
    def repeated_share(self) -> float | None:
        return self.repeated / self.text_eligible if self.text_eligible else None


@dataclass(frozen=True)
class Bucket:
    key: str | None
    counts: Counts
    submission_value: int | float | None
    distinct_message_value: int | float | None
    other: bool = False
    categories: tuple[Bucket, ...] = ()


@dataclass(frozen=True)
class Breakdown:
    buckets: tuple[Bucket, ...]
    totals: Counts
    mode: CountMode
    field: str
    granularity: Granularity | None = None
    stack_by: BreakdownField | None = None


def _date_of(comment: Comment, field: DateField) -> date | None:
    return calendar_date(comment.posted_at if field == "posted_at" else comment.received_at)


def _matches(value: str | None, options: set[str | None] | None) -> bool:
    return options is None or value in options


def _has_attachment(comment: Comment) -> bool:
    return bool(comment.attachment_count or comment.attachment_urls)


def select_comments(
    comments: Iterable[Comment],
    selection: Selection = Selection(),
    *,
    duplicates: DuplicateResult | None = None,
    topics: Mapping[str, str | None] | None = None,
) -> tuple[Comment, ...]:
    """Intersect categories and union values within a category."""
    records = index_comments(comments)
    if selection.date_field not in ("posted_at", "received_at"):
        raise ValueError("Unknown date field")
    start, end = calendar_date(selection.start), calendar_date(selection.end)
    if start and end and start >= end:
        raise ValueError("Selection start must precede end")
    if selection.unknown_date and (start or end):
        raise ValueError("Unknown date cannot be combined with a date range")
    assignments = duplicates.assignments if duplicates else {}
    topic_assignments = topics if topics is not None else {}
    ids: set[str | None] | None = (
        set(selection.record_ids) if selection.record_ids is not None else None
    )
    docs = set(selection.document_ids) if selection.document_ids is not None else None
    groups = set(selection.group_ids) if selection.group_ids is not None else None
    themes = set(selection.topic_ids) if selection.topic_ids is not None else None
    selected = []
    for record in records.values():
        if not _matches(record.id, ids) or not _matches(record.document_id, docs):
            continue
        if not _matches(assignments.get(record.id), groups):
            continue
        if not _matches(topic_assignments.get(record.id), themes):
            continue
        if selection.has_inline_text is not None and has_text(record) != selection.has_inline_text:
            continue
        if selection.has_attachments is True and not _has_attachment(record):
            continue
        if selection.has_attachments is False and (
            record.attachment_count != 0 or _has_attachment(record)
        ):
            continue
        if start or end or selection.unknown_date:
            when = _date_of(record, selection.date_field)
            if selection.unknown_date:
                if when is not None:
                    continue
            elif when is None or (start and when < start) or (end and when >= end):
                continue
        selected.append(record)
    return tuple(selected)


def _count(records: Iterable[Comment], groups: Mapping[str, str | None]) -> Counts:
    submissions = eligible = repeated = attachments = unknown = 0
    messages = set()
    for comment in records:
        submissions += 1
        attachments += _has_attachment(comment)
        unknown += comment.attachment_count is None
        if has_text(comment):
            eligible += 1
            group = groups.get(comment.id)
            repeated += group is not None
            messages.add(("group", group) if group is not None else ("record", comment.id))
    return Counts(submissions, eligible, repeated, len(messages), attachments, unknown)


def summarize_comments(
    comments: Iterable[Comment], *, duplicates: DuplicateResult | None = None
) -> Counts:
    """Count selected records using their existing assignments."""
    return _count(index_comments(comments).values(), duplicates.assignments if duplicates else {})


def _bucket(
    key: str | None,
    counts: Counts,
    totals: Counts,
    mode: CountMode,
    *,
    other: bool = False,
) -> Bucket:
    if mode == "count":
        return Bucket(key, counts, counts.submissions, counts.distinct_messages, other)
    if mode != "share":
        raise ValueError("Unknown count mode")
    return Bucket(
        key,
        counts,
        counts.submissions / totals.submissions if totals.submissions else None,
        counts.distinct_messages / totals.distinct_messages if totals.distinct_messages else None,
        other,
    )


def _category(
    record: Comment,
    field: BreakdownField,
    groups: Mapping[str, str | None],
    topics: Mapping[str, str | None],
) -> str | None:
    if field == "document":
        return record.document_id
    if field == "group":
        return groups.get(record.id)
    return topics.get(record.id)


def compute_submission_timeline(
    comments: Iterable[Comment],
    *,
    duplicates: DuplicateResult | None = None,
    date_field: DateField = "posted_at",
    granularity: Granularity = "day",
    mode: CountMode = "count",
    stack_by: BreakdownField | None = None,
    topics: Mapping[str, str | None] | None = None,
    top: int | None = None,
) -> Breakdown:
    """Return occupied calendar bins and optional aligned category stacks."""
    if date_field not in ("posted_at", "received_at"):
        raise ValueError("Unknown date field")
    if granularity not in ("day", "week", "month"):
        raise ValueError("Unknown timeline granularity")
    records = index_comments(comments)
    assignments = duplicates.assignments if duplicates else {}
    bins: dict[str | None, list[Comment]] = defaultdict(list)
    bins[None] = []
    for record in records.values():
        day = _date_of(record, date_field)
        if day is not None and granularity == "week":
            day -= timedelta(days=day.weekday())
        if day is not None and granularity == "month":
            day = day.replace(day=1)
        bins[day.isoformat() if day is not None else None].append(record)
    totals = _count(records.values(), assignments)
    topic_assignments = topics if topics is not None else {}
    categories: tuple[Bucket, ...] = ()
    if stack_by is not None:
        categories = compute_breakdown(
            records.values(), stack_by, duplicates=duplicates, topics=topics, top=top
        ).buckets
    stack_keys = {item.key for item in categories if not item.other}
    buckets = []
    for key in sorted(bins, key=lambda key: (key is None, key or "")):
        counts = _count(bins[key], assignments)
        bucket = _bucket(key, counts, totals, mode)
        if stack_by is not None:
            stacks: dict[tuple[str | None, bool], list[Comment]] = defaultdict(list)
            for record in bins[key]:
                category = _category(record, stack_by, assignments, topic_assignments)
                stack_key = (category, False) if category in stack_keys else (None, True)
                stacks[stack_key].append(record)
            bucket = Bucket(
                key,
                counts,
                bucket.submission_value,
                bucket.distinct_message_value,
                categories=tuple(
                    _bucket(
                        item.key,
                        _count(stacks[(item.key, item.other)], assignments),
                        counts,
                        mode,
                        other=item.other,
                    )
                    for item in categories
                ),
            )
        buckets.append(bucket)
    return Breakdown(tuple(buckets), totals, mode, date_field, granularity, stack_by)


def compute_breakdown(
    comments: Iterable[Comment],
    field: BreakdownField,
    *,
    duplicates: DuplicateResult | None = None,
    topics: Mapping[str, str | None] | None = None,
    top: int | None = None,
    mode: CountMode = "count",
) -> Breakdown:
    """Rank categories by submissions and combine the remaining categories into Other."""
    if field not in ("document", "group", "topic"):
        raise ValueError("Unknown breakdown field")
    if top is not None and top < 0:
        raise ValueError("Top category count must be nonnegative")
    if mode not in ("count", "share"):
        raise ValueError("Unknown count mode")
    records = index_comments(comments)
    assignments = duplicates.assignments if duplicates else {}
    topic_assignments = topics if topics is not None else {}
    bins: dict[str | None, list[Comment]] = defaultdict(list)
    for record in records.values():
        bins[_category(record, field, assignments, topic_assignments)].append(record)
    keys = sorted(bins, key=lambda key: (-len(bins[key]), key is None, key or ""))
    totals = _count(records.values(), assignments)
    buckets = [_bucket(key, _count(bins[key], assignments), totals, mode) for key in keys[:top]]
    if top is not None and len(keys) > top:
        others = (record for key in keys[top:] for record in bins[key])
        buckets.append(_bucket(None, _count(others, assignments), totals, mode, other=True))
    return Breakdown(tuple(buckets), totals, mode, field)

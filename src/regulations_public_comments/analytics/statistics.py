"""Pure selections, submission counts, and distinct-message aggregations."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from .duplicates import DuplicateResult, validate_duplicates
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


class StatisticsIndex:
    """Reuse validated records and assignments for repeated filtering and aggregation."""

    def __init__(
        self,
        comments: Iterable[Comment],
        *,
        duplicates: DuplicateResult | None = None,
        topics: Mapping[str, str | None] | None = None,
    ) -> None:
        self._records = index_comments(comments)
        groups = _group_assignments(self._records, duplicates)
        self._groups = dict(groups) if groups is not None else None
        self._topics = dict(topics) if topics is not None else None
        self._last_selection: tuple[Selection, dict[str, Comment]] | None = None

    def _select(self, selection: Selection) -> dict[str, Comment]:
        return {
            record.id: record
            for record in _select_comments(self._records, selection, self._groups, self._topics)
        }

    def _selected_records(self, selection: Selection) -> dict[str, Comment]:
        if selection == Selection():
            return self._records
        try:
            hash(selection)
        except TypeError:
            return self._select(selection)
        if self._last_selection is None or selection != self._last_selection[0]:
            self._last_selection = selection, self._select(selection)
        return self._last_selection[1]

    def select(self, selection: Selection = Selection()) -> tuple[Comment, ...]:
        """Select records using the prepared collection."""
        return tuple(self._selected_records(selection).values())

    def summarize(self, selection: Selection = Selection()) -> Counts:
        """Count selected submissions and messages."""
        return _count(self._selected_records(selection).values(), self._groups or {})

    def breakdown(
        self,
        field: BreakdownField,
        *,
        selection: Selection = Selection(),
        top: int | None = None,
        mode: CountMode = "count",
    ) -> Breakdown:
        """Rank categories within the selected records."""
        return _compute_breakdown(
            self._selected_records(selection), field, self._groups, self._topics, top, mode
        )

    def timeline(
        self,
        *,
        selection: Selection = Selection(),
        date_field: DateField = "posted_at",
        granularity: Granularity = "day",
        mode: CountMode = "count",
        stack_by: BreakdownField | None = None,
        top: int | None = None,
        sparse: bool = False,
    ) -> Breakdown:
        """Calculate a timeline for a selection, optionally omitting empty categories."""
        return _timeline(
            self._selected_records(selection),
            self._groups,
            self._topics,
            date_field,
            granularity,
            mode,
            stack_by,
            top,
            sparse,
        )


def _date_of(comment: Comment, field: DateField) -> date | None:
    return calendar_date(comment.posted_at if field == "posted_at" else comment.received_at)


def _matches(value: str | None, options: set[str | None] | None) -> bool:
    return options is None or value in options


def _has_attachment(comment: Comment) -> bool:
    return bool(comment.attachment_count or comment.attachment_urls)


def _group_assignments(
    records: dict[str, Comment], duplicates: DuplicateResult | None
) -> Mapping[str, str | None] | None:
    if duplicates is None:
        return None
    validate_duplicates(records, duplicates, allow_subset=True)
    return duplicates.assignments


def _require_assignments(
    category: Literal["group", "topic"],
    records: Mapping[str, Comment],
    assignments: Mapping[str, str | None] | None,
) -> None:
    if assignments is None:
        raise ValueError(f"{category.capitalize()} analysis is required for this operation")
    if not records.keys() <= assignments.keys():
        raise ValueError(f"{category.capitalize()} assignments must cover the selected comment IDs")


def select_comments(
    comments: Iterable[Comment],
    selection: Selection = Selection(),
    *,
    duplicates: DuplicateResult | None = None,
    topics: Mapping[str, str | None] | None = None,
) -> tuple[Comment, ...]:
    """Intersect categories and union values within a category."""
    records = index_comments(comments)
    return _select_comments(records, selection, _group_assignments(records, duplicates), topics)


def _select_comments(
    records: dict[str, Comment],
    selection: Selection,
    assignments: Mapping[str, str | None] | None,
    topics: Mapping[str, str | None] | None,
) -> tuple[Comment, ...]:
    if selection.date_field not in ("posted_at", "received_at"):
        raise ValueError("Unknown date field")
    start, end = calendar_date(selection.start), calendar_date(selection.end)
    if start and end and start >= end:
        raise ValueError("Selection start must precede end")
    if selection.unknown_date and (start or end):
        raise ValueError("Unknown date cannot be combined with a date range")
    if selection.group_ids:
        _require_assignments("group", records, assignments)
    if selection.topic_ids:
        _require_assignments("topic", records, topics)
    assignments = assignments or {}
    topic_assignments = topics or {}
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
    records = index_comments(comments)
    return _count(records.values(), _group_assignments(records, duplicates) or {})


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
    sparse: bool = False,
) -> Breakdown:
    """Return calendar bins and optional category stacks.

    With sparse=True, omit empty category buckets while retaining their global
    order within each bin and keeping the same share denominators.
    """
    records = index_comments(comments)
    groups = _group_assignments(records, duplicates)
    return _timeline(records, groups, topics, date_field, granularity, mode, stack_by, top, sparse)


def _timeline(
    records: dict[str, Comment],
    groups: Mapping[str, str | None] | None,
    topics: Mapping[str, str | None] | None,
    date_field: DateField,
    granularity: Granularity,
    mode: CountMode,
    stack_by: BreakdownField | None,
    top: int | None,
    sparse: bool,
) -> Breakdown:
    if date_field not in ("posted_at", "received_at"):
        raise ValueError("Unknown date field")
    if granularity not in ("day", "week", "month"):
        raise ValueError("Unknown timeline granularity")
    assignments = groups or {}
    bins: dict[str | None, list[Comment]] = defaultdict(list)
    bins[None] = []
    date_keys: dict[str | None, str | None] = {None: None}
    for record in records.values():
        timestamp = record.posted_at if date_field == "posted_at" else record.received_at
        if timestamp not in date_keys:
            day = calendar_date(timestamp)
            assert day is not None
            if granularity == "week":
                day -= timedelta(days=day.weekday())
            elif granularity == "month":
                day = day.replace(day=1)
            date_keys[timestamp] = day.isoformat()
        bins[date_keys[timestamp]].append(record)
    totals = _count(records.values(), assignments)
    topic_assignments = topics if topics is not None else {}
    category_order: dict[tuple[str | None, bool], int] = {}
    if stack_by is not None:
        _validate_breakdown(records, stack_by, groups, topics, top, mode)
        frequencies = Counter(
            _category(record, stack_by, assignments, topic_assignments)
            for record in records.values()
        )
        category_keys = _rank_categories(frequencies)
        category_order = {(category, False): i for i, category in enumerate(category_keys[:top])}
        if top is not None and len(category_keys) > top:
            category_order[None, True] = top
    buckets = []
    for key in sorted(bins, key=lambda key: (key is None, key or "")):
        counts = _count(bins[key], assignments)
        bucket = _bucket(key, counts, totals, mode)
        if stack_by is not None:
            stacks: dict[tuple[str | None, bool], list[Comment]] = defaultdict(list)
            for record in bins[key]:
                category = _category(record, stack_by, assignments, topic_assignments)
                stack_key = (
                    (category, False) if (category, False) in category_order else (None, True)
                )
                stacks[stack_key].append(record)
            categories = (
                sorted(stacks, key=category_order.__getitem__) if sparse else category_order
            )
            bucket = Bucket(
                key,
                counts,
                bucket.submission_value,
                bucket.distinct_message_value,
                categories=tuple(
                    _bucket(
                        category,
                        _count(stacks[category, other], assignments),
                        counts,
                        mode,
                        other=other,
                    )
                    for category, other in categories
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
    records = index_comments(comments)
    return _compute_breakdown(
        records, field, _group_assignments(records, duplicates), topics, top, mode
    )


def _compute_breakdown(
    records: dict[str, Comment],
    field: BreakdownField,
    groups: Mapping[str, str | None] | None,
    topics: Mapping[str, str | None] | None,
    top: int | None,
    mode: CountMode,
) -> Breakdown:
    _validate_breakdown(records, field, groups, topics, top, mode)
    assignments = groups or {}
    topic_assignments = topics or {}
    bins: dict[str | None, list[Comment]] = defaultdict(list)
    for record in records.values():
        bins[_category(record, field, assignments, topic_assignments)].append(record)
    keys = _rank_categories({key: len(values) for key, values in bins.items()})
    totals = _count(records.values(), assignments)
    buckets = [_bucket(key, _count(bins[key], assignments), totals, mode) for key in keys[:top]]
    if top is not None and len(keys) > top:
        others = (record for key in keys[top:] for record in bins[key])
        buckets.append(_bucket(None, _count(others, assignments), totals, mode, other=True))
    return Breakdown(tuple(buckets), totals, mode, field)


def _validate_breakdown(
    records: dict[str, Comment],
    field: BreakdownField,
    groups: Mapping[str, str | None] | None,
    topics: Mapping[str, str | None] | None,
    top: int | None,
    mode: CountMode,
) -> None:
    if field not in ("document", "group", "topic"):
        raise ValueError("Unknown breakdown field")
    if top is not None and top < 0:
        raise ValueError("Top category count must be nonnegative")
    if mode not in ("count", "share"):
        raise ValueError("Unknown count mode")
    if field == "group":
        _require_assignments("group", records, groups)
    elif field == "topic":
        _require_assignments("topic", records, topics)


def _rank_categories(frequencies: Mapping[str | None, int]) -> list[str | None]:
    return sorted(frequencies, key=lambda key: (-frequencies[key], key is None, key or ""))

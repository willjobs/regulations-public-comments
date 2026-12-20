"""SQLite FTS5 lexical retrieval and exact NumPy passage retrieval."""

import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Self

from .duplicates import DuplicateResult
from .embeddings import Embeddings, _unit_rows, text_variants
from .schema import Comment, index_comments
from .statistics import Selection, select_comments

if TYPE_CHECKING:
    from numpy.typing import ArrayLike

SearchMode = Literal["smart", "keyword", "semantic"]
QuerySyntax = Literal["phrase", "fts", "literal"]


class SearchQueryError(ValueError):
    """Invalid FTS5 query grammar."""


@dataclass(frozen=True)
class SearchSettings:
    candidate_pool: int = 100
    rrf_constant: int = 60
    snippet_context: int = 72

    def __post_init__(self) -> None:
        if self.candidate_pool < 1 or self.rrf_constant < 1 or self.snippet_context < 0:
            raise ValueError("Invalid search settings")


@dataclass(frozen=True)
class Evidence:
    record_id: str
    text: str
    start: int
    end: int
    match_start: int
    match_end: int
    passage_id: str | None = None


@dataclass(frozen=True)
class SearchHit:
    record_id: str
    group_id: str | None
    group_size: int | None
    score: float
    evidence: Evidence
    lexical_rank: int | None = None
    semantic_rank: int | None = None


@dataclass(frozen=True)
class SearchResults:
    hits: tuple[SearchHit, ...]
    mode: SearchMode
    selected_count: int
    lexical_eligible_count: int
    semantic_eligible_count: int
    candidate_pool: int
    rrf_constant: int
    limit: int
    collapse_groups: bool


class SearchIndex:
    """Own an in-memory SQLite index and optional row-aligned passage vectors."""

    def __init__(
        self,
        comments: Iterable[Comment],
        *,
        embeddings: Embeddings | None = None,
        duplicates: DuplicateResult | None = None,
        topics: Mapping[str, str | None] | None = None,
        settings: SearchSettings = SearchSettings(),
    ) -> None:
        self._records = index_comments(comments)
        self._variants = text_variants(self._records.values())
        self._variant_records = {variant.id: variant.record_ids for variant in self._variants}
        self._text_record_count = sum(map(len, self._variant_records.values()))
        if embeddings is not None and embeddings.variants != self._variants:
            raise ValueError("Search embeddings must describe the same original text variants")
        if duplicates is not None and duplicates.assignments.keys() != self._records.keys():
            raise ValueError("Duplicate assignments must cover the same comment IDs")
        self._embeddings = embeddings
        self._duplicates = duplicates
        self._groups = duplicates.assignments.copy() if duplicates else {}
        self._group_sizes = (
            {group.id: group.size for group in duplicates.groups} if duplicates else {}
        )
        self._topics = dict(topics) if topics is not None else None
        self._settings = settings
        self._text = {
            variant.id: self._records[variant.representative_id].text or ""
            for variant in self._variants
        }
        self._markers = self._choose_markers()
        self._db = sqlite3.connect(":memory:")
        try:
            try:
                self._db.execute(
                    "CREATE VIRTUAL TABLE lex USING fts5(variant UNINDEXED, text, "
                    "tokenize='unicode61 remove_diacritics 2')"
                )
            except sqlite3.OperationalError as exc:
                raise RuntimeError("Search requires a SQLite build with FTS5") from exc
            self._db.executemany("INSERT INTO lex VALUES (?, ?)", self._text.items())
            self._db.commit()
        except BaseException:
            self._db.close()
            raise

    def _choose_markers(self) -> tuple[str, str]:
        marker = "\u0001"
        while any(marker in text for text in self._text.values()):
            marker += "\u0001"
        return marker + ">", marker + "<"

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _snippet(
        self, variant: str, record_id: str, start: int, end: int, passage_id: str | None = None
    ) -> Evidence:
        text = self._text[variant]
        context = self._settings.snippet_context if passage_id is None else 0
        left, right = max(0, start - context), min(len(text), end + context)
        return Evidence(record_id, text[left:right], left, right, start, end, passage_id)

    def _lexical(
        self, query: str, syntax: QuerySyntax, eligible: dict[str, tuple[str, ...]]
    ) -> Iterable[tuple[float, Evidence]]:
        if not query.strip() or not eligible:
            return
        if syntax == "literal":
            expression = re.compile(re.escape(query), re.IGNORECASE)
            for variant, ids in sorted(eligible.items()):
                if match := expression.search(self._text[variant]):
                    for record_id in ids:
                        yield 1.0, self._snippet(variant, record_id, *match.span())
            return
        if syntax == "phrase":
            query = '"' + query.replace('"', '""') + '"'
        prefix, suffix = self._markers
        sql = "SELECT rowid, variant, bm25(lex) FROM lex WHERE lex MATCH ?"
        parameters = [query]
        if len(eligible) != len(self._variants):
            sql += " AND variant IN (SELECT value FROM json_each(?))"
            parameters.append(json.dumps(tuple(eligible)))
        sql += " ORDER BY 3, 2"
        try:
            for rowid, variant, score in self._db.execute(sql, parameters):
                highlighted = self._db.execute(
                    "SELECT highlight(lex, 1, ?, ?) FROM lex WHERE rowid=? AND lex MATCH ?",
                    (prefix, suffix, rowid, query),
                ).fetchone()[0]
                start = highlighted.index(prefix)
                end = highlighted.index(suffix, start + len(prefix)) - len(prefix)
                for record_id in eligible[variant]:
                    yield -score, self._snippet(variant, record_id, start, end)
        except sqlite3.OperationalError as exc:
            if "fts5" in str(exc) or "no such column" in str(exc) or "unterminated" in str(exc):
                raise SearchQueryError(f"Invalid FTS5 query: {exc}") from exc
            raise

    def _semantic(
        self, vector: "ArrayLike | None", eligible: dict[str, tuple[str, ...]]
    ) -> Iterable[tuple[float, Evidence]]:
        import numpy as np

        embeddings = self._embeddings
        if vector is None or embeddings is None:
            return
        values = np.asarray(vector, dtype=np.float32)
        if values.ndim != 1:
            raise ValueError("Expected a one-dimensional query embedding")
        unit = _unit_rows(values[None, :], dimensions=embeddings.model.dimensions)[0]
        if len(eligible) == len(self._variants):
            passage_rows = embeddings.passages
            scores = embeddings.passage_vectors @ unit
        else:
            keep = [i for i, p in enumerate(embeddings.passages) if p.variant_id in eligible]
            passage_rows = tuple(embeddings.passages[i] for i in keep)
            scores = embeddings.passage_vectors[keep] @ unit
        for index in np.argsort(-scores, kind="stable"):
            passage = passage_rows[index]
            for record_id in eligible[passage.variant_id]:
                yield (
                    float(scores[index]),
                    self._snippet(
                        passage.variant_id, record_id, passage.start, passage.end, passage.id
                    ),
                )

    def query(
        self,
        text: str = "",
        *,
        vector: "ArrayLike | None" = None,
        mode: SearchMode = "smart",
        syntax: QuerySyntax = "phrase",
        selection: Selection = Selection(),
        limit: int = 20,
        collapse_groups: bool = True,
    ) -> SearchResults:
        """Rank eligible comments, keeping the actual record and passage behind each hit."""
        if mode not in ("smart", "keyword", "semantic") or syntax not in (
            "phrase",
            "fts",
            "literal",
        ):
            raise ValueError("Unknown search mode or query syntax")
        if limit < 0:
            raise ValueError("Result limit must be nonnegative")
        if mode == "semantic" and (vector is None or self._embeddings is None):
            raise ValueError("Semantic search requires indexed embeddings and a query vector")
        if mode == "smart" and vector is not None and self._embeddings is None:
            raise ValueError("A query vector requires indexed embeddings")
        covered = self._embeddings.indexed_record_ids if self._embeddings is not None else ()
        if selection == Selection():
            selected_count = len(self._records)
            semantic_count = len(covered)
            eligible = self._variant_records
            lexical_count = self._text_record_count
        else:
            selected = select_comments(
                self._records.values(), selection, duplicates=self._duplicates, topics=self._topics
            )
            selected_ids = {record.id for record in selected}
            eligible = {}
            for variant, original_ids in self._variant_records.items():
                ids = tuple(record_id for record_id in original_ids if record_id in selected_ids)
                if ids:
                    eligible[variant] = ids
            selected_count = len(selected)
            lexical_count = sum(map(len, eligible.values()))
            semantic_count = sum(record_id in selected_ids for record_id in covered)
        pool = max(self._settings.candidate_pool, limit)

        def best(
            ranking: Iterable[tuple[float, Evidence]],
        ) -> dict[tuple[str, str], tuple[int, float, Evidence]]:
            entries: dict[tuple[str, str], tuple[int, float, Evidence]] = {}
            if not limit:
                return entries
            for score, evidence in ranking:
                group = self._groups.get(evidence.record_id) if collapse_groups else None
                key = ("group", group) if group is not None else ("record", evidence.record_id)
                if key not in entries:
                    entries[key] = len(entries) + 1, score, evidence
                    if len(entries) >= pool:
                        break
            return entries

        lexical = best(self._lexical(text, syntax, eligible)) if mode != "semantic" else {}
        semantic = (
            best(self._semantic(vector, eligible))
            if mode != "keyword" and vector is not None
            else {}
        )
        by_score: dict[float, list[SearchHit]] = defaultdict(list)
        for key in lexical.keys() | semantic.keys():
            left, right = lexical.get(key), semantic.get(key)
            contributions = [entry for entry in (left, right) if entry is not None]
            _, score, evidence = min(contributions, key=lambda entry: entry[0])
            if mode == "smart":
                score = sum(1 / (self._settings.rrf_constant + entry[0]) for entry in contributions)
            group_id = self._groups.get(evidence.record_id)
            by_score[score].append(
                SearchHit(
                    evidence.record_id,
                    group_id,
                    self._group_sizes[group_id] if group_id is not None else None,
                    score,
                    evidence,
                    left[0] if left else None,
                    right[0] if right else None,
                )
            )
        hits = [
            hit
            for score in sorted(by_score, reverse=True)
            for hit in sorted(by_score[score], key=lambda hit: hit.record_id)
        ]
        return SearchResults(
            tuple(hits[:limit]),
            mode,
            selected_count,
            lexical_count,
            semantic_count,
            pool,
            self._settings.rrf_constant,
            limit,
            collapse_groups,
        )


def build_search_index(
    comments: Iterable[Comment],
    *,
    embeddings: Embeddings | None = None,
    duplicates: DuplicateResult | None = None,
    topics: Mapping[str, str | None] | None = None,
    settings: SearchSettings = SearchSettings(),
) -> SearchIndex:
    """Create a context-manageable index. Keyword-only use needs no model or NumPy."""
    return SearchIndex(
        comments, embeddings=embeddings, duplicates=duplicates, topics=topics, settings=settings
    )

"""SQLite FTS5 lexical retrieval and exact NumPy passage retrieval."""

import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby
from operator import itemgetter
from typing import TYPE_CHECKING, Literal, Self

from .duplicates import DuplicateResult, validate_duplicates
from .embeddings import Embeddings, Passage, _unit_rows, text_variants
from .schema import Comment, index_comments
from .statistics import Selection, _select_comments

if TYPE_CHECKING:
    from numpy import float32, intp
    from numpy.typing import ArrayLike, NDArray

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


@dataclass(frozen=True)
class _Match:
    record_id: str
    variant: str
    source: int | tuple[int, int] | Passage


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
        if duplicates is not None:
            validate_duplicates(self._records, duplicates)
        self._embeddings = embeddings
        self._groups = duplicates.assignments.copy() if duplicates is not None else None
        self._group_sizes = (
            {group.id: group.size for group in duplicates.groups} if duplicates else {}
        )
        self._topics = dict(topics) if topics is not None else None
        self._settings = settings
        self._record_variants = {
            record_id: variant
            for variant, ids in self._variant_records.items()
            for record_id in ids
        }
        self._selection = lru_cache(maxsize=1)(self._prepare_selection)
        self._passage_ranges: dict[str, list[tuple[int, int]]] = {}
        if embeddings is not None:
            offset = 0
            for variant, passages in groupby(embeddings.passages, key=lambda p: p.variant_id):
                end = offset + sum(1 for _ in passages)
                self._passage_ranges.setdefault(variant, []).append((offset, end))
                offset = end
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
            # FTS5 highlighting drops NULs. Index them as spaces and keep the original
            # strings for literal search, snippets and code-point offsets.
            self._db.executemany(
                "INSERT INTO lex VALUES (?, ?)",
                ((variant, text.replace("\x00", " ")) for variant, text in self._text.items()),
            )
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
        self._selection.cache_clear()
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

    def _evidence(self, match: _Match, query: str) -> Evidence:
        source = match.source
        if isinstance(source, Passage):
            return self._snippet(
                match.variant, match.record_id, source.start, source.end, source.id
            )
        if isinstance(source, tuple):
            return self._snippet(match.variant, match.record_id, *source)
        prefix, suffix = self._markers
        highlighted = self._db.execute(
            "SELECT highlight(lex, 1, ?, ?) FROM lex WHERE rowid=? AND lex MATCH ?",
            (prefix, suffix, source, query),
        ).fetchone()[0]
        start = highlighted.index(prefix)
        end = highlighted.index(suffix, start + len(prefix)) - len(prefix)
        return self._snippet(match.variant, match.record_id, start, end)

    def _lexical(
        self, query: str, syntax: QuerySyntax, eligible: dict[str, tuple[str, ...]]
    ) -> Iterable[tuple[float, _Match]]:
        if not query.strip() or not eligible:
            return
        if syntax == "literal":
            expression = re.compile(re.escape(query), re.IGNORECASE)
            for variant, ids in eligible.items():
                if match := expression.search(self._text[variant]):
                    span = match.span()
                    for record_id in ids:
                        yield 1.0, _Match(record_id, variant, span)
            return
        sql = "SELECT rowid, variant, bm25(lex) FROM lex WHERE lex MATCH ?"
        parameters = [query]
        # Selective filters save SQLite-to-Python transfers. Broad filters are
        # cheaper to check as the matching rows stream out of SQLite.
        if len(eligible) * 4 < len(self._variants):
            sql += " AND variant IN (SELECT value FROM json_each(?))"
            parameters.append(json.dumps(tuple(eligible)))
        # The next stage resolves ties by record ID, including across variants.
        sql += " ORDER BY 3"
        try:
            for rowid, variant, score in self._db.execute(sql, parameters):
                for record_id in eligible.get(variant, ()):
                    yield -score, _Match(record_id, variant, rowid)
        except sqlite3.OperationalError as exc:
            if "fts5" in str(exc) or "no such column" in str(exc) or "unterminated" in str(exc):
                raise SearchQueryError(f"Invalid FTS5 query: {exc}") from exc
            raise

    def _passage_scores(
        self, unit: "NDArray[float32]", eligible: dict[str, tuple[str, ...]]
    ) -> tuple["NDArray[float32]", "NDArray[intp] | None"]:
        import numpy as np

        assert self._embeddings is not None
        matrix = self._embeddings.passage_vectors
        if len(eligible) == len(self._variants):
            return matrix @ unit, None
        ranges = np.asarray(
            [span for variant in eligible for span in self._passage_ranges.get(variant, ())],
            dtype=np.intp,
        ).reshape(-1, 2)
        count = int(np.sum(ranges[:, 1] - ranges[:, 0]))
        if count >= len(matrix) // 8:
            # Mark the beginnings and ends in separate passes to cancel adjacent ranges.
            boundaries = np.zeros(len(matrix) + 1, dtype=np.int8)
            boundaries[ranges[:, 0]] = 1
            boundaries[ranges[:, 1]] -= 1
            keep = np.flatnonzero(np.cumsum(boundaries[:-1], dtype=np.int8))
            return (matrix @ unit)[keep], keep

        indices = np.empty(count, dtype=np.intp)
        offset = 0
        for start, end in ranges:
            indices[offset : offset + end - start] = np.arange(start, end)
            offset += end - start
        scores = np.empty(count, dtype=np.float32)
        # Limit temporary selected vector rows to about 1 MiB.
        block = max(1, 2**20 // (matrix.shape[1] * matrix.itemsize))
        for start in range(0, count, block):
            rows = indices[start : start + block]
            scores[start : start + block] = matrix[rows] @ unit
        return scores, indices

    def _semantic(
        self, vector: "ArrayLike", eligible: dict[str, tuple[str, ...]], pool: int
    ) -> Iterable[tuple[float, _Match]]:
        import numpy as np

        embeddings = self._embeddings
        assert embeddings is not None
        values = np.asarray(vector, dtype=np.float32)
        if values.ndim != 1:
            raise ValueError("Expected a one-dimensional query embedding")
        unit = _unit_rows(values[None, :], dimensions=embeddings.model.dimensions)[0]
        scores, indices = self._passage_scores(unit, eligible)
        if not len(scores):
            return
        # Start with enough passage rows to normally fill the pool. Grow the
        # window if passages share comments or groups, preserving every score tie.
        remaining = np.arange(len(scores))
        while len(remaining):
            if len(remaining) <= pool:
                batch = remaining
                remaining = remaining[:0]
            else:
                values = scores[remaining]
                threshold = np.partition(values, len(values) - pool)[-pool]
                include = values >= threshold
                batch, remaining = remaining[include], remaining[~include]
            for i in batch[np.argsort(-scores[batch], kind="stable")]:
                passage = embeddings.passages[i if indices is None else indices[i]]
                for record_id in eligible[passage.variant_id]:
                    yield float(scores[i]), _Match(record_id, passage.variant_id, passage)
            pool *= 2

    def _prepare_selection(
        self, selection: Selection
    ) -> tuple[int, int, dict[str, tuple[str, ...]]]:
        # Scan selected records once and reuse this calculation for repeated
        # queries with the same filter.
        selected = _select_comments(self._records, selection, self._groups, self._topics)
        variants: dict[str, list[str]] = {}
        semantic_count = 0
        for record in selected:
            variant = self._record_variants.get(record.id)
            if variant is not None:
                variants.setdefault(variant, []).append(record.id)
                semantic_count += variant in self._passage_ranges
        return (
            len(selected),
            semantic_count,
            {variant: tuple(ids) for variant, ids in variants.items()},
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
        if mode != "semantic" and syntax != "literal" and "\x00" in text:
            raise SearchQueryError("FTS query cannot contain NUL characters")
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
            try:
                hash(selection)
            except TypeError:
                # Callers may supply lists for selection categories.
                selected_count, semantic_count, eligible = self._prepare_selection(selection)
            else:
                selected_count, semantic_count, eligible = self._selection(selection)
            lexical_count = sum(map(len, eligible.values()))
        pool = max(self._settings.candidate_pool, limit)

        def best(
            ranking: Iterable[tuple[float, _Match]],
        ) -> dict[tuple[str, str], tuple[int, float, _Match]]:
            entries: dict[tuple[str, str], tuple[int, float, _Match]] = {}
            if not limit:
                return entries
            for score, tied in groupby(ranking, key=itemgetter(0)):
                for _, evidence in sorted(tied, key=lambda item: item[1].record_id):
                    group = (
                        self._groups.get(evidence.record_id)
                        if collapse_groups and self._groups is not None
                        else None
                    )
                    key = ("group", group) if group is not None else ("record", evidence.record_id)
                    if key not in entries:
                        entries[key] = len(entries) + 1, score, evidence
                        if len(entries) >= pool:
                            return entries
            return entries

        query = '"' + text.replace('"', '""') + '"' if syntax == "phrase" and text.strip() else text
        lexical = best(self._lexical(query, syntax, eligible)) if mode != "semantic" else {}
        semantic = (
            best(self._semantic(vector, eligible, pool))
            if mode != "keyword" and vector is not None
            else {}
        )
        candidates = []
        for key in lexical.keys() | semantic.keys():
            left, right = lexical.get(key), semantic.get(key)
            contributions = [entry for entry in (left, right) if entry is not None]
            _, score, match = min(contributions, key=lambda entry: entry[0])
            if mode == "smart":
                score = sum(1 / (self._settings.rrf_constant + entry[0]) for entry in contributions)
            candidates.append(
                (score, match, left[0] if left else None, right[0] if right else None)
            )
        candidates.sort(key=lambda candidate: (-candidate[0], candidate[1].record_id))
        hits = []
        for score, match, lexical_rank, semantic_rank in candidates[:limit]:
            group_id = self._groups.get(match.record_id) if self._groups is not None else None
            hits.append(
                SearchHit(
                    match.record_id,
                    group_id,
                    self._group_sizes[group_id] if group_id is not None else None,
                    score,
                    self._evidence(match, query),
                    lexical_rank,
                    semantic_rank,
                )
            )
        return SearchResults(
            tuple(hits),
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

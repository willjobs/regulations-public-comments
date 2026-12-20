"""Conservative representative-based repeated text detection."""

import hashlib
import random
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .schema import Comment, has_text, index_comments

DUPLICATE_VERSION = "minhash-jaccard-1"
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
_POLARITY = frozenset(
    "no not never neither nor none without cannot against oppose opposed support "
    "favor reject approve prohibit allow deny ban permit".split()
)
_PRIME = (1 << 61) - 1


@dataclass(frozen=True)
class DuplicateSettings:
    threshold: float = 0.85
    shingle_kind: Literal["word", "character"] = "word"
    shingle_size: int = 3
    min_words: int = 20
    bands: int = 16
    rows_per_band: int = 4
    seed: int = 42

    def __post_init__(self) -> None:
        if not 0 < self.threshold <= 1:
            raise ValueError("Jaccard threshold must be in (0, 1]")
        if self.shingle_kind not in ("word", "character"):
            raise ValueError("Unknown shingle kind")
        if min(self.shingle_size, self.min_words, self.bands, self.rows_per_band) < 1:
            raise ValueError("Shingle, word and band sizes must be positive")


@dataclass(frozen=True)
class TextVariant:
    id: str
    representative_id: str
    record_ids: tuple[str, ...]


@dataclass(frozen=True)
class DuplicateGroup:
    id: str
    representative_id: str
    representative_text: str
    record_ids: tuple[str, ...]
    variant_ids: tuple[str, ...]
    size: int


@dataclass(frozen=True)
class DuplicateResult:
    groups: tuple[DuplicateGroup, ...]
    assignments: dict[str, str | None]
    variants: tuple[TextVariant, ...]
    ungrouped_ids: tuple[str, ...]
    settings: DuplicateSettings
    version: str = DUPLICATE_VERSION


def normalize_text(text: str) -> str:
    """Normalize canonical Unicode, case and whitespace while retaining punctuation."""
    return " ".join(unicodedata.normalize("NFC", text.casefold()).split())


def text_digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _polarity(words: list[str]) -> tuple[tuple[str, str, str], ...]:
    # Local context guards against moving a negation to a different clause.
    return tuple(
        (words[i - 1] if i else "", word, words[i + 1] if i + 1 < len(words) else "")
        for i, word in enumerate(words)
        if word in _POLARITY or word.replace("’", "'").endswith("n't")
    )


def _feature_set(text: str, words: list[str], settings: DuplicateSettings) -> set[str]:
    size = settings.shingle_size
    parts = text if settings.shingle_kind == "character" else words
    if isinstance(parts, str):
        shingles = (parts[i : i + size] for i in range(len(parts) - size + 1))
    else:
        shingles = (" ".join(parts[i : i + size]) for i in range(len(parts) - size + 1))
    return set(shingles)


def _band_keys(
    features: set[str], coefficients: list[tuple[int, int]], rows: int
) -> Iterable[tuple[int, tuple[int, ...]]]:
    hashes = [
        int.from_bytes(hashlib.blake2b(shingle.encode(), digest_size=8).digest(), "big") % _PRIME
        for shingle in features
    ]
    signature = [min((a * value + b) % _PRIME for value in hashes) for a, b in coefficients]
    for start in range(0, len(signature), rows):
        yield start, tuple(signature[start : start + rows])


def group_similar_comments(
    comments: Iterable[Comment], settings: DuplicateSettings = DuplicateSettings()
) -> DuplicateResult:
    """Group exact normalized matches and verified near-matches to fixed representatives."""
    records = index_comments(comments)
    exact: dict[str, list[str]] = defaultdict(list)
    originals: dict[str, list[str]] = defaultdict(list)
    for record in records.values():
        if has_text(record) and record.text is not None:
            exact[normalize_text(record.text)].append(record.id)
            originals[record.text].append(record.id)

    variants = {
        "v-" + text_digest(text): TextVariant("v-" + text_digest(text), ids[0], tuple(ids))
        for text, ids in originals.items()
    }
    rng = random.Random(settings.seed)
    coefficients = [
        (rng.randrange(1, _PRIME), rng.randrange(_PRIME))
        for _ in range(settings.bands * settings.rows_per_band)
    ]
    buckets: dict[tuple[int, tuple[int, ...]], list[int]] = defaultdict(list)
    groups: list[list[str]] = []
    representatives: dict[int, tuple[set[str], tuple[tuple[str, str, str], ...]]] = {}
    representative_ids = []

    def original_frequency(record_id: str) -> tuple[int, str]:
        text = records[record_id].text
        assert text is not None
        return -len(originals[text]), record_id

    for normalized, ids in sorted(
        exact.items(),
        key=lambda item: (*original_frequency(min(item[1], key=original_frequency)), item[0]),
    ):
        words = _WORD.findall(normalized)
        features = (
            _feature_set(normalized, words, settings) if len(words) >= settings.min_words else set()
        )
        polarity = _polarity(words)
        keys = list(_band_keys(features, coefficients, settings.rows_per_band)) if features else []
        candidates = {index for key in keys for index in buckets.get(key, ())}
        for index in sorted(candidates):
            earlier, earlier_polarity = representatives[index]
            if (
                polarity == earlier_polarity
                and len(features & earlier) / len(features | earlier) >= settings.threshold
            ):
                groups[index].extend(ids)
                break
        else:
            index = len(groups)
            groups.append(ids.copy())
            representative_ids.append((min(ids, key=original_frequency), normalized))
            if features:
                representatives[index] = (features, polarity)
                for key in keys:
                    buckets[key].append(index)

    result = []
    assignments: dict[str, str | None] = dict.fromkeys(records)
    for ids, (representative, normalized) in zip(groups, representative_ids, strict=True):
        if len(ids) < 2:
            continue
        text = records[representative].text
        assert text is not None
        group_id = "g-" + text_digest(normalized)
        member_variant_ids = {
            "v-" + text_digest(member_text)
            for record_id in ids
            if (member_text := records[record_id].text) is not None
        }
        result.append(
            DuplicateGroup(
                group_id,
                representative,
                text,
                tuple(sorted(ids)),
                tuple(sorted(member_variant_ids)),
                len(ids),
            )
        )
        for record_id in ids:
            assignments[record_id] = group_id
    return DuplicateResult(
        tuple(sorted(result, key=lambda group: (-group.size, group.id))),
        assignments,
        tuple(variants[key] for key in sorted(variants)),
        tuple(record_id for record_id, group in assignments.items() if group is None),
        settings,
    )


def message_ids(records: dict[str, Comment], duplicates: DuplicateResult | None) -> tuple[str, ...]:
    """Choose one text representative per group and each other text record."""
    if duplicates is None:
        return tuple(key for key, record in records.items() if has_text(record))
    if records.keys() != duplicates.assignments.keys():
        raise ValueError("Duplicate assignments must cover the same comment IDs")
    representatives = {group.representative_id for group in duplicates.groups}
    return tuple(
        key
        for key, record in records.items()
        if has_text(record) and (duplicates.assignments[key] is None or key in representatives)
    )

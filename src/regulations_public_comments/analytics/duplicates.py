"""Conservative representative-based repeated text detection."""

import hashlib
import json
import random
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Generator, Iterable
from dataclasses import dataclass
from typing import Literal

from .schema import Comment, has_text, index_comments

DUPLICATE_VERSION = "minhash-jaccard-2"
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
_POLARITY = frozenset(
    "no not never neither nor none without cannot against oppose opposed support "
    "opposes supports opposing supporting favor favors reject rejects approve approves "
    "prohibit prohibits allow allows deny denies ban bans permit permits object objects "
    "endorse endorses exempt exempts except require requires mandatory optional "
    "increase increases decrease decreases above below least most unless".split()
)
_NUMBER = r"(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:e[+−-]?\d+)?"
_UNIT = (
    r"(?:ppb|ppm|mg|kg|g|µg|μg|mcg|ml|l|km|cm|mm|mi|ft|m|s|acres?|"
    r"mw|kw|gw|mwh|kwh|days?|weeks?|months?|years?|hours?|minutes?|"
    r"percent|percentage|dollars?|euros?|pounds?|million|billion|trillion)"
)
_POWERED_UNIT = rf"{_UNIT}(?:[²³]|\^?[23])?\b"
_QUANTITY = re.compile(
    rf"(?:[<>≤≥=~≈]=?\s*)?(?:[+−±-]\s*)?(?:[$€£]\s*)?{_NUMBER}"
    rf"(?:\s*[-–—−/]\s*{_NUMBER})?"
    rf"(?:\s*[%‰°]|\s*{_POWERED_UNIT}(?:\s*(?:/|\bper\b)\s*{_POWERED_UNIT})?)?",
    re.IGNORECASE,
)
_MEGAWATT = re.compile(r"(?<![A-Za-z])MW(?:h)?\b")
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


def _polarity(text: str) -> tuple[tuple[str, ...], ...]:
    # Keep the neighboring words within a clause. A signature after a period
    # does not change the context of a stance marker.
    markers = []
    for clause in re.split(r"[.!?;]+", text):
        words = _WORD.findall(clause)
        for i, word in enumerate(words):
            if word in _POLARITY or word.replace("’", "'").endswith("n't"):
                markers.append(tuple(words[max(0, i - 2) : i + 3]))
    return tuple(markers)


def _quantities(text: str) -> tuple[str, ...]:
    # Keep punctuation and units that word shingles discard, including decimal points,
    # range separators, comparison operators, currency, and signs.
    quantities = []
    for match in _QUANTITY.finditer(text):
        quantity = match[0]
        # MW and mW have different SI prefixes despite matching after case folding.
        normalized = _MEGAWATT.sub(lambda unit: unit[0].replace("MW", "megawatt"), quantity)
        normalized = normalized.casefold().replace("≤", "<=").replace("≥", ">=")
        quantities.append("".join(normalized.replace("−", "-").split()))
    return tuple(quantities)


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
    steps = _duplicate_steps(comments, settings)
    while True:
        try:
            next(steps)
        except StopIteration as complete:
            assert isinstance(complete.value, DuplicateResult)
            return complete.value


def _duplicate_steps(
    comments: Iterable[Comment], settings: DuplicateSettings
) -> Generator[str, None, DuplicateResult]:
    records = index_comments(comments)
    exact: dict[tuple[str, tuple[str, ...]], list[str]] = defaultdict(list)
    originals: dict[str, list[str]] = defaultdict(list)
    for record in records.values():
        if has_text(record) and record.text is not None:
            originals[record.text].append(record.id)
    for position, (original, ids) in enumerate(originals.items(), 1):
        exact[normalize_text(original), _quantities(original)].extend(ids)
        if position % 256 == 0:
            yield "duplicate_text"

    variants = {}
    variant_ids = {}
    for original, ids in originals.items():
        variant_id = "v-" + text_digest(original)
        variants[variant_id] = TextVariant(variant_id, ids[0], tuple(ids))
        variant_ids[original] = variant_id
    quantity_counts = Counter(quantities for _, quantities in exact)
    rng = random.Random(settings.seed)
    coefficients = [
        (rng.randrange(1, _PRIME), rng.randrange(_PRIME))
        for _ in range(settings.bands * settings.rows_per_band)
    ]
    buckets: dict[
        tuple[tuple[str, ...], tuple[tuple[str, ...], ...], int, tuple[int, ...]], list[int]
    ] = defaultdict(list)
    groups: list[list[str]] = []
    representatives: dict[int, set[str]] = {}
    representative_ids = []

    def original_frequency(record_id: str) -> tuple[int, str]:
        text = records[record_id].text
        assert text is not None
        return -len(originals[text]), record_id

    ordered = sorted(
        exact.items(),
        key=lambda item: (*original_frequency(min(item[1], key=original_frequency)), item[0]),
    )
    for position, ((normalized, quantities), ids) in enumerate(ordered, 1):
        features: set[str] = set()
        # A quantity signature seen in only one normalized text cannot match
        # any other candidate, so it needs neither shingles nor a MinHash.
        if quantity_counts[quantities] > 1:
            words = _WORD.findall(normalized)
            if len(words) >= settings.min_words:
                features = _feature_set(normalized, words, settings)
        polarity = _polarity(normalized) if features else ()
        keys = (
            [
                (quantities, polarity, band, signature)
                for band, signature in _band_keys(features, coefficients, settings.rows_per_band)
            ]
            if features
            else []
        )
        candidates = {index for key in keys for index in buckets.get(key, ())}
        for index in sorted(candidates):
            earlier = representatives[index]
            overlap = len(features & earlier)
            if overlap / (len(features) + len(earlier) - overlap) >= settings.threshold:
                groups[index].extend(ids)
                break
        else:
            index = len(groups)
            groups.append(ids.copy())
            representative_ids.append((min(ids, key=original_frequency), normalized, quantities))
            if features:
                representatives[index] = features
                for key in keys:
                    buckets[key].append(index)
        if position % 128 == 0:
            yield "duplicate_signatures"

    result = []
    assignments: dict[str, str | None] = dict.fromkeys(records)
    for ids, (representative, normalized, quantities) in zip(
        groups, representative_ids, strict=True
    ):
        if len(ids) < 2:
            continue
        text = records[representative].text
        assert text is not None
        fingerprint = json.dumps((normalized, quantities), ensure_ascii=False)
        group_id = "g-" + text_digest(fingerprint)
        member_variant_ids = {
            variant_ids[member_text]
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


def validate_duplicates(
    records: dict[str, Comment], duplicates: DuplicateResult, *, allow_subset: bool = False
) -> None:
    """Ensure a result describes the supplied original texts and comment IDs."""
    if allow_subset:
        mismatched_ids = not records.keys() <= duplicates.assignments.keys()
    else:
        mismatched_ids = records.keys() != duplicates.assignments.keys()
    if mismatched_ids:
        raise ValueError("Duplicate assignments must cover the same comment IDs")

    expected = {
        record_id: variant.id
        for variant in duplicates.variants
        for record_id in variant.record_ids
        if record_id in records
    }
    observed: dict[str, str] = {}
    variant_ids: dict[str, str] = {}
    for record in records.values():
        if record.text is None or not has_text(record):
            continue
        if record.text not in variant_ids:
            variant_ids[record.text] = "v-" + text_digest(record.text)
        observed[record.id] = variant_ids[record.text]
    if expected != observed:
        raise ValueError("Duplicate assignments must describe the same original text variants")

"""Passage embeddings, supplied vectors, and optional local MiniLM inference."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable, Iterable, MutableMapping, Sequence
from dataclasses import asdict, dataclass, replace
from importlib import import_module
from numbers import Integral
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from .duplicates import TextVariant, text_digest
from .schema import Comment, has_text, index_comments

if TYPE_CHECKING:
    from numpy import float32
    from numpy.typing import ArrayLike, NDArray

MINILM_REPOSITORY = "Xenova/all-MiniLM-L6-v2"
MINILM_REVISION = "751bff37182d3f1213fa05d7196b954e230abad9"
MINILM_ARTIFACT = "onnx/model_quantized.onnx"
_MINILM_CHECKSUMS = {
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
    MINILM_ARTIFACT: "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
}


def _default_minilm_directory() -> Path:
    return Path.home() / ".cache" / "regulations-public-comments" / "minilm" / MINILM_REVISION


def _matches_model_checksum(path: Path, expected: str) -> bool:
    with path.open("rb") as artifact:
        return hashlib.file_digest(artifact, "sha256").hexdigest() == expected


@dataclass(frozen=True)
class EmbeddingModel:
    name: str
    revision: str
    dimensions: int
    tokenizer: str | None = None
    artifact: str | None = None
    pooling: str = "mean"
    normalization: str = "l2"


MINILM = EmbeddingModel(
    MINILM_REPOSITORY,
    MINILM_REVISION,
    384,
    tokenizer=f"tokenizer.json@{MINILM_REVISION}",
    artifact=MINILM_ARTIFACT,
)


@dataclass(frozen=True)
class ChunkSettings:
    max_tokens: int = 256
    overlap: int = 32

    def __post_init__(self) -> None:
        if self.max_tokens < 3 or not 0 <= self.overlap < self.max_tokens - 2:
            raise ValueError("Overlap must leave room for new content and two special tokens")


@dataclass(frozen=True)
class Passage:
    variant_id: str
    start: int
    end: int

    @property
    def id(self) -> str:
        return f"{self.variant_id}:{self.start}:{self.end}"


@dataclass(frozen=True)
class Token:
    id: int
    start: int
    end: int


class EmbeddingProvider(Protocol):
    model: EmbeddingModel
    max_tokens: int

    def tokenize(self, text: str) -> Sequence[Token]: ...

    def encode(self, token_ids: Sequence[Sequence[int]]) -> "ArrayLike": ...


class AnalysisCancelled(RuntimeError):
    """The caller cancelled an embedding or clustering job."""


@dataclass
class Embeddings:
    """Row-aligned unit vectors. Use the manifest to transfer matrices separately."""

    model: EmbeddingModel
    settings: ChunkSettings | None
    variants: tuple[TextVariant, ...]
    passages: tuple[Passage, ...]
    passage_vectors: "NDArray[float32]"
    document_variant_ids: tuple[str, ...]
    document_vectors: "NDArray[float32]"
    indexed_record_ids: tuple[str, ...]
    missing_record_ids: tuple[str, ...]

    def manifest(self) -> dict[str, object]:
        """Describe row order, coverage, offsets, dimensions and settings without arrays."""
        return {
            "version": "passages-1",
            "model": asdict(self.model),
            "settings": asdict(self.settings) if self.settings else None,
            "variants": [asdict(variant) for variant in self.variants],
            "passages": [{**asdict(passage), "id": passage.id} for passage in self.passages],
            "passage_shape": list(self.passage_vectors.shape),
            "document_variant_ids": self.document_variant_ids,
            "document_shape": list(self.document_vectors.shape),
            "indexed_record_ids": self.indexed_record_ids,
            "missing_record_ids": self.missing_record_ids,
        }

    def vectors_by_record(self) -> dict[str, "NDArray[float32]"]:
        """Map every covered source ID to the corresponding document vector."""
        by_variant = dict(zip(self.document_variant_ids, self.document_vectors, strict=True))
        return {
            record_id: by_variant[variant.id]
            for variant in self.variants
            if variant.id in by_variant
            for record_id in variant.record_ids
        }


def _unit_rows(matrix: "ArrayLike", *, dimensions: int | None = None) -> "NDArray[float32]":
    import numpy as np

    rows = np.asarray(matrix, dtype=np.float32)
    if (
        rows.ndim != 2
        or rows.shape[1] == 0
        or (dimensions is not None and rows.shape[1] != dimensions)
        or not np.isfinite(rows).all()
    ):
        raise ValueError("Expected a finite matrix with the declared vector width")
    # Scale before taking norms to avoid float32 overflows and subnormal underflow.
    scale = np.max(np.abs(rows), axis=1, keepdims=True)
    if np.any(scale == 0):
        raise ValueError("Embedding rows must be nonzero")
    scaled = rows / scale
    return np.asarray(scaled / np.linalg.norm(scaled, axis=1, keepdims=True), dtype=np.float32)


def text_variants(comments: Iterable[Comment]) -> tuple[TextVariant, ...]:
    """Identify exact original strings so index rows can be shared across duplicate records."""
    originals: dict[str, list[str]] = defaultdict(list)
    for comment in index_comments(comments).values():
        if has_text(comment) and comment.text is not None:
            originals[comment.text].append(comment.id)
    return tuple(
        sorted(
            (
                TextVariant("v-" + text_digest(text), ids[0], tuple(ids))
                for text, ids in originals.items()
            ),
            key=lambda variant: variant.id,
        )
    )


def make_embeddings(
    comments: Iterable[Comment],
    passages: Sequence[Passage],
    vectors: "ArrayLike",
    model: EmbeddingModel,
    *,
    settings: ChunkSettings | None = None,
) -> Embeddings:
    """Validate supplied passage rows and derive normalized mean document vectors."""
    import numpy as np

    records = index_comments(comments)
    variants = text_variants(records.values())
    by_id = {variant.id: variant for variant in variants}
    if model.dimensions < 1 or model.normalization != "l2":
        raise ValueError("Embedding model must declare positive dimensions and L2 normalization")
    raw = np.asarray(vectors, dtype=np.float32)
    if raw.shape == (0,) and not passages:
        raw = raw.reshape((0, model.dimensions))
    rows = _unit_rows(raw, dimensions=model.dimensions)
    if len(rows) != len(passages):
        raise ValueError("Expected one vector per passage")
    validated: list[Passage] = []
    for passage in passages:
        if passage.variant_id not in by_id:
            raise ValueError(f"Unknown passage variant: {passage.variant_id!r}")
        comment = records[by_id[passage.variant_id].representative_id]
        assert comment.text is not None
        if (
            not isinstance(passage.start, Integral)
            or isinstance(passage.start, bool)
            or not isinstance(passage.end, Integral)
            or isinstance(passage.end, bool)
            or not 0 <= passage.start < passage.end <= len(comment.text)
        ):
            raise ValueError(f"Invalid passage offsets: {passage.id!r}")
        validated.append(replace(passage, start=int(passage.start), end=int(passage.end)))

    if len({passage.id for passage in validated}) != len(validated):
        raise ValueError("Duplicate passage offsets")
    order = sorted(
        range(len(validated)),
        key=lambda i: (validated[i].variant_id, validated[i].start, validated[i].end),
    )
    ordered = tuple(validated[i] for i in order)
    rows = rows[order]
    by_variant: dict[str, list[int]] = defaultdict(list)
    for i, passage in enumerate(ordered):
        by_variant[passage.variant_id].append(i)

    covered: list[str] = []
    missing: list[str] = []
    for variant in variants:
        (covered if variant.id in by_variant else missing).extend(variant.record_ids)
    # Opposing passage vectors can cancel. The first passage is a deterministic fallback.
    means = []
    for indices in by_variant.values():
        mean = rows[indices].mean(axis=0)
        means.append(mean if np.linalg.norm(mean) > 1e-7 else rows[indices[0]])
    documents = _unit_rows(np.asarray(means).reshape((-1, model.dimensions)))
    rows.setflags(write=False)
    documents.setflags(write=False)
    return Embeddings(
        model,
        settings,
        variants,
        ordered,
        rows,
        tuple(by_variant),
        documents,
        tuple(sorted(covered)),
        tuple(sorted(missing)),
    )


def embed_comments(
    comments: Iterable[Comment],
    provider: EmbeddingProvider,
    *,
    settings: ChunkSettings = ChunkSettings(),
    batch_size: int = 16,
    cache: MutableMapping[str, "ArrayLike"] | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> Embeddings:
    """Embed exact variants in bounded batches with optional passage caching."""
    import numpy as np

    records = index_comments(comments)
    variants = text_variants(records.values())
    if batch_size < 1 or settings.max_tokens > provider.max_tokens:
        raise ValueError("Invalid batch size or token limit for this provider")
    model_key = json.dumps([asdict(provider.model), asdict(settings), "passages-1"], sort_keys=True)
    passages: list[Passage] = []
    vectors: list[ArrayLike] = []
    content_limit = settings.max_tokens - 2

    def check_cancelled() -> None:
        if cancelled is not None and cancelled():
            raise AnalysisCancelled("Embedding cancelled")

    pending: list[tuple[int, str, list[int]]] = []
    complete = reported = 0

    def report() -> None:
        nonlocal reported
        if progress is not None and complete > reported:
            progress(complete, len(variants))
            reported = complete

    def flush() -> None:
        if not pending:
            return
        check_cancelled()
        batch = _unit_rows(
            provider.encode([ids for _, _, ids in pending]),
            dimensions=provider.model.dimensions,
        )
        if len(batch) != len(pending):
            raise ValueError("Provider returned the wrong number of vectors")
        for (index, key, _), vector in zip(pending, batch, strict=True):
            vectors[index] = vector
            if cache is not None:
                cache[key] = vector
        pending.clear()
        report()

    for variant in variants:
        check_cancelled()
        text = records[variant.representative_id].text
        assert text is not None
        tokens = provider.tokenize(text)
        for start in range(0, len(tokens), content_limit - settings.overlap):
            window = tokens[start : start + content_limit]
            passage = Passage(variant.id, window[0].start, window[-1].end)
            key = text_digest(f"{model_key}:{passage.id}:{start}")
            passages.append(passage)
            if cache is not None and key in cache:
                vectors.append(cache[key])
            else:
                pending.append((len(vectors), key, [token.id for token in window]))
                vectors.append([])
                if len(pending) == batch_size:
                    flush()
            if start + content_limit >= len(tokens):
                break
        complete += 1
        if not pending:
            report()
    flush()
    report()
    check_cancelled()
    return make_embeddings(
        records.values(), passages, np.asarray(vectors), provider.model, settings=settings
    )


class MiniLMProvider:
    """Load the pinned quantized MiniLM model and tokenizer from a local artifact directory."""

    model = MINILM
    max_tokens = 256

    def __init__(self, model_dir: str | PathLike[str] | None = None, *, threads: int = 1) -> None:
        if threads < 1:
            raise ValueError("Inference thread count must be positive")
        try:
            runtime = import_module("onnxruntime")
            tokenizers = import_module("tokenizers")
        except ImportError as exc:
            raise ImportError("Install regulations-public-comments[inference] for MiniLM") from exc
        model_path = _default_minilm_directory() if model_dir is None else Path(model_dir)
        for filename, expected in _MINILM_CHECKSUMS.items():
            try:
                matches = _matches_model_checksum(model_path / filename, expected)
            except FileNotFoundError as exc:
                if model_dir is not None:
                    raise
                raise FileNotFoundError(
                    "MiniLM files are missing. Run "
                    "python -m regulations_public_comments.analytics.setup_model"
                ) from exc
            if not matches:
                raise ValueError(f"Unexpected MiniLM artifact checksum: {filename}")
        self._tokenizer = tokenizers.Tokenizer.from_file(str(model_path / "tokenizer.json"))
        self._tokenizer.no_truncation()
        self._tokenizer.no_padding()
        self._cls = self._tokenizer.token_to_id("[CLS]")
        self._sep = self._tokenizer.token_to_id("[SEP]")
        self._pad = self._tokenizer.token_to_id("[PAD]")
        options = runtime.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self._session = runtime.InferenceSession(
            str(model_path / MINILM_ARTIFACT), options, providers=["CPUExecutionProvider"]
        )

    def tokenize(self, text: str) -> tuple[Token, ...]:
        encoded = self._tokenizer.encode(text, add_special_tokens=False)
        return tuple(
            Token(token, start, end)
            for token, (start, end) in zip(encoded.ids, encoded.offsets, strict=True)
        )

    def encode(self, token_ids: Sequence[Sequence[int]]) -> "NDArray[float32]":
        import numpy as np

        if not token_ids:
            return np.empty((0, self.model.dimensions), dtype=np.float32)
        width = max(map(len, token_ids)) + 2
        if width > self.max_tokens:
            raise ValueError("MiniLM supports at most 256 tokens including special tokens")
        inputs = np.full((len(token_ids), width), self._pad, dtype=np.int64)
        mask = np.zeros_like(inputs)
        for row, ids in enumerate(token_ids):
            inputs[row, : len(ids) + 2] = [self._cls, *ids, self._sep]
            mask[row, : len(ids) + 2] = 1
        output = self._session.run(
            ["last_hidden_state"],
            {"input_ids": inputs, "attention_mask": mask, "token_type_ids": np.zeros_like(inputs)},
        )[0]
        pooled = (output * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
        return _unit_rows(pooled, dimensions=self.model.dimensions)

    def embed_query(self, text: str) -> "NDArray[float32]":
        """Embed a query using the same passage preprocessing as comments."""
        if not text.strip():
            raise ValueError("Query must contain text")
        result = embed_comments([Comment("query", text)], self)
        if not result.indexed_record_ids:
            raise ValueError("Query has no model tokens")
        import numpy as np

        return np.asarray(result.document_vectors[0], dtype=np.float32)

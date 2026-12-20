"""Repeatable 2D projection of distinct document vectors."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING, Literal, Protocol

from .embeddings import _unit_rows

if TYPE_CHECKING:
    from numpy import float32
    from numpy.typing import ArrayLike, NDArray


@dataclass(frozen=True)
class ProjectionSettings:
    method: Literal["umap", "pca"] = "umap"
    neighbors: int = 15
    min_dist: float = 0.1
    seed: int = 42

    def __post_init__(self) -> None:
        if self.method not in ("umap", "pca") or self.neighbors < 2 or not 0 <= self.min_dist <= 1:
            raise ValueError("Invalid projection settings")


@dataclass(frozen=True)
class Point:
    record_id: str
    x: float
    y: float


@dataclass(frozen=True)
class ProjectionResult:
    points: tuple[Point, ...]
    method: str
    settings: ProjectionSettings
    fallback_reason: str | None = None
    version: str = "projection-1"


class ProjectionProvider(Protocol):
    name: str

    def project(self, vectors: "NDArray[float32]", settings: ProjectionSettings) -> "ArrayLike": ...


def _pca(rows: "NDArray[float32]") -> "NDArray[float32]":
    import numpy as np

    centered = rows - rows.mean(axis=0)
    _, _, basis = np.linalg.svd(centered, full_matrices=False)
    axes = basis[:2].copy()
    pivot = np.argmax(np.abs(axes), axis=1)
    axes *= np.where(axes[np.arange(len(axes)), pivot] < 0, -1, 1)[:, None]
    projected = centered @ axes.T
    return np.pad(projected, ((0, 0), (0, 2 - projected.shape[1])))


def project_embeddings(
    vectors: Mapping[str, "ArrayLike"],
    *,
    record_ids: Sequence[str] | None = None,
    settings: ProjectionSettings = ProjectionSettings(),
    provider: ProjectionProvider | None = None,
) -> ProjectionResult:
    """Project selected IDs in stable order with explicit reporting of PCA fallback."""
    import numpy as np

    ids = tuple(sorted(vectors if record_ids is None else record_ids))
    if len(ids) != len(set(ids)) or any(key not in vectors for key in ids):
        raise ValueError("Projection IDs must be unique and covered by the vectors")
    if not ids:
        return ProjectionResult((), "none", settings)
    rows = _unit_rows(np.asarray([vectors[key] for key in ids], dtype=np.float32))
    reason = None
    if settings.method == "pca":
        points, method = _pca(rows), "pca"
    elif len(ids) < 4:
        reason = "UMAP requires at least four points in this implementation"
        points, method = _pca(rows), "pca"
    elif provider is not None:
        points, method = np.asarray(provider.project(rows, settings)), provider.name
    else:
        try:
            umap = import_module("umap")
        except ImportError:
            reason = "Native UMAP is unavailable. Install the projection extra."
            points, method = _pca(rows), "pca"
        else:
            points = umap.UMAP(
                n_components=2,
                n_neighbors=min(settings.neighbors, len(ids) - 1),
                min_dist=settings.min_dist,
                metric="cosine",
                random_state=settings.seed,
                init="random",
                n_jobs=1,
            ).fit_transform(rows)
            method = "umap"
    if points.shape != (len(ids), 2) or not np.isfinite(points).all():
        raise ValueError("Projection must return one finite coordinate pair per input")
    return ProjectionResult(
        tuple(Point(key, float(x), float(y)) for key, (x, y) in zip(ids, points, strict=True)),
        method,
        settings,
        reason,
    )

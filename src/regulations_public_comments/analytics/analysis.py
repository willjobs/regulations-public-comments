"""Optional orchestration and a JSON-ready Phase 1 analysis result."""

from collections.abc import Generator
from dataclasses import asdict, dataclass
from hashlib import sha256

from .duplicates import DuplicateResult, DuplicateSettings, _duplicate_steps
from .embeddings import Embeddings, text_variants
from .projection import ProjectionProvider, ProjectionResult, ProjectionSettings, project_embeddings
from .schema import SCHEMA_VERSION, CollectionSummary, Dataset, _canonical_json
from .statistics import Breakdown, Counts, StatisticsIndex
from .topics import TopicResult, TopicSettings, cluster_topics


@dataclass(frozen=True)
class AnalysisResult:
    dataset_id: str
    duplicates: DuplicateResult
    counts: Counts
    posted_timeline: Breakdown
    received_timeline: Breakdown
    embeddings: dict[str, object] | None
    topics: TopicResult | None
    projection: ProjectionResult | None
    schema_version: str = SCHEMA_VERSION
    collection: CollectionSummary | None = None
    dataset_fingerprint: str | None = None
    analysis_fingerprint: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Export JSON-compatible metadata. Transfer embedding matrices separately."""
        result = asdict(self)
        result["repeated_share"] = self.counts.repeated_share
        return result


def _analysis_fingerprint(
    source: str,
    duplicates: DuplicateResult,
    topics: TopicResult | None,
    projection: ProjectionResult | None,
    embeddings: Embeddings | None,
    manifest: dict[str, object] | None,
) -> str:
    digest = sha256(
        _canonical_json(
            [
                source,
                duplicates.version,
                asdict(duplicates.settings),
                [topics.version, asdict(topics.settings)] if topics else None,
                [projection.version, projection.method, asdict(projection.settings)]
                if projection
                else None,
                manifest,
            ]
        )
    )
    if embeddings is not None:
        for matrix in (embeddings.passage_vectors, embeddings.document_vectors):
            rows = matrix.astype("<f4", order="C", copy=False)
            if rows.size:
                digest.update(memoryview(rows).cast("B"))
    if topics is not None:
        digest.update(_canonical_json([asdict(topic) for topic in topics.topics]))
    if projection is not None:
        digest.update(_canonical_json(projection.fallback_reason))
        digest.update(
            _canonical_json([(point.record_id, point.x, point.y) for point in projection.points])
        )
    return f"analysis-1:{digest.hexdigest()}"


def analyze_dataset(
    dataset: Dataset,
    *,
    embeddings: Embeddings | None = None,
    duplicate_settings: DuplicateSettings = DuplicateSettings(),
    topic_settings: TopicSettings = TopicSettings(),
    projection_settings: ProjectionSettings = ProjectionSettings(),
    projection_provider: ProjectionProvider | None = None,
) -> AnalysisResult:
    """Analyze one dataset with optional precomputed embeddings."""
    steps = _analysis_steps(
        dataset,
        embeddings,
        duplicate_settings,
        topic_settings,
        projection_settings,
        projection_provider,
    )
    while True:
        try:
            next(steps)
        except StopIteration as complete:
            result, _ = complete.value
            assert isinstance(result, AnalysisResult)
            return result


def _analysis_steps(
    dataset: Dataset,
    embeddings: Embeddings | None,
    duplicate_settings: DuplicateSettings,
    topic_settings: TopicSettings,
    projection_settings: ProjectionSettings,
    projection_provider: ProjectionProvider | None = None,
) -> Generator[str, None, tuple[AnalysisResult, StatisticsIndex]]:
    comments = dataset.comments
    if embeddings is not None and embeddings.variants != text_variants(comments):
        raise ValueError("Analysis embeddings must describe the same original text variants")
    duplicates = yield from _duplicate_steps(comments, duplicate_settings)
    yield "duplicates"
    topics = projection = None
    manifest = None
    if embeddings is not None:
        vectors = embeddings.vectors_by_record()
        topics = cluster_topics(comments, vectors, duplicates=duplicates, settings=topic_settings)
        yield "topics"
        projection = project_embeddings(
            vectors,
            record_ids=topics.fitted_ids,
            settings=projection_settings,
            provider=projection_provider,
        )
        yield "projection"
        manifest = embeddings.manifest()
    statistics = StatisticsIndex(
        comments, duplicates=duplicates, topics=topics.assignments if topics else None
    )
    source_fingerprint = dataset.fingerprint()
    result = AnalysisResult(
        dataset.id,
        duplicates,
        statistics.summarize(),
        statistics.timeline(),
        statistics.timeline(date_field="received_at"),
        manifest,
        topics,
        projection,
        collection=dataset.summary(),
        dataset_fingerprint=source_fingerprint,
        analysis_fingerprint=_analysis_fingerprint(
            source_fingerprint, duplicates, topics, projection, embeddings, manifest
        ),
    )
    return result, statistics

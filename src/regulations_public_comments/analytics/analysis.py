"""Optional orchestration and a JSON-ready Phase 1 analysis result."""

from dataclasses import asdict, dataclass

from .duplicates import DuplicateResult, DuplicateSettings, group_similar_comments
from .embeddings import Embeddings, text_variants
from .projection import ProjectionProvider, ProjectionResult, ProjectionSettings, project_embeddings
from .schema import SCHEMA_VERSION, Dataset
from .statistics import Breakdown, Counts, compute_submission_timeline, summarize_comments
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

    def to_dict(self) -> dict[str, object]:
        """Export JSON-compatible metadata. Transfer embedding matrices separately."""
        result = asdict(self)
        result["repeated_share"] = self.counts.repeated_share
        return result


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
    comments = dataset.comments
    duplicates = group_similar_comments(comments, duplicate_settings)
    topics = projection = None
    manifest = None
    if embeddings is not None:
        if embeddings.variants != text_variants(comments):
            raise ValueError("Analysis embeddings must describe the same original text variants")
        vectors = embeddings.vectors_by_record()
        topics = cluster_topics(comments, vectors, duplicates=duplicates, settings=topic_settings)
        projection = project_embeddings(
            vectors,
            record_ids=topics.fitted_ids,
            settings=projection_settings,
            provider=projection_provider,
        )
        manifest = embeddings.manifest()
    return AnalysisResult(
        dataset.id,
        duplicates,
        summarize_comments(comments, duplicates=duplicates),
        compute_submission_timeline(comments, duplicates=duplicates),
        compute_submission_timeline(comments, duplicates=duplicates, date_field="received_at"),
        manifest,
        topics,
        projection,
    )

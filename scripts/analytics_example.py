"""Run a native workflow using the shared synthetic Phase 1 boundary fixture."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from regulations_public_comments.analytics import (
    Comment,
    Dataset,
    EmbeddingModel,
    Passage,
    ProjectionSettings,
    Selection,
    Source,
    TopicSettings,
    analyze_dataset,
    build_search_index,
    make_embeddings,
)

FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "analytics" / "synthetic.json"


def run(fixture):
    source = fixture["dataset"]
    dataset = Dataset(
        **{
            **source,
            "docket": Source(**source["docket"]) if source["docket"] else None,
            "documents": tuple(Source(**item) for item in source["documents"]),
            "comments": tuple(Comment(**item) for item in source["comments"]),
        }
    )
    rows = fixture["passage_rows"]
    embeddings = make_embeddings(
        dataset.comments,
        [Passage(**row["passage"]) for row in rows],
        [row["vector"] for row in rows],
        EmbeddingModel(**fixture["model"]),
    )
    analysis = analyze_dataset(
        dataset,
        embeddings=embeddings,
        topic_settings=TopicSettings(**fixture["settings"]["topics"]),
        projection_settings=ProjectionSettings(**fixture["settings"]["projection"]),
    )
    with build_search_index(
        dataset.comments,
        embeddings=embeddings,
        duplicates=analysis.duplicates,
        topics=analysis.topics.assignments,
    ) as search:
        result = search.query(
            '"wetland buffers" OR salmon',
            syntax="fts",
            vector=[1, 0, 0, 0],
            selection=Selection(document_ids=("SYN-DOC-1",)),
            limit=4,
        )
    return {"analysis": analysis.to_dict(), "search": asdict(result)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", nargs="?", default=FIXTURE, type=Path)
    options = parser.parse_args()
    print(json.dumps(run(json.loads(options.fixture.read_text())), allow_nan=False, indent=2))

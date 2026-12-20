"""Assert parity between native and Pyodide workflows and optional model runs."""

import argparse
import json
from pathlib import Path

import numpy as np

from regulations_public_comments.analytics import (
    ChunkSettings,
    Comment,
    MiniLMProvider,
    embed_comments,
)

FIXTURE = Path(__file__).resolve().parents[2] / "examples" / "analytics" / "synthetic.json"


def compare(native, browser, model_dir):
    workflow = browser["analytics"]["workflow"]
    for key in (
        "collection",
        "dataset_fingerprint",
        "counts",
        "duplicates",
        "topics",
        "embeddings",
        "posted_timeline",
        "received_timeline",
    ):
        assert native["analysis"][key] == workflow["analysis"][key], key
    native_points = native["analysis"]["projection"]["points"]
    browser_points = workflow["analysis"]["projection"]["points"]
    point_ids = [point["record_id"] for point in native_points]
    assert point_ids == [point["record_id"] for point in browser_points]
    assert point_ids == [point["record_id"] for point in browser["umap"]["points"]]
    np.testing.assert_allclose(
        [[point["x"], point["y"]] for point in native_points],
        [[point["x"], point["y"]] for point in browser_points],
        atol=1e-4,
    )
    expected, observed = native["search"], workflow["search"]
    assert {k: v for k, v in expected.items() if k != "hits"} == {
        k: v for k, v in observed.items() if k != "hits"
    }
    for left, right in zip(expected["hits"], observed["hits"], strict=True):
        assert {k: v for k, v in left.items() if k != "score"} == {
            k: v for k, v in right.items() if k != "score"
        }
        np.testing.assert_allclose(left["score"], right["score"], atol=1e-6)

    cosines = []
    if model_dir is not None:
        provider = MiniLMProvider(model_dir)
        texts = json.loads(FIXTURE.read_text())["inference_texts"]
        for text, observed in zip(texts, browser["inference"]["evaluations"], strict=True):
            # Match the browser spike's per-window inference batch.
            expected = embed_comments(
                [Comment("c", text)], provider, settings=ChunkSettings(), batch_size=1
            )
            assert len(provider.tokenize(text)) == observed["token_count"]
            assert len(expected.passages) == observed["passages"]
            actual = np.asarray(observed["vector"], dtype=np.float32)
            np.testing.assert_allclose(np.linalg.norm(actual), 1.0, atol=1e-5)
            cosine = float(expected.document_vectors[0] @ actual)
            assert cosine >= 0.995, cosine
            cosines.append(cosine)
    return {"analytics_parity": True, "inference_cosines": cosines}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("browser", type=Path)
    parser.add_argument("--model-dir", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            compare(
                json.loads(args.native.read_text()),
                json.loads(args.browser.read_text()),
                args.model_dir,
            ),
            indent=2,
        )
    )

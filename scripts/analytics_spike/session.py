"""Python side of the browser worker protocol."""

import hashlib
import json
from dataclasses import asdict

import numpy as np

from regulations_public_comments.analytics import (
    Comment,
    Dataset,
    DuplicateSettings,
    EmbeddingModel,
    Passage,
    ProjectionSettings,
    Selection,
    Source,
    TopicSettings,
    build_search_index,
    make_embeddings,
)
from regulations_public_comments.analytics.analysis import _analysis_steps
from regulations_public_comments.analytics.schema import _canonical_json


class BrowserSession:
    def __init__(self, payload, matrix):
        source = dict(payload["dataset"])
        source["docket"] = Source(**source["docket"]) if source.get("docket") else None
        source["documents"] = tuple(Source(**item) for item in source.get("documents", ()))
        source["comments"] = tuple(Comment(**record) for record in source.get("comments", ()))
        self.dataset = Dataset(**source)
        self.embeddings = None
        self.cache_key = None
        self.search_index = None
        self.statistics = None
        self.analysis = None

        spec = payload.get("embeddings")
        if spec is not None:
            model = EmbeddingModel(**spec["model"])
            passages = tuple(Passage(**item) for item in spec["passages"])
            # Pyodide copies the transferred bytes into WASM once without a JSON array.
            data = matrix.to_py()
            dataset_key = self.dataset.fingerprint()
            digest = hashlib.sha256(_canonical_json([dataset_key, spec]))
            digest.update(data)
            self.cache_key = "embedding-buffer-1:" + digest.hexdigest()
            if "cache_key" in payload and payload["cache_key"] != self.cache_key:
                raise ValueError("Cached embeddings do not match the dataset, model, or buffer")
            self.embeddings = make_embeddings(
                self.dataset.comments,
                passages,
                np.frombuffer(data, dtype="<f4").reshape(len(passages), model.dimensions),
                model,
            )
        elif "cache_key" in payload:
            raise ValueError("A cache key requires an embedding specification and buffer")

        settings = payload.get("settings", {})
        self.steps = _analysis_steps(
            self.dataset,
            self.embeddings,
            DuplicateSettings(**settings.get("duplicates", {})),
            TopicSettings(**settings.get("topics", {})),
            ProjectionSettings(**settings.get("projection", {})),
        )

    def advance(self):
        try:
            return next(self.steps)
        except StopIteration as finished:
            self.analysis, self.statistics = finished.value
            return ""

    def open_index(self):
        self.search_index = build_search_index(
            self.dataset.comments,
            embeddings=self.embeddings,
            duplicates=self.analysis.duplicates,
            topics=self.analysis.topics.assignments if self.analysis.topics else None,
        )
        summary = json.dumps(
            {
                "collection": asdict(self.analysis.collection),
                "dataset_fingerprint": self.analysis.dataset_fingerprint,
                "analysis_fingerprint": self.analysis.analysis_fingerprint,
                "cache_key": self.cache_key,
            },
            allow_nan=False,
        )
        self.analysis = None
        return summary

    def query(self, payload, vector):
        selection = Selection(**payload.pop("selection", {}))
        if vector is not None:
            vector = np.frombuffer(vector.to_py(), dtype="<f4")
        return json.dumps(
            asdict(self.search_index.query(selection=selection, vector=vector, **payload)),
            allow_nan=False,
        )

    def timeline(self, payload):
        selection = Selection(**payload.pop("selection", {}))
        payload.setdefault("sparse", True)
        return json.dumps(
            asdict(self.statistics.timeline(selection=selection, **payload)), allow_nan=False
        )

    def close(self):
        self.steps.close()
        if self.search_index is not None:
            self.search_index.close()

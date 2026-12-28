"""Browser-only boundary. The downloader and analytics wheel own data processing."""

import json
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import requests

from regulations_public_comments import CommentsDownloader
from regulations_public_comments._exports.csv import replace_csv
from regulations_public_comments._official_summary import official_summary
from regulations_public_comments.analytics import (
    MINILM,
    ChunkSettings,
    Comment,
    Passage,
    ProjectionSettings,
    SearchQueryError,
    Selection,
    StatisticsIndex,
    build_search_index,
    cluster_topics,
    group_similar_comments,
    make_embeddings,
    project_embeddings,
    text_variants,
)
from regulations_public_comments.analytics._topic_names import name_topics
from regulations_public_comments.analytics._words import standout_words

API = "https://api.regulations.gov/v4"


class DemoBudgetError(RuntimeError):
    pass


class BrowserTransport(requests.adapters.BaseAdapter):
    """Keep native preparation, pagination and errors, with redirect-safe fetch."""

    def __init__(self, budget):
        self.budget = budget

    def send(self, request, **kwargs):
        from pyodide.ffi import JsException, run_sync  # type: ignore[import-not-found]

        if self.budget is not None:
            if self.budget <= 0:
                raise DemoBudgetError
            self.budget -= 1
        try:
            payload = json.loads(
                run_sync(globals()["browser_fetch"](request.url, request.headers["X-Api-Key"]))
            )
        except JsException as error:
            raise requests.ConnectionError("Regulations.gov request failed") from error
        response = requests.Response()
        response.status_code = payload["status"]
        response.url = request.url
        response.request = request
        response.encoding = "utf-8"
        response.headers.update(payload["headers"])
        response._content = payload["body"].encode("utf-8")
        return response

    def close(self):
        pass


class BrowserDownloader(CommentsDownloader):
    def __init__(self, key, saved=(), budget=None):
        super().__init__(key, rate_limit_wait_seconds=0)
        self._session.mount("https://api.regulations.gov/", BrowserTransport(budget))
        self.saved = {row["commentId"]: row for row in saved}
        self.missing = 0
        self.reported = None

    def get_request_json(self, endpoint, *args, **kwargs):
        result = super().get_request_json(endpoint, *args, **kwargs)
        if endpoint == f"{API}/comments" and isinstance(result, dict):
            meta = result.get("meta", {})
            count = meta.get("totalElements") if isinstance(meta, dict) else None
            if isinstance(count, int) and count >= 0:
                self.reported = count
        return result

    def _fetch_detail(self, collection, item_id, *args, **kwargs):
        # Restart discovery from the official cursors. Already saved detail rows
        # do not need a second API request.
        if collection == "comments" and item_id in self.saved:
            return self.saved.pop(item_id)
        row = super()._fetch_detail(collection, item_id, *args, **kwargs)
        if collection == "comments" and not isinstance(row, dict):
            self.missing += 1
        return row


def status_code(error):
    while error is not None:
        response = getattr(error, "response", None)
        if response is not None:
            return response.status_code
        error = error.__cause__
    return None


def official_record(payload):
    source = payload["source"]
    with BrowserDownloader(payload["key"]) as downloader:
        result = downloader.get_request_json(f"{API}/{source['kind']}s/{source['id']}")
        attributes = result["data"]["attributes"]
        docket = attributes.get("docketId") or source["docket"]
        document = source["id"] if source["kind"] == "document" else None
        summary = official_summary(downloader.get_request_json, docket, document, attributes)
    return {
        **source,
        "title": attributes.get("title") or source["id"],
        "docket": docket,
        **({"officialSummary": summary} if summary else {}),
    }


def collection_freshness(payload):
    request = payload["request"]
    source = request["source"]
    key = payload["key"]
    downloaded = datetime.fromisoformat(request["startedAt"])
    with BrowserDownloader(key, budget=8 if key == "DEMO_KEY" else 100) as downloader:
        if request["scope"] == "document":
            documents = (downloader._get_document(source["id"]),)
        else:
            docket = source["docket"]
            documents = (
                downloader._resolve_docket_parent(document, docket)
                for page in downloader._docket_document_pages(docket)
                for document in page
            )
        counts = []
        latest = ""
        try:
            for document in documents:
                object_id, _ = downloader._document_context(document)
                response = downloader.get_request_json(
                    f"{API}/comments",
                    params={
                        "filter[commentOnId]": object_id,
                        "page[size]": 5,
                        "sort": "-lastModifiedDate",
                    },
                )
                count = response.get("meta", {}).get("totalElements")
                counts.append([document["id"], count if type(count) is int else None])
                for row in response["data"]:
                    modified = row.get("attributes", {}).get("lastModifiedDate")
                    if isinstance(modified, str):
                        latest = max(latest, modified)
                        try:
                            if datetime.fromisoformat(modified) > downloaded:
                                return {"counts": None, "latest": modified}
                        except (ValueError, TypeError):
                            pass
        except DemoBudgetError:
            return {"counts": None, "latest": latest}
    return {"counts": sorted(counts), "latest": latest}


class CollectionSession:
    def __init__(self, payload):
        self.request = payload["request"]
        self.downloader = BrowserDownloader(
            payload["key"], payload["saved"], budget=8 if payload["key"] == "DEMO_KEY" else None
        )
        source = self.request["source"]
        if self.request["scope"] == "document":
            self.iterator = self.downloader.iter_comments_by_document(source["id"])
        else:
            self.iterator = self.downloader.iter_comments_by_docket(source["docket"])

    def next(self):
        budget_exhausted = False
        try:
            row = next(self.iterator, None)
        except DemoBudgetError:
            row = None
            budget_exhausted = True
        return {
            "row": row,
            "previewLimitReached": budget_exhausted,
            "expected": self.downloader.reported if self.request["scope"] == "document" else None,
            "missing": self.downloader.missing,
            "unseen": len(self.downloader.saved),
        }

    def close(self):
        self.iterator.close()
        self.downloader.close()


class HeaderSession:
    """List comment headers for every document in scope, one API page per step.

    The downloader's paginator raises when a listing is incomplete, so a listing that
    reaches its end names every comment the API has for these documents.
    """

    def __init__(self, payload):
        self.downloader = BrowserDownloader(payload["key"])
        self.iterator = self._pages(payload["request"])

    def _pages(self, request):
        source = request["source"]
        seen = set()
        if request["scope"] == "document":
            document = self.downloader._get_document(source["id"])
            yield {"documents": 1, "unresolved": 0}
            yield from self._document(document, seen, 1)
            return
        docket = source["docket"]
        # List every document first, so that the cost is known before listing comments.
        documents = []
        for page in self.downloader._docket_document_pages(docket):
            documents.extend(page)
            yield {"found": len(documents)}
        unresolved = sum(not item["attributes"].get("objectId") for item in documents)
        yield {"documents": len(documents), "unresolved": unresolved}
        for index, resource in enumerate(documents, 1):
            document = self.downloader._resolve_docket_parent(resource, docket)
            yield from self._document(document, seen, index)

    def _document(self, document, seen, index):
        object_id, relationships = self.downloader._document_context(document)
        context = {"document": index, "relationships": relationships}
        yield {**context, "rows": []}
        for page in self.downloader._comment_header_pages(object_id, relationships, seen):
            rows = []
            for resource in page:
                attributes = resource["attributes"]
                rows.append(
                    {
                        "id": resource["id"],
                        "modified": attributes.get("lastModifiedDate"),
                        "posted": attributes.get("postedDate"),
                        "withdrawn": attributes.get("withdrawn") is True,
                    }
                )
            yield {**context, "rows": rows}

    def next(self):
        return {"page": next(self.iterator, None)}

    def close(self):
        self.iterator.close()
        self.downloader.close()


class DetailSession:
    """Fetch the details of chosen comments, one per step."""

    def __init__(self, payload):
        self.downloader = BrowserDownloader(payload["key"])
        self.iterator = iter(payload["items"])

    def next(self):
        item = next(self.iterator, None)
        if item is None:
            return {"id": None, "row": None}
        rows = self.downloader._iter_normalized_details(
            "comments",
            (item["id"],),
            skip_duplicates=True,
            skip_missing=True,
            relationships=item["relationships"],
        )
        return {"id": item["id"], "row": next(rows, None)}

    def close(self):
        self.downloader.close()


# Topic names come from the start of each comment, as in the published library.
NAME_CHARS = 20_000


class AnalysisSession:
    def __init__(self, records):
        self.comments = tuple(Comment(**record) for record in records)
        self.by_id = {record.id: record for record in self.comments}
        self.title = ""
        self.duplicates = None
        self.topics = None
        self.embeddings = None
        self.search = build_search_index(self.comments)
        self.statistics = StatisticsIndex(self.comments)

    def group(self, title):
        self.title = title
        self.duplicates = group_similar_comments(self.comments)
        self.statistics = StatisticsIndex(self.comments, duplicates=self.duplicates)
        return {
            "groups": [asdict(group) for group in self.duplicates.groups],
            "settings": asdict(self.duplicates.settings),
            "version": self.duplicates.version,
            "words": [asdict(word) for word in self.words(title)],
        }

    def words(self, title):
        # Each group counts once when choosing words, as in the published library.
        representatives = {group.representative_id for group in self.duplicates.groups}
        texts = [record for record in self.comments if record.text]
        return standout_words(
            [
                record.text
                for record in texts
                if self.duplicates.assignments[record.id] is None or record.id in representatives
            ],
            (record.text for record in texts),
            context=title,
        )

    def variants(self):
        return [
            [variant.id, self.by_id[variant.representative_id].text]
            for variant in text_variants(self.comments)
        ]

    def embed(self, passages, buffer):
        import numpy as np

        matrix = np.frombuffer(buffer.to_py(), dtype="<f4").reshape(
            len(passages), MINILM.dimensions
        )
        embeddings = make_embeddings(
            self.comments,
            [Passage(**passage) for passage in passages],
            matrix,
            MINILM,
            settings=ChunkSettings(),
        )
        search = build_search_index(
            self.comments, embeddings=embeddings, duplicates=self.duplicates
        )
        self.search.close()
        self.search = search
        self.embeddings = embeddings
        return {
            "model": asdict(embeddings.model),
            "settings": asdict(embeddings.settings) if embeddings.settings else None,
            "passage_count": len(embeddings.passages),
            "indexed_record_count": len(embeddings.indexed_record_ids),
            "missing_record_count": len(embeddings.missing_record_ids),
        }

    def fit_topics(self):
        self.topics = cluster_topics(
            self.comments, self.embeddings.vectors_by_record(), duplicates=self.duplicates
        )
        self.statistics = StatisticsIndex(
            self.comments, duplicates=self.duplicates, topics=self.topics.assignments
        )
        result = asdict(self.topics)
        row = {key: index for index, key in enumerate(self.topics.fitted_ids)}
        names = name_topics(
            [(self.by_id[key].text or "")[:NAME_CHARS] for key in self.topics.fitted_ids],
            [[row[key] for key in topic.distinct_message_ids] for topic in self.topics.topics],
            context=self.title,
        )
        for topic, name in zip(result["topics"], names, strict=True):
            if name:
                topic["name"] = name
        return result

    def projection_vectors(self):
        import numpy as np

        vectors = self.embeddings.vectors_by_record()
        return np.asarray([vectors[key] for key in self.topics.fitted_ids], dtype="<f4").tobytes()

    def pca(self):
        return asdict(
            project_embeddings(
                self.embeddings.vectors_by_record(),
                record_ids=self.topics.fitted_ids,
                settings=ProjectionSettings(method="pca"),
            )
        )

    def query(self, payload, vector):
        if payload["smart"] and vector is not None:
            import numpy as np

            vector = np.frombuffer(vector.to_py(), dtype="<f4")
        else:
            vector = None
        return asdict(
            self.search.query(
                payload["query"],
                mode="smart" if vector is not None else "keyword",
                syntax=payload["syntax"],
                vector=vector,
                selection=selection(payload["ids"]),
                limit=payload["limit"],
                collapse_groups=False,
            )
        )


def selection(ids):
    return Selection(record_ids=tuple(ids) if ids is not None else None)


def export_csv(payload):
    fields = payload["fields"]

    def safe_cell(value):
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, str) and re.match(r"^[\s\ufeff]*[=+@-]|^[\t\r\n]", value):
            return "'" + value
        return value

    rows = (dict(zip(fields, map(safe_cell, row), strict=True)) for row in payload["data"])
    with TemporaryDirectory() as directory:
        path = Path(directory) / "comments.csv"
        replace_csv(path, fields, rows)
        return path.read_bytes().decode("utf-8")


collection = None
session = None


def dispatch(action, serialized, buffer):
    global collection, session
    data = json.loads(serialized)
    try:
        match action:
            case "resolve":
                result = official_record(data)
            case "freshness":
                result = collection_freshness(data)
            case "validate":
                with BrowserDownloader(data["key"]) as downloader:
                    downloader.get_requests_remaining()
                result = True
            case "collect" | "listHeaders" | "fetchDetails":
                if collection is not None:
                    collection.close()
                    collection = None
                sessions = {
                    "collect": CollectionSession,
                    "listHeaders": HeaderSession,
                    "fetchDetails": DetailSession,
                }
                collection = sessions[action](data)
                result = None
            case "next":
                result = collection.next()
            case "closeCollection":
                if collection is not None:
                    collection.close()
                    collection = None
                result = None
            case "load":
                if session is not None:
                    session.search.close()
                session = AnalysisSession(data)
                result = asdict(session.statistics.summarize())
            case "groups":
                result = session.group(data["title"])
            case "variants":
                result = session.variants()
            case "embed":
                result = session.embed(data, buffer)
            case "topics":
                result = session.fit_topics()
            case "pca":
                result = session.pca()
            case "query":
                result = session.query(data, buffer)
            case "timeline":
                result = [
                    {"key": bucket.key, "counts": asdict(bucket.counts)}
                    for bucket in session.statistics.timeline(
                        selection=selection(data["ids"]), date_field=data["field"], sparse=True
                    ).buckets
                ]
            case "csv":
                result = export_csv(data)
            case "stats":
                result = asdict(session.statistics.summarize(selection(data)))
            case _:
                raise ValueError("Unknown worker command")
        return json.dumps({"result": result}, allow_nan=False)
    except Exception as error:
        code = status_code(error)
        if isinstance(error, DemoBudgetError):
            message = "The free preview reached its request limit."
        elif code == 429:
            message = "Regulations.gov rate limit reached (429). Try again later."
        elif code in (401, 403):
            message = "Regulations.gov rejected the API key. Check or change your key."
        elif code == 404:
            message = "Regulations.gov could not find this record."
        elif code:
            message = f"Regulations.gov returned HTTP {code}."
        elif action in ("resolve", "validate", "collect", "next", "listHeaders", "fetchDetails"):
            from regulations_public_comments import IncompleteDownloadError

            message = (
                str(error)
                if isinstance(error, IncompleteDownloadError)
                and "Incomplete download:" in str(error)
                else "Could not complete the Regulations.gov request. Check your connection and retry."
            )
        elif isinstance(error, SearchQueryError):
            message = "Could not search with that expression. Check the query syntax."
        else:
            message = f"Python could not finish the {action} stage ({type(error).__name__})."
        return json.dumps({"error": message})

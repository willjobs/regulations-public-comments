"""Production downloader workflows shared by recording and replay."""

import csv
import json
import socket
import sqlite3
from contextlib import closing, contextmanager, nullcontext
from unittest.mock import patch

import vcr

from regulations_public_comments import CommentsDownloader
from tests.cassette_sanitizer import replay_request
from tests.cassette_validation import validate_cassette

BASE_URL = "https://api.regulations.gov/v4"
INPUT_KINDS = {
    "docket": "dockets",
    "documents": "dockets",
    "document-comments": "documents",
    "docket-comments": "dockets",
    "document-fallback": "dockets",
    "pagination": "dockets",
    "comment-pagination": "documents",
    "empty": "dockets",
}
SCENARIOS = tuple(INPUT_KINDS)
DEFAULT_ITEM_BUDGET = 8
MIN_PAGE_SIZE = 5


class ItemBudgetExceeded(ValueError):
    """A source search returned too many records for collection."""


@contextmanager
def offline():
    """Fail at DNS or socket connect, including for requests made outside VCR."""

    def reject(*args, **kwargs):
        raise AssertionError("Network access is disabled during tests")

    with (
        patch.object(socket, "getaddrinfo", reject),
        patch.object(socket.socket, "connect", reject),
        patch.object(socket.socket, "connect_ex", reject),
    ):
        yield


def _get(client, path, **params):
    return client.get_request_json(f"{BASE_URL}/{path}", params=params or None)


def _bounded_list(client, kind, params, budget, page_size):
    result = _get(client, kind, **params, **{"page[size]": max(MIN_PAGE_SIZE, page_size)})
    if result["meta"]["totalElements"] > budget:
        raise ItemBudgetExceeded("Scenario listing exceeds its item budget.")
    return result


def _probe_comments(client, document, remaining):
    return _bounded_list(
        client,
        "comments",
        {"filter[commentOnId]": document["attributes"]["objectId"]},
        remaining,
        MIN_PAGE_SIZE,
    )["meta"]["totalElements"]


def _rows(conn, table, columns):
    return [
        list(row)
        for row in conn.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY rowid")
    ]


def _csv_rows(path):
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def _shell(resource):
    return {"id": resource["id"], "type": resource["type"]}


def _omit_last_listed_object_id(client, target):
    get_json = client.get_request_json

    def sparse_listing(endpoint, params=None, **kwargs):
        result = get_json(endpoint, params=params, **kwargs)
        if endpoint == f"{BASE_URL}/documents" and not target and result["data"]:
            document = result["data"][-1]
            attrs = document["attributes"]
            target["id"] = document["id"]
            # VCR has already captured the real response at the HTTP layer.
            document["attributes"] = {
                key: value for key, value in attrs.items() if key != "objectId"
            }
        elif target and endpoint == f"{BASE_URL}/documents/{target['id']}":
            target["object_id"] = result["data"]["attributes"]["objectId"]
        return result

    return patch.object(client, "get_request_json", side_effect=sparse_listing)


def _run(name, client, input_id, db, csv_path, budget):
    documents_filter = {"filter[docketId]": input_id}
    if name == "docket":
        detail = _get(client, f"dockets/{input_id}")["data"]
        listing = _bounded_list(
            client, "dockets", {"filter[searchTerm]": input_id}, budget, MIN_PAGE_SIZE
        )
        assert _shell(detail) == {"id": input_id, "type": "dockets"}
        assert input_id in {resource["id"] for resource in listing["data"]}
        return {
            "detail": _shell(detail),
            "title": detail["attributes"]["title"],
            "results": [_shell(row) for row in listing["data"]],
            "total": listing["meta"]["totalElements"],
        }
    if name == "documents":
        listing = _bounded_list(client, "documents", documents_filter, budget, budget)
        ids = [row["id"] for row in listing["data"]]
        assert ids and len(ids) == len(set(ids)) == listing["meta"]["totalElements"]
        summary = client.gather_details("documents", ids[:1], db_filename=db, csv_filename=csv_path)
        assert summary.complete and summary.collected_ids == (ids[0],)
        if csv_path is not None:
            with closing(sqlite3.connect(db)) as conn:
                [[document_id, docket_id, title, object_id]] = _rows(
                    conn, "documents_detail", ("documentId", "docketId", "title", "objectId")
                )
            [csv_row] = _csv_rows(csv_path)
            assert csv_row["documentId"] == document_id == ids[0]
            assert csv_row["docketId"] == docket_id == input_id
            assert csv_row["title"] == title and object_id
            return {"ids": ids, "docket_id": docket_id, "title": title, "object_id": object_id}
        return None
    if name in ("document-comments", "docket-comments", "document-fallback"):
        document_attributes = None
        fallback = {}
        if name == "document-comments":
            document = _get(client, f"documents/{input_id}")["data"]
            count = _probe_comments(client, document, budget)
            document_attributes = document["attributes"]
            summary = client.gather_comments_by_document(
                input_id, db_filename=db, csv_filename=csv_path
            )
        else:
            _bounded_list(client, "documents", documents_filter, budget, MIN_PAGE_SIZE)
            count = _bounded_list(
                client,
                "comments",
                documents_filter,
                budget,
                MIN_PAGE_SIZE,
            )["meta"]["totalElements"]
            listing = (
                _omit_last_listed_object_id(client, fallback)
                if name == "document-fallback"
                else nullcontext()
            )
            with listing:
                summary = client.gather_comments_by_docket(
                    input_id, db_filename=db, csv_filename=csv_path
                )
            if name == "document-fallback":
                assert fallback.get("object_id")
        assert (
            summary.complete
            and len(set(summary.collected_ids)) == len(summary.collected_ids) == count > 0
        )
        if csv_path is not None:
            return _comment_exports(
                db, csv_path, input_id, list(summary.collected_ids), document_attributes, fallback
            )
        return None
    if name in ("pagination", "comment-pagination", "empty"):
        kind, filters, id_column = "documents", documents_filter, "documentId"
        if name == "comment-pagination":
            document = _get(client, f"documents/{input_id}")["data"]
            object_id = document["attributes"]["objectId"]
            assert object_id and object_id != input_id
            kind, filters, id_column = "comments", {"filter[commentOnId]": object_id}, "commentId"
        baseline = _bounded_list(client, kind, filters, budget, MIN_PAGE_SIZE)
        expected = baseline["meta"]["totalElements"]
        client.gather_headers(
            kind,
            {**filters, "page[size]": MIN_PAGE_SIZE},
            db_filename=db,
            csv_filename=csv_path,
            verbose=False,
        )
        if name == "empty":
            assert expected == 0 and baseline["data"] == []
        else:
            assert expected > MIN_PAGE_SIZE
        if csv_path is not None:
            with closing(sqlite3.connect(db)) as conn:
                rows = _rows(conn, f"{kind}_header", (id_column, "title"))
                if name == "comment-pagination":
                    assert not _rows(conn, "comments_detail", ("commentId",))
            csv_rows = _csv_rows(csv_path) if csv_path.exists() else []
            assert len(rows) == len({row[0] for row in rows}) == expected
            assert [[row[id_column], row["title"]] for row in csv_rows] == rows
            return {"rows": rows}
        return None
    raise ValueError("Unknown cassette scenario")


def _comment_exports(db, csv_path, input_id, ids, document_attributes, fallback):
    relation_columns = ("commentId", "docketId", "commentOnDocumentId", "commentOn")
    columns = (*relation_columns, "comment", "attachmentLinks", "attachments", "rawAttributes")
    with closing(sqlite3.connect(db)) as conn:
        headers = _rows(conn, "comments_header", relation_columns)
        details = _rows(conn, "comments_detail", columns)
        documents = _rows(conn, "documents_header", ("documentId", "docketId", "objectId"))
    assert [row[0] for row in details] == ids
    assert [row[: len(relation_columns)] for row in details] == headers
    for comment_id, docket_id, document_id, object_id in headers:
        assert comment_id and docket_id and document_id and object_id
        if document_attributes is not None:
            assert document_id == input_id
            assert object_id == document_attributes["objectId"]
            assert docket_id == document_attributes["docketId"]
        else:
            assert docket_id == input_id
            assert [document_id, docket_id, object_id] in documents
    if fallback:
        # The detail lookup supplies the internal ID used to download this parent's comments.
        assert any(row[2] == fallback["id"] and row[3] == fallback["object_id"] for row in headers)
    elif document_attributes is None:
        assert len({row[2] for row in headers}) >= 2
    exported = []
    for row, csv_row in zip(details, _csv_rows(csv_path), strict=True):
        assert [csv_row[column] for column in columns] == [
            "" if value is None else value for value in row
        ]
        attachments = json.loads(row[-2]) if row[-2] is not None else []
        assert (row[-3] or "") == "|".join(
            file["fileUrl"]
            for attachment in attachments
            for file in (attachment["attributes"].get("fileFormats") or [])
            if file.get("fileUrl")
        )
        attributes = json.loads(row[-1])
        exported.append(
            {
                "comment": row[-4],
                "attachments": len(attachments),
                "attachment_links": row[-3] or "",
                "optional": {
                    key: attributes[key]
                    for key in ("firstName", "lastName", "organization")
                    if key in attributes
                },
            }
        )
    if document_attributes is not None:
        profiles = {
            tuple((key, value is None) for key, value in row["optional"].items())
            for row in exported
        }
        assert len(profiles) > 1 and any(row["attachment_links"] for row in exported)
    report = {"headers": headers, "documents": documents, "details": exported}
    if fallback:
        report["fallback"] = fallback
    return report


def run_scenario(name, client, input_id, output_dir=None, *, item_budget=DEFAULT_ITEM_BUDGET):
    """Use an in-memory database during recording so exports never persist raw values."""
    if output_dir is not None:
        return _run(
            name, client, input_id, output_dir / "api.db", output_dir / "api.csv", item_budget
        )
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("PRAGMA temp_store = MEMORY")
        client._create_tables(conn)
        with (
            patch.object(client, "_get_database_connection", return_value=conn),
            patch.object(client, "_close_database_connection"),
        ):
            _run(name, client, input_id, ":memory:", None, item_budget)
    return None


def replay_scenario(name, cassette_dir, input_id, output_dir, *, item_budget=DEFAULT_ITEM_BUDGET):
    path = cassette_dir / f"{name}.vcr.json"
    validate_cassette(path)
    player = vcr.VCR(
        serializer="json",
        record_mode="none",
        before_record_request=replay_request,
        match_on=("method", "scheme", "host", "port", "path", "query"),
    )
    with offline(), closing(CommentsDownloader("offline-test-key")) as client:
        with player.use_cassette(str(path)) as cassette:
            expected = run_scenario(name, client, input_id, output_dir, item_budget=item_budget)
            assert len(cassette) > 0 and cassette.all_played
            assert list(cassette.play_counts) == list(range(len(cassette)))
            return {"expected": expected, "request_count": len(cassette)}

import csv
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import pytest
import requests
from hypothesis import given, settings
from hypothesis import strategies as st

from regulations_public_comments import (
    CommentsDownloader,
    InvalidResponseError,
    PaginationError,
    get_download_failure,
)
from regulations_public_comments._exports.csv import CsvOutput, read_csv_rows
from regulations_public_comments._pagination import iter_header_pages
from regulations_public_comments._schema import export_schema


def resource(item_id, **attributes):
    return {"id": item_id, "attributes": attributes}


def page(*rows, total=None, last=True):
    return {
        "data": list(rows),
        "meta": {"totalElements": len(rows) if total is None else total, "lastPage": last},
    }


def detail(item_id, **attributes):
    return {"data": resource(item_id, **attributes)}


def test_single_public_id_is_requested_once(tmp_path):
    target = tmp_path / "comments.csv"
    item_id = "EPA-HQ-2024-0001"
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", return_value=detail(item_id)) as request,
    ):
        summary = client.gather_details("comments", item_id, csv_filename=target)
    assert summary.collected_ids == (item_id,)
    request.assert_called_once()
    assert request.call_args.args[0].endswith(f"/{item_id}")


@pytest.mark.parametrize("limit", [1.5, True, -2, "1"])
def test_invalid_download_limits_have_no_side_effects(tmp_path, limit):
    db = tmp_path / "store.db"
    with CommentsDownloader("demo") as client, patch.object(client, "get_request_json") as request:
        with pytest.raises(ValueError, match="non-negative integer"):
            client.gather_headers("comments", {}, db_filename=db, max_items=limit)
        with pytest.raises(ValueError, match="positive integer"):
            client.gather_details("comments", "C", db_filename=db, insert_every_n_rows=limit)
    request.assert_not_called()
    assert not db.exists()


@pytest.mark.parametrize("collection, details", [("dockets", False), ("comments", True)])
def test_incompatible_csv_rejected_before_request_or_sqlite(tmp_path, collection, details):
    target = tmp_path / "comments.csv"
    db = tmp_path / "store.db"
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client,
            "get_request_json",
            return_value=page(resource("A", docketId="D"), resource("B", docketId="D")),
        ) as request,
    ):
        client.gather_headers("comments", {}, csv_filename=target)
        before = target.read_bytes()
        request.reset_mock()
        with pytest.raises(ValueError, match="Incompatible CSV"):
            if details:
                client.gather_details(collection, "D", csv_filename=target, db_filename=db)
            else:
                client.gather_headers(collection, {}, csv_filename=target, db_filename=db)
        request.assert_not_called()
    assert target.read_bytes() == before
    assert not db.exists()


def test_malformed_csv_tail_rejected_even_when_it_ends_in_newline(tmp_path):
    target = tmp_path / "comments.csv"
    db = tmp_path / "store.db"
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", return_value=detail("A")) as request,
    ):
        client.gather_details("comments", "A", csv_filename=target)
        damaged = target.read_bytes() + b'B,"unterminated\n'
        target.write_bytes(damaged)
        request.reset_mock()
        with pytest.raises(ValueError, match="Malformed CSV row"):
            client.gather_details("comments", "C", csv_filename=target, db_filename=db)
        request.assert_not_called()
    assert target.read_bytes() == damaged
    assert not db.exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows does not expose POSIX mode bits")
def test_csv_replacement_preserves_mode(tmp_path):
    target = tmp_path / "documents.csv"
    target.write_text("documentId,title\nA,old\n", encoding="utf8")
    target.chmod(0o640)
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", return_value=page(resource("A", title="new"))),
    ):
        client.gather_headers("documents", {}, csv_filename=target)
    assert target.stat().st_mode & 0o777 == 0o640


def test_sparse_document_refresh_preserves_known_relationships(tmp_path):
    target = tmp_path / "documents.csv"
    db = tmp_path / "store.db"
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client,
            "get_request_json",
            side_effect=[
                page(resource("A", objectId="internal", docketId="D")),
                page(resource("A", objectId=None, title="updated")),
            ],
        ),
    ):
        for _ in range(2):
            client.gather_headers("documents", {}, csv_filename=target, db_filename=db)
    [row] = list(read_csv_rows(target))
    assert (row["docketId"], row["objectId"], row["title"]) == ("D", "internal", "updated")
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT docketId, objectId FROM documents_header").fetchone() == (
            "D",
            "internal",
        )


def test_missing_attachments_preserve_saved_metadata_but_empty_clears_it(tmp_path):
    db = tmp_path / "store.db"
    populated = {
        **detail("A"),
        "included": [
            {
                "type": "attachments",
                "attributes": {"fileFormats": [{"fileUrl": "https://example.test/file"}]},
            }
        ],
    }
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client,
            "get_request_json",
            side_effect=[
                populated,
                detail("A"),
                {**detail("A"), "included": [{"type": "documents", "id": "D"}]},
                {**detail("A"), "included": []},
            ],
        ),
        closing(sqlite3.connect(db)) as conn,
    ):
        for expected in ["https://example.test/file"] * 3 + [""]:
            client.gather_details("comments", "A", db_filename=db)
            assert conn.execute("SELECT attachmentLinks FROM comments_detail").fetchone() == (
                expected,
            )


@pytest.mark.parametrize("included", [[{}], [{"type": None}], {"type": "attachments"}])
def test_malformed_included_resource_rejected(tmp_path, included):
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client, "get_request_json", return_value={**detail("A"), "included": included}
        ),
        pytest.raises(InvalidResponseError, match="included"),
    ):
        client.gather_details("comments", "A", csv_filename=tmp_path / "comments.csv")


@pytest.mark.parametrize(
    "payload",
    [
        page(total=0, last=False),
        page(resource("A"), total=0),
        page(resource("A"), total=1, last=False),
    ],
)
def test_contradictory_pagination_fails(tmp_path, payload):
    output = tmp_path / "comments.csv"
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", return_value=payload),
        pytest.raises(PaginationError),
    ):
        client.gather_headers("comments", {}, csv_filename=output)
    assert not output.exists()


def test_docket_rejects_conflicting_parent_docket_id(tmp_path):
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client,
            "get_request_json",
            return_value=page(resource("D1", docketId="OTHER", objectId="first")),
        ) as request,
        pytest.raises(InvalidResponseError, match="D1 has conflicting docketId"),
    ):
        client.gather_comments_by_docket("D", csv_filename=tmp_path / "comments.csv")
    request.assert_called_once()


def test_docket_failure_includes_previous_documents_and_failing_id(tmp_path):
    target = tmp_path / "comments.csv"
    responses = [
        page(resource("D1", objectId="first"), resource("D2", objectId="second")),
        page(resource("A")),
        detail("A"),
        page(resource("B"), resource("C")),
        detail("B"),
        detail("C", commentOnDocumentId="OTHER"),
    ]
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=responses),
        pytest.raises(
            InvalidResponseError, match="C has conflicting commentOnDocumentId"
        ) as caught,
    ):
        client.gather_comments_by_docket("D", csv_filename=target)
    failure = get_download_failure(caught.value)
    assert failure is not None
    assert failure.failed_id == "C"
    assert failure.summary.collected_ids == ("A", "B")
    assert not failure.summary.complete
    assert [row["commentId"] for row in read_csv_rows(target)] == ["A", "B"]


def test_retrieval_and_buffered_write_failures_expose_batch_and_original_error(tmp_path):
    retrieval = requests.HTTPError("API failed")
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=[detail("A"), retrieval]),
        patch.object(CsvOutput, "write", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full") as caught,
    ):
        client.gather_details(
            "comments",
            ["A", "B"],
            csv_filename=tmp_path / "comments.csv",
            db_filename=tmp_path / "store.db",
        )
    assert caught.value.__cause__ is retrieval
    failure = get_download_failure(caught.value)
    assert failure is not None
    assert failure.failed_id == "B"
    assert failure.batch_ids == failure.sqlite_only_ids == ("A",)
    assert failure.summary.collected_ids == ()


@given(st.lists(st.text(alphabet='AB, "\r\nñ', max_size=40), max_size=12))
@settings(max_examples=30, database=None)
def test_csv_batches_round_trip_arbitrary_text(values):
    with TemporaryDirectory() as tmp:
        output = CsvOutput(Path(tmp) / "comments.csv", "comments_detail")
        for index, value in enumerate(values):
            output.write([{"commentId": str(index), "comment": value}])
        if values:
            assert [row["comment"] for row in read_csv_rows(output.path)] == values


@given(size=st.integers(2, 35), data=st.data())
@settings(max_examples=30, database=None)
def test_inclusive_pagination_windows_collect_unique_ids_in_order(size, data):
    boundary = data.draw(st.integers(1, size - 1))
    overlap = data.draw(st.integers(1, boundary))
    rows = [
        resource(str(index), lastModifiedDate=f"2025-01-03T12:00:{index:02d}Z")
        for index in range(size)
    ]
    continuation = rows[boundary - overlap :]
    request = Mock(side_effect=[page(*rows[:boundary], total=size), page(*continuation)])
    actual = [row["id"] for batch in iter_header_pages(request, "comments", {}) for row in batch]
    assert actual == [str(index) for index in range(size)]


def test_legacy_detail_csv_is_rejected_before_header_deduplication(tmp_path):
    target = tmp_path / "comments.csv"
    original = b"commentId,comment\nA,first\nA,second\n"
    target.write_bytes(original)
    with CommentsDownloader("demo") as client, patch.object(client, "get_request_json") as request:
        with pytest.raises(ValueError, match="Incompatible CSV export type"):
            client.gather_headers("comments", {}, csv_filename=target)
        request.assert_not_called()
    assert target.read_bytes() == original


def test_detail_csv_with_custom_sibling_columns_can_be_reopened(tmp_path):
    target = tmp_path / "dockets.csv"
    columns = (*export_schema()["dockets_detail"], "lastModifiedDate")
    original = dict.fromkeys(columns, "")
    original.update(docketId="D", lastModifiedDate="2024-01-01")
    with target.open("w", encoding="utf8", newline="") as output:
        writer = csv.DictWriter(output, columns)
        writer.writeheader()
        writer.writerow(original)
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", return_value=detail("D")),
    ):
        for _ in range(2):
            summary = client.gather_details("dockets", "D", csv_filename=target)
            assert summary.complete
    rows = list(read_csv_rows(target))
    assert len(rows) == 3
    assert rows[0]["lastModifiedDate"] == "2024-01-01"


def test_document_traversal_rejects_invalid_docket_relationship(tmp_path):
    output = tmp_path / "comments.csv"
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client, "get_request_json", return_value=detail("D", objectId="P", docketId=["invalid"])
        ) as request,
        pytest.raises(InvalidResponseError, match="D has invalid docketId") as caught,
    ):
        client.gather_comments_by_document("D", csv_filename=output)
    request.assert_called_once()
    failure = get_download_failure(caught.value)
    assert failure is not None
    assert failure.failed_id == "D"
    assert not output.exists()


@pytest.mark.parametrize("by_docket", [False, True])
def test_parent_lookup_failure_preserves_original_error_and_document_id(tmp_path, by_docket):
    error = requests.HTTPError("Document lookup failed")
    responses = [page(resource("D")), error] if by_docket else [error]
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=responses),
        pytest.raises(requests.HTTPError) as caught,
    ):
        if by_docket:
            client.gather_comments_by_docket("DK", db_filename=tmp_path / "out.db")
        else:
            client.gather_comments_by_document("D", db_filename=tmp_path / "out.db")
    assert caught.value is error
    failure = get_download_failure(error)
    assert failure is not None
    assert failure.failed_id == "D"
    assert failure.summary.collected_ids == ()


def test_ambiguous_legacy_csv_keeps_duplicate_rows(tmp_path):
    target = tmp_path / "comments.csv"
    original = b"commentId,title\nA,first\nA,second\n"
    target.write_bytes(original)
    with CommentsDownloader("demo") as client, patch.object(client, "get_request_json") as request:
        with pytest.raises(ValueError, match="Ambiguous CSV export type"):
            client.gather_headers("comments", {}, csv_filename=target)
        request.assert_not_called()
    assert target.read_bytes() == original

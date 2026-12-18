import json
import sqlite3
from contextlib import closing
from unittest.mock import patch

import pytest
import requests

from regulations_public_comments import CommentsDownloader, get_download_failure
from regulations_public_comments._exports import sqlite

API = "https://api.regulations.gov/v4"


def resource(item_id, **attributes):
    return {"id": item_id, "attributes": attributes}


def detail(item_id, **attributes):
    return {"data": resource(item_id, **attributes)}


def page(*rows, total=None, last=True):
    return {
        "data": list(rows),
        "meta": {"totalElements": len(rows) if total is None else total, "lastPage": last},
    }


def missing():
    response = requests.Response()
    response.status_code = 404
    return requests.HTTPError("Not found", response=response)


def test_header_stream_is_lazy_and_stops_at_limit():
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client,
            "get_request_json",
            return_value=page(resource("C1", title="first"), total=2, last=False),
        ) as request,
    ):
        stream = client.iter_headers("comment", {}, max_items=1)
        request.assert_not_called()
        assert list(stream) == [
            {"commentId": "C1", "title": "first", "rawAttributes": '{"title": "first"}'}
        ]
        request.assert_called_once()


def test_detail_stream_consumes_ids_lazily_and_deduplicates():
    def ids():
        yield "C1"
        yield "C1"
        yield "C2"

    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client, "get_request_json", side_effect=[detail("C1", comment="one"), detail("C2")]
        ) as request,
    ):
        stream = client.iter_details("comments", ids())
        request.assert_not_called()
        assert next(stream)["comment"] == "one"
        assert request.call_count == 1
        assert [row["commentId"] for row in stream] == ["C2"]
        assert request.call_count == 2


def test_detail_stream_treats_one_string_as_one_id():
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", return_value=detail("EPA-C1")) as request,
    ):
        assert [row["commentId"] for row in client.iter_details("comments", "EPA-C1")] == ["EPA-C1"]
        assert request.call_args.args == (f"{API}/comments/EPA-C1",)


def test_detail_stream_respects_unavailable_record_options():
    duplicate = {"errors": [{"status": "500", "detail": "Incorrect result size"}]}
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=[missing(), duplicate, detail("C3")]),
    ):
        rows = list(client.iter_details("comments", ["C1", "C2", "C3"], skip_missing=True))
        assert [row["commentId"] for row in rows] == ["C3"]

    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=missing()),
        pytest.raises(requests.HTTPError),
    ):
        list(client.iter_details("comments", "C1"))


def test_document_stream_can_stop_before_fetching_next_comment_page():
    responses = [
        detail("D1", objectId="internal", docketId="D"),
        page(resource("C1"), total=2, last=False),
        detail("C1", comment="text"),
    ]
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=responses) as request,
        closing(client.iter_comments_by_document("D1")) as stream,
    ):
        request.assert_not_called()
        row = next(stream)
        assert row["commentId"] == "C1"
        assert (row["docketId"], row["commentOnDocumentId"], row["commentOn"]) == (
            "D",
            "D1",
            "internal",
        )
        assert request.call_count == 3
    assert request.call_count == 3


def test_docket_stream_defers_later_documents_and_uses_fallback():
    responses = [
        page(resource("D1"), resource("D2"), total=3, last=False),
        detail("D1", objectId="internal-1"),
        page(resource("C1")),
        {**detail("C1"), "included": []},
    ]
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=responses) as request,
        closing(client.iter_comments_by_docket("DK")) as stream,
    ):
        request.assert_not_called()
        row = next(stream)
        assert (row["commentId"], row["docketId"]) == ("C1", "DK")
        assert json.loads(row["attachments"]) == []
    assert [call.args[0] for call in request.call_args_list] == [
        f"{API}/documents",
        f"{API}/documents/D1",
        f"{API}/comments",
        f"{API}/comments/C1",
    ]


def test_docket_stream_deduplicates_across_documents():
    responses = [
        page(resource("D1", objectId="A"), resource("D2", objectId="B")),
        page(resource("C1")),
        detail("C1"),
        page(resource("C1"), resource("C2")),
        detail("C2"),
    ]
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=responses),
    ):
        rows = list(client.iter_comments_by_docket("DK"))
    assert [(row["commentId"], row["commentOnDocumentId"]) for row in rows] == [
        ("C1", "D1"),
        ("C2", "D2"),
    ]


@pytest.mark.parametrize("entry", ["details", "document", "docket"])
def test_resume_rejects_csv_before_io(tmp_path, entry):
    filename = tmp_path / "out.csv"
    db = tmp_path / "out.db"
    with CommentsDownloader("demo") as client, patch.object(client, "get_request_json") as request:
        with pytest.raises(ValueError, match="SQLite destination and no CSV"):
            if entry == "details":
                client.gather_details("comments", "C1", db, filename, resume=True)
            elif entry == "document":
                client.gather_comments_by_document("D1", db, filename, resume=True)
            else:
                client.gather_comments_by_docket("DK", db, filename, resume=True)
    request.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_resume_requires_file_backed_sqlite():
    with CommentsDownloader("demo") as client, patch.object(client, "get_request_json") as request:
        with pytest.raises(ValueError, match="SQLite destination"):
            client.gather_details("comments", "C1", resume=True)
        with pytest.raises(ValueError, match="file-backed"):
            client.gather_details("comments", "C1", ":memory:", resume=True)
    request.assert_not_called()


def test_resume_reuses_committed_records_and_retries_previously_missing(tmp_path):
    db = tmp_path / "out.db"
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client,
            "get_request_json",
            side_effect=[
                detail("C1", comment="first"),
                missing(),
                detail("C2", comment="new"),
                detail("C1", comment="refresh"),
            ],
        ) as request,
    ):
        first = client.gather_details("comments", ["C1", "C2"], db, skip_missing=True)
        assert first.missing_ids == ("C2",)
        second = client.gather_details("comments", ["C1", "C2", "C1"], db, resume=True)
        assert second.collected_ids == ("C2",)
        assert second.resumed_ids == ("C1",)
        assert second.complete
        refreshed = client.gather_details("comments", "C1", db)
        assert refreshed.collected_ids == ("C1",)
        assert refreshed.resumed_ids == ()
    assert [call.args[0].rsplit("/", 1)[-1] for call in request.call_args_list] == [
        "C1",
        "C2",
        "C2",
        "C1",
    ]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute(
            "SELECT commentId, comment FROM comments_detail ORDER BY 1"
        ).fetchall() == [("C1", "refresh"), ("C2", "new")]


def test_resume_flushes_pending_rows_and_reports_status_after_interrupt(tmp_path):
    db = tmp_path / "out.db"
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client,
            "get_request_json",
            side_effect=[detail("C1"), detail("C2"), KeyboardInterrupt()],
        ),
    ):
        client.gather_details("comments", "C1", db)
        with pytest.raises(KeyboardInterrupt) as caught:
            client.gather_details("comments", ["C1", "C2", "C3"], db, resume=True)
        failure = get_download_failure(caught.value)
        assert failure is not None
        assert failure.failed_id == "C3"
        assert failure.summary.resumed_ids == ("C1",)
        assert failure.summary.collected_ids == ("C2",)
        assert not failure.summary.complete

    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", return_value=detail("C3")) as request,
    ):
        summary = client.gather_details("comments", ["C1", "C2", "C3"], db, resume=True)
        assert summary.resumed_ids == ("C1", "C2")
        assert summary.collected_ids == ("C3",)
        request.assert_called_once()


def test_resume_retries_rolled_back_batch(tmp_path):
    db = tmp_path / "out.db"
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client,
            "get_request_json",
            side_effect=[detail("C1"), detail("C2"), detail("C3"), detail("C2"), detail("C3")],
        ),
    ):
        client.gather_details("comments", "C1", db)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "CREATE TRIGGER reject_comment BEFORE INSERT ON comments_detail "
                "WHEN NEW.commentId = 'C3' BEGIN SELECT RAISE(ABORT, 'failed'); END"
            )
        with pytest.raises(sqlite3.IntegrityError):
            client.gather_details("comments", ["C1", "C2", "C3"], db, resume=True)
        with closing(sqlite3.connect(db)) as conn, conn:
            assert conn.execute("SELECT commentId FROM comments_detail").fetchall() == [("C1",)]
            conn.execute("DROP TRIGGER reject_comment")
        summary = client.gather_details("comments", ["C1", "C2", "C3"], db, resume=True)
    assert summary.resumed_ids == ("C1",)
    assert summary.collected_ids == ("C2", "C3")


def test_document_resume_rechecks_missing_and_mismatched_saved_parent_context(tmp_path):
    db = tmp_path / "out.db"
    responses = [
        detail("C1"),
        detail("C2", docketId="DK", commentOn="old", commentOnDocumentId="OLD"),
        detail("C3", docketId="DK", commentOn="internal", commentOnDocumentId="D1"),
        detail("D1", objectId="internal", docketId="DK"),
        page(resource("C1"), resource("C2"), resource("C3")),
        detail("C1"),
        detail("C2"),
    ]
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=responses) as request,
    ):
        client.gather_details("comments", ["C1", "C2", "C3"], db)
        summary = client.gather_comments_by_document("D1", db, resume=True)
    assert summary.resumed_ids == ("C3",)
    assert summary.collected_ids == ("C1", "C2")
    assert request.call_count == len(responses)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute(
            "SELECT DISTINCT docketId, commentOn, commentOnDocumentId FROM comments_detail"
        ).fetchall() == [("DK", "internal", "D1")]


def test_docket_resume_aggregates_resumed_records_across_documents(tmp_path):
    db = tmp_path / "out.db"
    responses = [
        detail("C1", docketId="DK", commentOn="internal-1", commentOnDocumentId="D1"),
        page(resource("D1", objectId="internal-1"), resource("D2", objectId="internal-2")),
        page(resource("C1")),
        page(resource("C2")),
        detail("C2"),
    ]
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=responses) as request,
    ):
        client.gather_details("comments", "C1", db)
        summary = client.gather_comments_by_docket("DK", db, resume=True)
    assert summary.resumed_ids == ("C1",)
    assert summary.collected_ids == ("C2",)
    assert request.call_count == len(responses)


def test_sqlite_builds_one_write_plan_for_many_batches(tmp_path):
    ids = ["C1", "C2", "C3"]
    db = tmp_path / "out.db"
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=[detail(item) for item in ids]),
        patch.object(sqlite, "table_fields", wraps=sqlite.table_fields) as inspect_table,
    ):
        client.gather_details("comments", ids, db, insert_every_n_rows=1)
    assert sum(call.args[1] == "comments_detail" for call in inspect_table.call_args_list) == 2


def test_resume_refreshes_legacy_placeholder_after_schema_migration(tmp_path):
    db = tmp_path / "legacy.db"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE dockets_detail (docketId TEXT NOT NULL UNIQUE)")
        conn.execute("INSERT INTO dockets_detail VALUES ('DK')")
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client, "get_request_json", return_value=detail("DK", title="saved")
        ) as request,
    ):
        summary = client.gather_details("dockets", "DK", db, resume=True)
        assert summary.collected_ids == ("DK",)
        assert client.gather_details("dockets", "DK", db, resume=True).resumed_ids == ("DK",)
    request.assert_called_once()


def test_docket_failure_keeps_resumed_ids_from_previous_document(tmp_path):
    db = tmp_path / "out.db"
    error = requests.HTTPError("second document failed")
    responses = [
        detail("C1", docketId="DK", commentOn="internal-1", commentOnDocumentId="D1"),
        page(resource("D1", objectId="internal-1"), resource("D2", objectId="internal-2")),
        page(resource("C1")),
        page(resource("C2")),
        error,
    ]
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=responses),
    ):
        client.gather_details("comments", "C1", db)
        with pytest.raises(requests.HTTPError) as caught:
            client.gather_comments_by_docket("DK", db, resume=True)
    assert caught.value is error
    failure = get_download_failure(error)
    assert failure is not None
    assert failure.failed_id == "C2"
    assert failure.summary.resumed_ids == ("C1",)
    assert failure.summary.collected_ids == ()


@pytest.mark.parametrize("stream_kind", ["details", "document", "docket"])
def test_stream_failure_identifies_failed_detail_and_preserves_original_error(stream_kind):
    error = missing()
    discovery = {
        "details": [],
        "document": [
            detail("D1", objectId="internal"),
            page(resource("C1"), resource("C2")),
        ],
        "docket": [
            page(resource("D1", objectId="internal")),
            page(resource("C1"), resource("C2")),
        ],
    }
    with (
        CommentsDownloader("demo") as client,
        patch.object(
            client, "get_request_json", side_effect=[*discovery[stream_kind], detail("C1"), error]
        ),
    ):
        if stream_kind == "details":
            stream = client.iter_details("comments", ["C1", "C2"], skip_missing=False)
        elif stream_kind == "document":
            stream = client.iter_comments_by_document("D1", skip_missing=False)
        else:
            stream = client.iter_comments_by_docket("DK", skip_missing=False)
        assert next(stream)["commentId"] == "C1"
        with pytest.raises(requests.HTTPError) as caught:
            next(stream)
    assert caught.value is error
    failure = get_download_failure(error)
    assert failure is not None
    assert failure.failed_id == "C2"
    assert failure.summary.collected_ids == ()

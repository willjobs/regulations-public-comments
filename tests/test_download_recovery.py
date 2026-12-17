import csv
import sqlite3
from unittest.mock import patch

import pytest
import requests
import responses
from responses import matchers

from regulations_public_comments import CommentsDownloader, InvalidResponseError, PaginationError

COMMENTS = "https://api.regulations.gov/v4/comments"


def resource(item_id, **attributes):
    return {"id": item_id, "attributes": attributes}


def page(item, total=1, last=True):
    return {"data": [item], "meta": {"totalElements": total, "lastPage": last}}


def read_csv(path):
    with path.open(encoding="utf8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_interrupted_header_refresh_preserves_latest_data_and_custom_fields(tmp_path):
    target = tmp_path / "comments.csv"
    target.write_text("commentId,title,curator\nA,old,verified\n", encoding="utf8")
    first = page(resource("A", title="new", curator="API value"), total=2, last=False)
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=[first, first]) as get,
        pytest.raises(PaginationError, match="added no new IDs"),
    ):
        client.gather_headers("comments", {}, csv_filename=target)
    assert get.call_count == 2
    assert [(row["commentId"], row["title"], row["curator"]) for row in read_csv(target)] == [
        ("A", "new", "verified")
    ]


def test_zero_limit_leaves_both_outputs_untouched(tmp_path):
    target = tmp_path / "comments.csv"
    original = b"commentId,title\nA,old\nA,new\n"
    target.write_bytes(original)
    db = tmp_path / "comments.db"
    with CommentsDownloader("demo") as client, patch.object(client, "get_request_json") as get:
        client.gather_headers("comment", {}, db_filename=db, csv_filename=target, max_items=0)
    get.assert_not_called()
    assert target.read_bytes() == original
    assert not db.exists()


@pytest.mark.parametrize("from_iterator", [False, True])
def test_interrupt_flushes_details_and_processes_ids_incrementally(tmp_path, from_iterator):
    target = tmp_path / "details.csv"
    with CommentsDownloader("demo") as client:

        def ids():
            yield "A"
            yield "A"
            assert get.call_count == 1
            if from_iterator:
                raise KeyboardInterrupt
            yield "B"

        with (
            patch.object(
                client,
                "get_request_json",
                side_effect=[{"data": resource("A")}, KeyboardInterrupt()],
            ) as get,
            pytest.raises(KeyboardInterrupt),
        ):
            client.gather_details("comments", ids(), csv_filename=target)
    assert [row["commentId"] for row in read_csv(target)] == ["A"]


@responses.activate
def test_generator_filters_are_reused_across_retries_and_pages(monkeypatch, tmp_path):
    monkeypatch.setattr("regulations_public_comments._http.time.sleep", lambda _: None)
    for page_number, status, payload in [
        ("1", 503, {}),
        ("1", 200, page(resource("A"), total=2, last=False)),
        ("2", 200, page(resource("B"), total=2)),
    ]:
        responses.get(
            COMMENTS,
            status=status,
            json=payload,
            match=[
                matchers.query_param_matcher(
                    {"filter[agencyId]": ["EPA", "FDA"], "page[number]": page_number},
                    strict_match=False,
                )
            ],
        )
    target = tmp_path / "comments.csv"
    with CommentsDownloader("demo") as client:
        client.gather_headers(
            "comments", {"filter[agencyId]": iter(["EPA", "FDA"])}, csv_filename=target
        )
    assert [row["commentId"] for row in read_csv(target)] == ["A", "B"]


def test_requests_require_regulations_gov_origin():
    with CommentsDownloader("demo") as client, patch.object(client._session, "get") as get:
        for url in ("http://api.regulations.gov/v4/comments", "https://example.invalid/comments"):
            with pytest.raises(ValueError, match="HTTPS origin"):
                client.get_request_json(url)
    get.assert_not_called()


@responses.activate
def test_redirect_stops_with_original_response():
    responses.get(COMMENTS, status=302, headers={"Location": "https://example.invalid/comments"})
    with CommentsDownloader("demo") as client, pytest.raises(requests.HTTPError) as caught:
        client.get_request_json(COMMENTS)
    assert caught.value.response.status_code == 302
    assert len(responses.calls) == 1


def test_invalid_attachment_reports_partial_summary(tmp_path):
    bad = {
        "data": resource("B"),
        "included": [{"type": "attachments", "attributes": {"fileFormats": [{}, 5]}}],
    }
    target = tmp_path / "details.csv"
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", side_effect=[{"data": resource("A")}, bad]),
        pytest.raises(InvalidResponseError, match="attachment fileFormats") as caught,
    ):
        client.gather_details("comments", ["A", "B"], csv_filename=target)
    assert caught.value.partial_summary.collected_ids == ("A",)
    assert caught.value.partial_summary.complete is False
    assert [row["commentId"] for row in read_csv(target)] == ["A"]


def test_csv_append_failure_rolls_back_and_reports_sqlite_commit(tmp_path):
    target = tmp_path / "comments.csv"
    db = tmp_path / "comments.db"
    with CommentsDownloader("demo") as client, patch.object(client, "get_request_json") as get:
        get.return_value = {"data": resource("A")}
        client.gather_details("comments", ["A"], db_filename=db, csv_filename=target)
        original = target.read_bytes()
        real_writer = csv.DictWriter

        def partial_writer(*args, **kwargs):
            writer = real_writer(*args, **kwargs)

            def fail(rows):
                writer.writerow(rows[0])
                args[0].write('"incomplete')
                raise OSError("disk full")

            writer.writerows = fail
            return writer

        get.return_value = {"data": resource("B")}
        with (
            patch(
                "regulations_public_comments._exports.csv.csv.DictWriter",
                side_effect=partial_writer,
            ),
            pytest.raises(OSError, match="disk full") as caught,
        ):
            client.gather_details("comments", ["B"], db_filename=db, csv_filename=target)
        assert "SQLite committed" in caught.value.__notes__[0]
        assert target.read_bytes() == original
        with sqlite3.connect(db) as conn:
            assert conn.execute(
                "SELECT commentId FROM comments_detail ORDER BY commentId"
            ).fetchall() == [("A",), ("B",)]
        client.gather_details("comments", ["B"], db_filename=db, csv_filename=target)
    assert [row["commentId"] for row in read_csv(target)] == ["A", "B"]


def test_quiet_headers_emit_no_progress_logs(tmp_path, caplog):
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", return_value=page(resource("A"))),
        caplog.at_level("INFO", logger="regulations_public_comments"),
    ):
        client.gather_headers("comments", {}, csv_filename=tmp_path / "out.csv", verbose=False)
    assert not caplog.records


def test_failed_csv_replacement_preserves_legacy_file(tmp_path):
    target = tmp_path / "comments.csv"
    original = b"commentId,title,userColumn\nA,old,verified\n"
    target.write_bytes(original)
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", return_value=page(resource("A", title="new"))),
        patch(
            "regulations_public_comments._exports.csv.Path.replace", side_effect=OSError("denied")
        ),
        pytest.raises(OSError, match="denied"),
    ):
        client.gather_headers("comment", {}, csv_filename=target)
    assert target.read_bytes() == original
    assert list(tmp_path.iterdir()) == [target]


def test_sqlite_batch_rolls_back_when_second_row_fails(tmp_path):
    target = tmp_path / "comments.db"
    with CommentsDownloader("demo") as client, patch.object(client, "get_request_json") as get:
        get.return_value = {"data": resource("existing")}
        client.gather_details("comments", ["existing"], db_filename=target)
        with sqlite3.connect(target) as conn:
            conn.execute(
                """CREATE TRIGGER reject_bad BEFORE INSERT ON comments_detail
                WHEN NEW.commentId = 'B' BEGIN SELECT RAISE(ABORT, 'rejected'); END"""
            )
        get.side_effect = [{"data": resource(item)} for item in ["A", "B"]]
        with pytest.raises(sqlite3.IntegrityError, match="rejected"):
            client.gather_details("comments", ["A", "B"], db_filename=target)
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT commentId FROM comments_detail").fetchall() == [("existing",)]


def test_invalid_page_metadata_identifies_endpoint_and_page(tmp_path):
    bad = page(resource("A"), last="false")
    with (
        CommentsDownloader("demo") as client,
        patch.object(client, "get_request_json", return_value=bad),
        pytest.raises(InvalidResponseError, match=r"/comments page 1 \(meta.lastPage\)"),
    ):
        client.gather_headers("comments", {}, csv_filename=tmp_path / "out.csv")


def test_get_ids_rejects_truncated_quoted_id(tmp_path):
    target = tmp_path / "comments.csv"
    target.write_text('commentId\n"C-1', encoding="utf8")
    with CommentsDownloader("demo") as client, pytest.raises(ValueError, match="Malformed CSV"):
        client.get_ids_from_csv(target, "comments")


@pytest.mark.parametrize(
    "params", ["include=attachments", b"include=attachments", [("include", "attachments")]]
)
@responses.activate
def test_raw_detail_query_accepts_requests_parameter_formats(params):
    endpoint = f"{COMMENTS}/A"
    responses.get(
        endpoint,
        json={"data": resource("A")},
        match=[matchers.query_param_matcher({"include": "attachments"})],
    )
    with CommentsDownloader("demo") as client:
        assert client.get_request_json(endpoint, params=params) == {"data": resource("A")}

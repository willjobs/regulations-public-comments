import csv
import hashlib
import json
import pickle
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote
from xml.sax.saxutils import escape

import pytest
import requests

from regulations_public_comments import (
    CommentsDownloader,
    DownloaderError,
    IncompleteDownloadError,
    InvalidResponseError,
    MirrulationsDownloader,
    _mirror_downloader,
    get_download_failure,
)
from regulations_public_comments._mirrulations import MIRROR, Mirror, mirror_file, sample_order
from regulations_public_comments.cli import main

FIXTURE = json.loads((Path(__file__).parent / "fixtures/mirror_archive.json").read_bytes())
EXPECTED = FIXTURE["expected"]
DOCKET = FIXTURE["docket"]
DOCUMENT, NOTICE = FIXTURE["documents"]
BROKEN = EXPECTED["unreadableIds"][0]
MARKED = EXPECTED["markedUnavailableIds"][0]
MISSING = sorted([BROKEN, MARKED], key=sample_order)


def key(name, docket=DOCKET, folder="comments"):
    agency = docket.replace("_", "-").partition("-")[0]
    return f"raw-data/{agency}/{docket}/text-{docket}/{folder}/{name}.json"


def body(comment_id, **attributes):
    return json.dumps({"data": {"id": comment_id, "attributes": attributes}})


class FakeArchive(Mirror):
    """Serve a set of files as the S3 bucket does, without a network."""

    def __init__(self, files=None, *, page=5):
        super().__init__()
        self.files = (
            {item["key"]: item["body"] for item in FIXTURE["files"]} if files is None else files
        )
        self.modified = {item["key"]: item["lastModified"] for item in FIXTURE["files"]}
        self.page = page
        self.fetched = []
        # Errors to raise, one for each attempt on a key.
        self.failures = {}

    def get(self, url, params=None, limit=None):
        if params is not None:
            keys = sorted(k for k in self.files if k.startswith(params["prefix"]))
            start = int(params.get("continuation-token", 0))
            more = start + self.page < len(keys)
            contents = "".join(
                f"<Contents><Key>{escape(k)}</Key><Size>{len(self.files[k])}</Size>"
                f"<ETag>{hashlib.md5(self.files[k].encode()).hexdigest()}</ETag>"
                f"<LastModified>{self.modified.get(k, '')}</LastModified></Contents>"
                for k in keys[start : start + self.page]
            )
            token = f"<NextContinuationToken>{start + self.page}</NextContinuationToken>"
            return (
                '<?xml version="1.0"?><ListBucketResult '
                'xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<IsTruncated>{str(more).lower()}</IsTruncated>{token if more else ''}"
                f"{contents}</ListBucketResult>"
            ).encode()
        name = unquote(url.removeprefix(f"{MIRROR}/"))
        self.fetched.append(name)
        if self.failures.get(name):
            raise self.failures[name].pop(0)
        return self.files[name].encode()


def downloader(archive=None, **options):
    client = MirrulationsDownloader(**options)
    client._mirror = archive or FakeArchive()
    return client


@pytest.fixture(autouse=True)
def pauses(monkeypatch):
    waited = []
    monkeypatch.setattr(_mirror_downloader, "_pause", lambda _, seconds: waited.append(seconds))
    return waited


def ids(rows):
    return [row["commentId"] for row in rows]


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def query(database, sql):
    with closing(sqlite3.connect(database)) as db:
        return db.execute(sql).fetchall()


def synthetic(count, docket="SYN-2025-0001"):
    return {
        key(f"{docket}-{n:04d}", docket): body(f"{docket}-{n:04d}", comment=str(n))
        for n in range(count)
    }


def test_docket_matches_the_shared_expectations(caplog):
    with downloader() as client:
        rows = list(client.iter_comments_by_docket(DOCKET))
    assert ids(rows) == EXPECTED["docketIds"]
    assert not set(EXPECTED["withdrawnIds"]) & set(ids(rows))
    assert f"Missing detail IDs: {', '.join(MISSING)}" in caplog.text
    assert not any(name.endswith("_UNAVAILABLE") for name in client._mirror.fetched)
    by_id = {row["commentId"]: row for row in rows}
    for comment_id, text in EXPECTED["text"].items():
        assert by_id[comment_id]["comment"] == text
    assert by_id["SYN-2025-0009-0007"]["commentOnDocumentId"] == DOCUMENT


def test_reading_order_is_by_digest():
    with downloader() as client:
        files = client._list_comment_files(DOCKET)
    listed = [name for name in files if files[name]]
    assert [name for name in files if not files[name]] == EXPECTED["markedUnavailableIds"]
    assert listed == EXPECTED["readingOrder"] == sorted(listed, key=sample_order)


@pytest.mark.parametrize("document_id", EXPECTED["documentIds"])
def test_document_matches_the_shared_expectations(document_id, tmp_path):
    with downloader() as client:
        summary = client.gather_comments_by_document(document_id, csv_filename=tmp_path / "d.csv")
    assert list(summary.collected_ids) == EXPECTED["documentIds"][document_id]
    assert list(summary.missing_ids) == MISSING
    assert not summary.complete
    assert ids(read_csv(tmp_path / "d.csv")) == EXPECTED["documentIds"][document_id]


def api_downloader(archive):
    """An API downloader that answers with the newest copy of each resource in the fixture."""
    newest = {
        "SYN-2025-0009-0004": "(1)",
        "SYN-2025-0009-0012": "(10)",
        "SYN-2025-0009-0014": "(2)",
    }
    bodies = {
        name: json.loads(archive.files[key(name + newest.get(name, ""))])
        for name in EXPECTED["documentIds"][DOCUMENT]
    }

    def request(endpoint, params=None, **_):
        name = endpoint.rsplit("/", 1)[-1]
        if name == DOCUMENT:
            return json.loads(archive.files[key(DOCUMENT, folder="documents")])
        if name == "documents":
            document = json.loads(archive.files[key(DOCUMENT, folder="documents")])["data"]
            return {"data": [document], "meta": {"totalElements": 1, "lastPage": True}}
        if name == "comments":
            return {
                "data": [{"id": n, "attributes": {}} for n in bodies],
                "meta": {"totalElements": len(bodies), "lastPage": True},
            }
        return bodies[name]

    client = CommentsDownloader("demo")
    client.get_request_json = request
    return client


@pytest.mark.parametrize("scope", ["document", "docket"])
def test_rows_equal_the_api_downloader(scope):
    archive = FakeArchive()
    argument = DOCUMENT if scope == "document" else DOCKET
    with api_downloader(archive) as api, downloader(archive) as mirror:
        expected = list(getattr(api, f"iter_comments_by_{scope}")(argument))
        rows = {r["commentId"]: r for r in getattr(mirror, f"iter_comments_by_{scope}")(argument)}
    assert ids(expected) == EXPECTED["documentIds"][DOCUMENT]
    for row in expected:
        assert rows[row["commentId"]] == row
        assert list(rows[row["commentId"]]) == list(row)
    assert rows["SYN-2025-0009-0008"]["attachmentLinks"].endswith("attachment_1.pdf")
    assert "attachments" not in rows["SYN-2025-0009-0003"]


def test_exports_have_the_api_columns_and_reruns_do_not_duplicate(tmp_path):
    db = tmp_path / "comments.db"
    archive = FakeArchive()
    with api_downloader(archive) as api:
        api.gather_comments_by_document(DOCUMENT, tmp_path / "api.db", tmp_path / "api.csv")
    with downloader(archive) as client:
        for _ in range(2):
            client.gather_comments_by_document(DOCUMENT, db, tmp_path / "mirror.csv")
    api_rows = read_csv(tmp_path / "api.csv")
    mirror_rows = read_csv(tmp_path / "mirror.csv")
    assert list(mirror_rows[0]) == list(api_rows[0])
    # CSV exports append, as they do for the API.
    assert mirror_rows == api_rows * 2
    for table in ("comments_detail", "comments_header", "documents_header"):
        columns = f"PRAGMA table_info({table})"
        assert query(db, columns) == query(tmp_path / "api.db", columns)
    fields = "commentId, comment, docketId, commentOn, commentOnDocumentId, rawAttributes"
    saved = f"SELECT {fields} FROM comments_detail ORDER BY commentId"
    assert query(db, saved) == query(tmp_path / "api.db", saved)


def test_resume_reuses_saved_rows_and_retries_missing_ones(tmp_path):
    db = tmp_path / "comments.db"
    archive = FakeArchive()
    with downloader(archive) as client:
        first = client.gather_comments_by_document(NOTICE, db)
        archive.fetched.clear()
        second = client.gather_comments_by_document(NOTICE, db, resume=True)
        assert key(first.collected_ids[0]) not in archive.fetched
        third = client.gather_comments_by_docket(DOCKET, db, resume=True)
        with pytest.raises(ValueError, match="resume"):
            client.gather_comments_by_docket(DOCKET, db, tmp_path / "a.csv", resume=True)
    assert second.resumed_ids == first.collected_ids == tuple(EXPECTED["documentIds"][NOTICE])
    assert second.collected_ids == () and second.missing_ids == first.missing_ids
    assert third.resumed_ids == first.collected_ids
    assert len(third.collected_ids) == len(EXPECTED["docketIds"]) - 1


def test_docket_downloads_fill_missing_parents_from_documents(caplog):
    docket = "SYN-2025-0001"
    files = {
        key(f"{docket}-0001", docket): body(f"{docket}-0001", commentOnDocumentId="SYN-D-1"),
        key(f"{docket}-0002", docket): body(f"{docket}-0002", commentOn="unknown"),
        key("SYN-D-1", docket, "documents"): body("SYN-D-1", objectId="obj"),
        key("SYN-D-2", docket, "documents"): "broken",
    }
    with downloader(FakeArchive(files)) as client:
        rows = {row["commentId"]: row for row in client.iter_comments_by_docket(docket)}
    assert rows[f"{docket}-0001"]["commentOn"] == "obj"
    assert "commentOnDocumentId" not in rows[f"{docket}-0002"]
    assert {row["docketId"] for row in rows.values()} == {docket}
    assert "Could not read document SYN-D-2" in caplog.text
    # The documents are read once, however many comments lack a parent.
    assert client._mirror.fetched.count(key("SYN-D-1", docket, "documents")) == 1


def marker(comment_id, docket="SYN-2025-0001", copy=""):
    return key(comment_id, docket).removesuffix(".json") + f"{copy}_UNAVAILABLE"


def test_marked_comments_are_missing_without_being_read(pauses, tmp_path):
    docket = "SYN-2025-0001"
    # Far more markers than the failure floor, and one beside a readable copy.
    files = synthetic(1)
    files |= {
        marker(f"{docket}-{n:04d}", copy="(1)" if n % 2 else ""): "HTTP 502" for n in range(40)
    }
    archive = FakeArchive(files, page=1000)
    with downloader(archive) as client:
        summary = client.gather_comments_by_docket(docket, csv_filename=tmp_path / "a.csv")
        with pytest.raises(IncompleteDownloadError, match="could not read"):
            list(client.iter_comments_by_docket(docket, skip_missing=False))
    assert summary.collected_ids == (f"{docket}-0000",)
    assert len(summary.missing_ids) == 39 and not summary.complete
    assert set(archive.fetched) == {key(f"{docket}-0000", docket)}
    assert pauses == []


def test_a_docket_with_only_markers_is_incomplete(tmp_path, caplog):
    docket = "SYN-2025-0001"
    archive = FakeArchive({marker(f"{docket}-0000"): "HTTP 502"})
    with downloader(archive) as client:
        summary = client.gather_comments_by_docket(docket, csv_filename=tmp_path / "a.csv")
        assert list(client.iter_comments_by_docket(docket)) == []
    assert summary.missing_ids == (f"{docket}-0000",) and not summary.complete
    assert f"Missing detail IDs: {docket}-0000" in caplog.text
    assert archive.fetched == []


def test_resume_counts_a_saved_comment_that_is_now_marked(tmp_path):
    docket = "SYN-2025-0001"
    name = f"{docket}-0000"
    db = tmp_path / "a.db"
    with downloader(FakeArchive(synthetic(1))) as client:
        client.gather_comments_by_docket(docket, db)
    with downloader(FakeArchive({marker(name): "HTTP 502"})) as client:
        summary = client.gather_comments_by_docket(docket, db, resume=True)
    assert summary.resumed_ids == (name,) and summary.complete


@pytest.mark.parametrize("docket", ["EPA_FRDOC_0001", "EPA-HQ-OAR-2004-0082"])
def test_attachment_urls_use_the_downloader_folder(docket):
    source = "https://downloads.regulations.gov/x/attachment_1.pdf"
    url, name = mirror_file(f"{docket}-0001", source)
    assert name == "attachment_1.pdf"
    assert url == (
        f"{MIRROR}/raw-data/EPA/{docket}/binary-{docket}/comments_attachments/"
        f"{docket}-0001_attachment_1.pdf"
    )
    assert mirror_file(f"{docket}-0001", source, docket=docket, agency="EPA")[0] == url


@pytest.mark.parametrize("comment", ["../A-1", "A/B-1", "A__B-1", "_A-1", "A_-1", "A B-1", "A-1\n"])
def test_attachment_ids_are_validated(comment):
    with pytest.raises(ValueError, match="layout"):
        mirror_file(comment, "https://downloads.regulations.gov/x/attachment_1.pdf")


def test_retries_use_backoff(pauses):
    archive = FakeArchive(synthetic(3))
    name = key("SYN-2025-0001-0001", "SYN-2025-0001")
    archive.failures[name] = [requests.ConnectionError("reset"), requests.Timeout("slow")]
    with downloader(archive) as client:
        rows = list(client.iter_comments_by_docket("SYN-2025-0001", skip_missing=False))
    assert len(rows) == 3
    assert pauses == [1, 2]
    assert archive.fetched.count(name) == 3


@pytest.mark.parametrize("broken", ["not json", '{"data": {"id": "OTHER", "attributes": {}}}'])
def test_one_unreadable_copy_hides_the_comment(broken):
    files = synthetic(2)
    files[key("SYN-2025-0001-0000(1)", "SYN-2025-0001")] = broken
    with downloader(FakeArchive(files)) as client:
        assert ids(client.iter_comments_by_docket("SYN-2025-0001")) == ["SYN-2025-0001-0001"]
        with pytest.raises(IncompleteDownloadError, match="0000") as raised:
            list(client.iter_comments_by_docket("SYN-2025-0001", skip_missing=False))
    assert get_download_failure(raised.value).failed_id == "SYN-2025-0001-0000"


def test_withdrawal_wins_a_tie():
    name = "SYN-2025-0001-0000"
    files = {
        key(name, "SYN-2025-0001"): body(name, modifyDate="2025-01-01", withdrawn=True),
        key(f"{name}(1)", "SYN-2025-0001"): body(name, modifyDate="2025-01-01", withdrawn=False),
    }
    with downloader(FakeArchive(files)) as client:
        assert list(client.iter_comments_by_docket("SYN-2025-0001")) == []


@pytest.mark.parametrize("count,failing", [(400, 400), (3, 3)])
def test_many_failures_stop_the_download(count, failing, tmp_path):
    files = synthetic(count)
    for name in sorted(files)[:failing]:
        files[name] = "broken"
    with downloader(FakeArchive(files, page=1000), threads=4) as client:
        with pytest.raises(IncompleteDownloadError, match="could not read") as raised:
            client.gather_comments_by_docket("SYN-2025-0001", csv_filename=tmp_path / "a.csv")
        assert len(client._mirror.fetched) < 4 * 100
    assert raised.value.partial_summary.missing_ids
    assert not (tmp_path / "a.csv").exists()


def test_stopped_download_keeps_readable_rows(tmp_path):
    files = synthetic(100)
    order = sorted(files, key=lambda name: sample_order(Path(name).stem))
    for name in order[10:]:
        files[name] = "broken"
    with downloader(FakeArchive(files, page=1000)) as client:
        with pytest.raises(IncompleteDownloadError) as raised:
            client.gather_comments_by_docket("SYN-2025-0001", csv_filename=tmp_path / "a.csv")
    assert len(read_csv(tmp_path / "a.csv")) == 10
    assert len(raised.value.partial_summary.collected_ids) == 10


def test_reads_stay_within_a_window():
    archive = FakeArchive(synthetic(100), page=1000)
    with downloader(archive, threads=3) as client:
        for count, _ in enumerate(client.iter_comments_by_docket("SYN-2025-0001"), 1):
            assert len(archive.fetched) <= count + 6
    assert count == 100


def test_closing_early_cancels_pending_reads():
    archive = FakeArchive(synthetic(100), page=1000)
    with downloader(archive, threads=2) as client:
        rows = client.iter_comments_by_docket("SYN-2025-0001")
        next(rows)
        rows.close()
    assert len(archive.fetched) <= 5


def test_closing_interrupts_a_retry_wait(monkeypatch):
    waiting = threading.Event()

    def pause(cancelled, _):
        waiting.set()
        # Fails the test rather than hanging it if closing never cancels.
        assert cancelled.wait(30)
        raise _mirror_downloader.CancelledError

    monkeypatch.setattr(_mirror_downloader, "_pause", pause)
    files = synthetic(2)
    second = sorted(files, key=lambda name: sample_order(Path(name).stem))[1]
    archive = FakeArchive(files)
    archive.failures[second] = [requests.ConnectionError("down")] * 4
    with downloader(archive) as client:
        rows = client.iter_comments_by_docket("SYN-2025-0001")
        next(rows)
        assert waiting.wait(30)
        rows.close()
    assert archive.fetched.count(second) == 1


def test_consumer_errors_cancel_pending_reads():
    archive = FakeArchive(synthetic(50), page=1000)
    with downloader(archive, threads=2) as client:
        with patch.object(CommentsDownloader, "_output_data", side_effect=OSError("disk full")):
            with patch.object(_mirror_downloader, "DETAIL_BATCH_SIZE", 1):
                with pytest.raises(OSError, match="disk full"):
                    client.gather_comments_by_docket("SYN-2025-0001", db_filename=":memory:")
    assert len(archive.fetched) <= 5


@pytest.mark.parametrize(
    "method,identifier",
    [
        ("docket", "SYN-2025-000"),
        ("docket", "SYN-2025-9999"),
        ("document", "SYN-2025-0009-000"),
        ("document", "SYN-2025-9999-0001"),
    ],
)
def test_unknown_ids_raise_without_writing(method, identifier, tmp_path):
    with downloader() as client:
        with pytest.raises(DownloaderError, match="can lag behind.*API source"):
            getattr(client, f"gather_comments_by_{method}")(
                identifier, tmp_path / "a.db", tmp_path / "a.csv"
            )
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("identifier", ["", "../x", "A B", "A/B", "A-1\n", "A--1", None])
def test_invalid_ids_are_rejected_before_any_request(identifier):
    archive = FakeArchive()
    with downloader(archive) as client:
        for method in (client.iter_comments_by_docket, client.iter_comments_by_document):
            with pytest.raises(ValueError, match="Invalid"):
                next(method(identifier))
    assert archive.fetched == []


def test_underscore_ids_use_the_agency_folder():
    docket = "EPA_FRDOC_0001"
    files = synthetic(1, docket)
    assert next(iter(files)).startswith("raw-data/EPA/EPA_FRDOC_0001/")
    files[key(f"{docket}-0001", docket, "documents")] = body(f"{docket}-0001", objectId="obj")
    with downloader(FakeArchive(files)) as client:
        assert ids(client.iter_comments_by_docket(docket)) == [f"{docket}-0000"]
        assert list(client.iter_comments_by_document(f"{docket}-0001")) == []


@pytest.mark.parametrize(
    "document,error",
    [("broken", IncompleteDownloadError), (None, InvalidResponseError)],
)
def test_unusable_documents_are_reported(document, error):
    files = {key(DOCUMENT, folder="documents"): document or body(DOCUMENT)}
    with downloader(FakeArchive(files)) as client:
        with pytest.raises(error):
            list(client.iter_comments_by_document(DOCUMENT))


@pytest.mark.parametrize(
    "response,error",
    [
        (requests.ConnectionError("down"), IncompleteDownloadError),
        (b'<!DOCTYPE a [<!ENTITY b "c">]><ListBucketResult/>', InvalidResponseError),
    ],
)
def test_listing_failures_are_package_errors(response, error, pauses):
    with downloader() as client:
        options = {"side_effect": response} if isinstance(response, Exception) else {}
        options = options or {"return_value": response}
        with patch.object(client._mirror, "get", **options):
            with pytest.raises(error):
                list(client.iter_comments_by_docket(DOCKET))
    assert pauses == [1, 2, 4]


def test_threads_are_validated_and_sessions_released():
    with pytest.raises(ValueError, match="threads"):
        MirrulationsDownloader(threads=0)
    mirror = Mirror()
    session = mirror._session()
    with patch.object(session, "close") as close:
        mirror.close()
    close.assert_called_once()
    assert mirror._session() is not session
    assert isinstance(pickle.loads(pickle.dumps(mirror)), Mirror)


@pytest.fixture
def archive(monkeypatch, tmp_path):
    fake = FakeArchive()
    monkeypatch.setattr(Mirror, "get", lambda _, *args, **kwargs: fake.get(*args, **kwargs))
    monkeypatch.delenv("REGULATIONS_GOV_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    return fake


@pytest.mark.parametrize("target,argument", [("docket", DOCKET), ("document", DOCUMENT)])
def test_cli_needs_no_key_and_reports_missing_comments(target, argument, archive, capsys):
    assert main(["--source", "mirrulations", f"--{target}", argument]) == 1
    assert f"Missing detail IDs: {', '.join(MISSING)}" in capsys.readouterr().out
    expected = EXPECTED["docketIds"] if target == "docket" else EXPECTED["documentIds"][argument]
    assert ids(read_csv(f"{argument}.csv")) == expected


def test_cli_completes_and_downloads_attachments(archive):
    del archive.files[key(BROKEN)]
    del archive.files[f"{key(MARKED).removesuffix('.json')}_UNAVAILABLE"]
    with patch(
        "regulations_public_comments.cli.download_attachments",
        return_value={"saved": 1, "failed": 0},
    ) as attachments:
        args = ["--source", "mirrulations", "--docket", DOCKET, "--attachments-dir", "files"]
        assert main(args) == 0
    assert len(list(attachments.call_args.args[0])) == len(EXPECTED["docketIds"])


def test_cli_reports_an_unknown_docket(archive, capsys):
    assert main(["--source", "mirrulations", "--docket", "SYN-1999-0001"]) == 1
    assert "use the API source" in capsys.readouterr().err
    assert not Path("SYN-1999-0001.csv").exists()


def test_cli_still_requires_a_key_for_the_api(archive):
    with pytest.raises(SystemExit) as error:
        main(["--source", "api", "--docket", DOCKET])
    assert error.value.code == 2

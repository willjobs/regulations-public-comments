"""Offline checks for acquisition dates and aggregate eligibility."""

import hashlib
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from refresh_discovery import activity_counts, rankings  # noqa: E402


def header_page(rows, params):
    """Answer a comment header listing the way the API paginates one query window."""
    size, number = params.get("page[size]", 250), params.get("page[number]", 1)
    start = size * (number - 1)
    return {
        "data": rows[start : start + size],
        "meta": {
            "totalElements": len(rows),
            "lastPage": start + size >= len(rows),
            "pageNumber": number,
        },
    }


def synthetic_headers(count, *, start=0):
    return [
        {
            "id": f"SYN-{index}",
            "attributes": {
                "lastModifiedDate": "2026-12-20T00:00:00Z",
                "postedDate": f"2026-11-{1 + index % 3:02}T05:00:00Z",
            },
        }
        for index in range(start, start + count)
    ]


class HeaderApi:
    def __init__(self, rows, total=None):
        self.rows, self.total = rows, total
        self.queries = []

    def get_request_json(self, _endpoint, params, **_kwargs):
        self.queries.append(params)
        page = header_page(self.rows, params)
        if self.total is not None and params.get("page[size]") == 5:
            page["meta"]["totalElements"] = self.total
        return page


def test_activity_uses_complete_utc_days():
    def posted(timestamp):
        return {"attributes": {"postedDate": timestamp}}

    history, recent, prior = activity_counts(
        [
            posted("2026-12-21T00:00:00Z"),
            posted("2026-12-20T23:59:59Z"),
            posted("2026-12-13T19:00:00-05:00"),
            posted("2026-12-13T23:59:59Z"),
            posted("2026-12-07T00:00:00Z"),
            posted("2026-12-06T23:59:59Z"),
        ],
        date(2026, 12, 21),
    )
    assert len(history) == 30
    assert (recent, prior) == (2, 2)
    assert activity_counts([posted("unavailable")], date(2026, 12, 21)) == (None, None, None)


def test_rankings_handle_nulls_and_zero_baselines():
    entries = [
        {"id": "B", "recent": 25, "prior": 0, "analyzable": 99, "repeated": 90},
        {
            "id": "A",
            "coverage": "complete",
            "recent": 25,
            "prior": 0,
            "analyzable": 100,
            "repeated": 10,
        },
        {"id": "C", "coverage": "complete", "recent": None, "prior": None, "effectiveTopics": 2},
        {"id": "D", "recent": 70, "prior": 56},
    ]
    result = rankings(entries)
    assert [item["id"] for item in result["active"]] == ["D", "A", "B"]
    assert [item["id"] for item in result["emerging"]] == ["A", "B"]
    assert result["emerging"][0]["growth"] is None
    assert result["repeated"][0]["repeatShare"] == 0.1
    assert len(result["repeated"]) == 1
    assert result["diverse"][0]["id"] == "C"


def test_collection_resumes_and_reconciles_complete_inventory(monkeypatch):
    import sqlite3
    import time
    from contextlib import closing
    from types import SimpleNamespace

    import refresh_discovery as pipeline
    import requests

    scope = "SYN-2025-0001-0001"
    first = {"id": "C-01", "attributes": {"lastModifiedDate": "2026-12-20"}}
    second = {"id": "C-02", "attributes": {"lastModifiedDate": "2026-12-20"}}
    inventory = [first, second]
    calls = []
    limit_reached = True

    class Client:
        budget = SimpleNamespace(limit=100, used=0, deadline=time.monotonic() + 120)

        def _fetch_detail(self, _collection, key, *_args, **_kwargs):
            calls.append(key)
            if key == "C-02" and limit_reached:
                response = requests.Response()
                response.status_code = 429
                raise requests.HTTPError(response=response)
            return {"commentId": key, "comment": "Repeated fictional comment."}

    def metadata(_api, _candidate, _today):
        return len(inventory), [{"attributes": {"postedDate": "2026-12-20T00:00:00Z"}}]

    monkeypatch.setattr(
        pipeline,
        "initial_candidates",
        lambda *_: [
            {"id": scope, "objectId": "internal", "scope": "document", "title": "Synthetic"}
        ],
    )
    monkeypatch.setattr(pipeline, "activity_inventory", metadata)
    monkeypatch.setattr(pipeline, "comment_headers", lambda *_: inventory)
    with closing(sqlite3.connect(":memory:")) as db:
        partial = pipeline.refresh(Client(), db, date(2026, 12, 21), None)
        assert partial["categories"]["active"][0]["coverage"] == "partial"
        assert db.execute("SELECT id FROM records").fetchall() == [("C-01",)]
        limit_reached = False
        complete = pipeline.refresh(Client(), db, date(2026, 12, 22), None)
        assert complete["categories"]["active"][0]["coverage"] == "complete"
        assert calls == ["C-01", "C-02", "C-02"]

        inventory[:] = [{"id": "C-02", "attributes": {"lastModifiedDate": "2026-12-22"}}]
        pipeline.refresh(Client(), db, date(2026, 12, 23), None)
        assert db.execute("SELECT id, revision FROM records").fetchall() == [("C-02", "2026-12-22")]
        assert calls[-1] == "C-02"


def test_text_metrics_exclude_blank_and_withdrawn_records():
    import json
    import sqlite3
    import time
    from contextlib import closing

    from refresh_discovery import analyze, schema

    rows = [
        {"commentId": "C-01", "comment": "Repeated fictional comment"},
        {"commentId": "C-02", "comment": "Repeated fictional comment"},
        {"commentId": "C-03", "comment": "  "},
        {"commentId": "C-04", "comment": "Repeated fictional comment", "withdrawn": True},
        {"commentId": "C-05", "comment": "Different wording"},
    ]
    with closing(sqlite3.connect(":memory:")) as db:
        schema(db)
        db.executemany(
            "INSERT INTO records VALUES (?, ?, ?, ?)",
            [("scope", row["commentId"], "recent", json.dumps(row)) for row in rows],
        )
        metrics = analyze(db, "scope", None, time.monotonic() + 10)
    assert metrics["analyzable"] == 3
    assert metrics["repeated"] == 2
    assert metrics["distinct"] == 2
    assert metrics["missingInlineText"] == metrics["withdrawn"] == 1


def test_restore_rejects_a_corrupt_newer_checkpoint(tmp_path, monkeypatch):
    import io
    import json
    import sqlite3
    import zipfile
    from contextlib import closing

    import discovery_assets
    from refresh_discovery import file_digest, schema

    database = tmp_path / "original.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        schema(db)
    feed = {
        "schemaVersion": 1,
        "generatedAt": "2026-12-21T00:00:00Z",
        "candidateCount": 1,
        "categories": dict.fromkeys(("active", "emerging", "repeated", "diverse"), []),
    }
    (tmp_path / "source.json").write_text(json.dumps(feed), encoding="utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.write(database, "state/discovery.sqlite3")
        archive.write(tmp_path / "source.json", "discovery.json")
        archive.writestr(
            "state/manifest.json",
            json.dumps(
                {
                    "schemaVersion": 1,
                    "generatedAt": feed["generatedAt"],
                    "size": database.stat().st_size,
                    "sha256": file_digest(database),
                    "feedSha256": file_digest(tmp_path / "source.json"),
                }
            ),
        )
    repo = "example/synthetic"
    artifacts = [
        {
            "id": key,
            "expired": False,
            "size_in_bytes": 1000,
            "created_at": str(key),
            "workflow_run": {"id": key, "head_branch": "master"},
        }
        for key in (1, 2)
    ]

    def github(path):
        if "/artifacts?" in path:
            return json.dumps({"artifacts": artifacts}).encode()
        if path.endswith("/docs.yml"):
            return b'{"id": 99}'
        if "/runs/" in path:
            return json.dumps(
                {
                    "id": int(path.rsplit("/", 1)[-1]),
                    "status": "completed",
                    "workflow_id": 99,
                    "event": "schedule",
                    "head_repository": {"full_name": repo},
                    "head_branch": "master",
                }
            ).encode()
        return b"corrupt" if path.endswith("/2/zip") else buffer.getvalue()

    monkeypatch.setenv("GITHUB_REPOSITORY", repo)
    monkeypatch.setenv("GITHUB_RUN_ID", "3")
    monkeypatch.setattr(discovery_assets, "github", github)
    directory, destination = tmp_path / "state", tmp_path / "discovery.json"
    discovery_assets.restore(directory, destination)
    assert json.loads(destination.read_bytes()) == feed
    assert file_digest(directory / "discovery.sqlite3") == file_digest(database)


def test_topic_cadence_reuses_identical_inputs_and_defers_small_changes():
    import hashlib
    import json
    import sqlite3
    import time
    from contextlib import closing
    from datetime import UTC, datetime

    from refresh_discovery import analyze, schema

    rows = [{"commentId": str(i), "comment": f"Record describes {i} locations."} for i in range(50)]
    inputs = {row["commentId"]: hashlib.sha256(row["comment"].encode()).hexdigest() for row in rows}
    previous = {"topicCount": 2, "assigned": 50, "effectiveTopics": 2}
    now = datetime.now(UTC).isoformat()
    with closing(sqlite3.connect(":memory:")) as db:
        schema(db)
        db.executemany(
            "INSERT INTO records VALUES (?, ?, ?, ?)",
            [("scope", row["commentId"], "recent", json.dumps(row)) for row in rows],
        )
        db.execute(
            "INSERT INTO topic_runs VALUES (?, ?, ?, ?)",
            ("scope", now, json.dumps(inputs), json.dumps(previous)),
        )
        # These paths must not call the provider.
        reused = analyze(db, "scope", object(), time.monotonic() + 10)
        assert reused["effectiveTopics"] == 2
        assert reused["topicAnalyzedAt"] == now
        replacement = {"commentId": "0", "comment": "A different fictional message"}
        db.execute(
            "UPDATE records SET row=? WHERE scope='scope' AND id='0'", (json.dumps(replacement),)
        )
        deferred = analyze(db, "scope", object(), time.monotonic() + 10)
        assert deferred["topicDeferred"]
        assert deferred["effectiveTopics"] is None
        assert db.execute("SELECT fit FROM topic_runs").fetchone() == (now,)


def test_automatic_featured_prepares_reuses_and_retires_snapshot(tmp_path, monkeypatch):
    import json
    import sqlite3
    from contextlib import closing

    import automatic_featured
    from refresh_discovery import schema

    fixtures = Path(__file__).resolve().parents[1] / "web/tests/fixtures"
    snapshot = json.loads((fixtures / "snapshot.json").read_bytes())
    source_total = 6452
    snapshot["dataset"]["provenance"]["sourceTotal"] = source_total
    scope = "SYN-2025-0001-0001"
    summary = {
        "text": "The agency requests input about water monitoring.",
        "url": "https://www.regulations.gov/docket/SYN-2025-0001",
    }
    calls = []

    def prepare_rows(document, title, limit, rows, provider, **kwargs):
        calls.append((document, title, limit, kwargs["reconciled"]))
        assert kwargs["source_total"] == source_total
        assert len(rows) == limit
        assert rows[0]["comment"] == "See attached.\n\nSynthetic attachment body."
        return snapshot

    monkeypatch.setattr(automatic_featured, "MiniLMProvider", lambda _: object())
    monkeypatch.setattr(automatic_featured, "prepare_rows", prepare_rows)
    scopes = tmp_path / "scopes.json"
    scopes.write_text(
        json.dumps(
            [
                {
                    "id": scope,
                    "total": source_total,
                    "sampleLimit": 30,
                    "officialSummary": summary,
                    "title": snapshot["dataset"]["title"],
                    "agency": "SYN",
                }
            ]
        ),
        encoding="utf-8",
    )
    database, prior, current = (
        tmp_path / name for name in ("state.db", "prior.zip", "featured.zip")
    )
    with closing(sqlite3.connect(database)) as db:
        schema(db)
        db.executemany(
            "INSERT INTO records VALUES (?, ?, ?, ?)",
            [
                (scope, f"SYN-{index}", "2025-05-01", json.dumps({"commentId": f"SYN-{index}"}))
                for index in range(30)
            ],
        )
        url = "https://downloads.regulations.gov/SYN-0/attachment_1.txt"
        original = {
            "commentId": "SYN-0",
            "comment": "See attached.",
            "attachments": [{"attributes": {"fileFormats": [{"fileUrl": url}]}}],
        }
        db.execute(
            "UPDATE records SET row = ? WHERE scope = ? AND id = 'SYN-0'",
            (json.dumps(original), scope),
        )
        db.execute(
            "INSERT INTO attachment_bodies VALUES (?, ?, ?, 0, ?, 'saved', ?, NULL, ?)",
            (scope, "SYN-0", "2025-05-01", url, "Synthetic attachment body.", "2030-01-01"),
        )
        db.commit()

    automatic_featured.prepare_package(database, scopes, tmp_path, prior, current)
    assert len(calls) == 1
    automatic_featured.stage(current, tmp_path / "public")
    manifest = json.loads((tmp_path / "public/featured.json").read_bytes())
    entry = manifest["datasets"][0]
    assert entry["document"] == scope
    assert entry["sourceTotal"] == source_total
    assert "inputFingerprint" not in entry
    assert entry["page"] == f"analyses/{entry['id']}/"
    page = (tmp_path / "public" / entry["page"] / "index.html").read_text(encoding="utf-8")
    assert f"0; url=../../?data=snapshot&amp;featured={entry['id']}" in page
    public_snapshot = tmp_path / f"public/featured/{entry['id']}-{entry['sha256']}.json"
    assert json.loads(public_snapshot.read_bytes())["dataset"]["officialSummary"] == summary

    current.replace(prior)
    automatic_featured.prepare_package(database, scopes, None, prior, current)
    assert len(calls) == 1
    assert len(automatic_featured.load_package(current)) == 1

    with closing(sqlite3.connect(database)) as db, db:
        db.execute("DELETE FROM records WHERE id = 'SYN-0'")
    # The fixture's own records are not listed any more, so its snapshot is retired.
    scopes.write_text(
        json.dumps([{"id": scope, "incomplete": True, "listed": ["SYN-1"]}]), encoding="utf-8"
    )
    automatic_featured.prepare_package(database, scopes, None, prior, current)
    assert automatic_featured.load_package(current) == []


def test_automatic_snapshot_accepts_a_document_without_repeat_groups_or_topics():
    from prepare_explorer_snapshot import prepare_rows

    from regulations_public_comments.analytics import EmbeddingModel, Token

    class Provider:
        model = EmbeddingModel("synthetic", "1" * 40, 2)
        max_tokens = 256

        def tokenize(self, text):
            return [Token(1, 0, len(text))]

        def encode(self, batch):
            return [[1.0, 0.0] for _ in batch]

    snapshot = prepare_rows(
        "SYN-2025-0001-0001",
        "A fictional document",
        1,
        [{"commentId": "SYN-2025-0001-0002", "comment": "A single fictional submission."}],
        Provider(),
        reconciled=True,
    )["dataset"]
    assert len(snapshot["records"]) == 1
    assert snapshot["topics"] == []
    assert snapshot["messages"] == [
        {
            "representative": "SYN-2025-0001-0002",
            "members": ["SYN-2025-0001-0002"],
            "point": (0.5, 0.5),
        }
    ]


def test_mirror_text_backfills_existing_comments_and_invalidates_analysis(monkeypatch):
    import json
    import sqlite3
    import time
    from contextlib import closing

    import explorer_attachments
    from refresh_discovery import analyze, schema

    first, second = "EPA-HQ-OAR-2024-0001-0003", "EPA-HQ-OAR-2024-0001-0004"

    def variants(key, source_index):
        return [
            {"fileUrl": f"https://downloads.regulations.gov/{key}/attachment_{source_index}.{ext}"}
            for ext in ("pdf", "docx")
        ]

    def comment(key, inline, *, withdrawn=False):
        return {
            "commentId": key,
            "comment": inline,
            "withdrawn": withdrawn,
            "attachments": [
                {"attributes": {"fileFormats": variants(key, 1)}},
                {"attributes": {"fileFormats": variants(key, 2), "restrictReasonType": "private"}},
            ],
        }

    calls = []

    def fetch(session, row, variant, modified, deadline, etag):
        calls.append(variant["fileUrl"])
        return (
            ("saved", "Attachment discusses river restoration.", None)
            if variant["fileUrl"].endswith("docx")
            else ("no_text", "", None)
        )

    monkeypatch.setattr(explorer_attachments, "_fetch_variant", fetch)
    with closing(sqlite3.connect(":memory:")) as db:
        schema(db)
        rows = [
            comment(first, ""),
            comment(second, "See attached."),
            comment("EPA-HQ-OAR-2024-0001-0005", "", withdrawn=True),
        ]
        db.executemany(
            "INSERT INTO records VALUES (?, ?, ?, ?)",
            [("scope", row["commentId"], "old", json.dumps(row)) for row in rows],
        )
        deadline = time.monotonic() + 20
        assert analyze(db, "scope", None, deadline)["analyzable"] == 1
        explorer_attachments.refresh_attachment_text(db, ["scope"], deadline)
        texts = {
            key: row["comment"]
            for key, _, row in explorer_attachments.rows_with_attachment_text(db, "scope")
        }
        assert texts[first] == "Attachment discusses river restoration."
        assert texts[second] == "See attached.\n\nAttachment discusses river restoration."
        updated = analyze(db, "scope", None, deadline)
        assert updated["analyzable"] == updated["withAttachmentText"] == 2
        assert updated["missingInlineText"] == 1
        assert (
            json.loads(db.execute("SELECT row FROM records WHERE id = ?", (first,)).fetchone()[0])[
                "comment"
            ]
            == ""
        )
        explorer_attachments.refresh_attachment_text(db, ["scope"], deadline)
        assert len(calls) == 4


def test_mirror_path_and_docx_extraction(tmp_path):
    import time
    import zipfile

    from explorer_attachments import _extract_text, _mirror_url

    key = "EPA-HQ-OAR-2004-0082-0050"
    source = f"https://downloads.regulations.gov/{key}/attachment_1.docx"
    mirror, filename = _mirror_url({"commentId": key}, source)
    assert mirror.endswith(
        f"/EPA/EPA-HQ-OAR-2004-0082/binary-EPA-HQ-OAR-2004-0082/comments_attachments/{key}_{filename}"
    )
    file = tmp_path / filename
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>First paragraph.</w:t></w:r>"
            "<w:r><w:rPr><w:vanish/></w:rPr><w:t>Hidden address 123 Example Street</w:t></w:r>"
            "<w:del><w:r><w:t>Old text</w:t></w:r></w:del></w:p>"
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Table text.</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
            "</w:body></w:document>",
        )
    assert _extract_text(file, time.monotonic() + 10) == "First paragraph.\nTable text."


def test_extractor_limits_output_and_time():
    import time

    import pytest
    from explorer_attachments import MAX_EXTRACT_BYTES, _bounded_output

    output = _bounded_output(
        [sys.executable, "-c", f"print('x' * {MAX_EXTRACT_BYTES * 4})"],
        time.monotonic() + 5,
    )
    assert output == b"x" * MAX_EXTRACT_BYTES
    with pytest.raises(TimeoutError):
        _bounded_output(
            [sys.executable, "-c", "import time; time.sleep(3)"], time.monotonic() + 0.25
        )


def test_malformed_docx_and_stale_mirror_are_isolated(monkeypatch):
    import io
    import time
    import zipfile

    import requests
    import responses
    from explorer_attachments import _fetch_variant

    source = "https://downloads.regulations.gov/EPA-2026-0001-0001/attachment_1.docx"
    mirror = "https://mirrulations.s3.amazonaws.com/test.docx"
    monkeypatch.setattr("explorer_attachments._mirror_url", lambda *_: (mirror, "test.docx"))
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as file:
        file.writestr("word/document.xml", '<?xml version="1.0" encoding="bogus"?><root/>')
    variant = {"fileUrl": source, "size": len(archive.getvalue())}
    modified = "2026-12-22T12:00:00Z"
    deadline = time.monotonic() + 10
    with responses.RequestsMock() as mock, requests.Session() as session:
        mock.get(
            mirror,
            body=archive.getvalue(),
            headers={"Last-Modified": "Mon, 21 Dec 2026 12:00:00 GMT"},
        )
        assert _fetch_variant(session, {}, variant, modified, deadline)[0] == "mirror_stale"
    with responses.RequestsMock() as mock, requests.Session() as session:
        mock.get(
            mirror,
            body=archive.getvalue(),
            headers={"Last-Modified": "Wed, 23 Dec 2026 12:00:00 GMT"},
        )
        assert _fetch_variant(session, {}, variant, modified, deadline) == (
            "extract_failed",
            "",
            None,
        )


def test_attachment_cache_screens_limits_deduplicates_and_revalidates(tmp_path, monkeypatch):
    import json
    import sqlite3
    import time
    from contextlib import closing

    import explorer_attachments as mirror
    import pytest
    from discovery_assets import verify_upload
    from refresh_discovery import schema

    def row(key, inline="See attached."):
        return {
            "commentId": key,
            "comment": inline,
            "attachments": [
                {
                    "attributes": {
                        "fileFormats": [
                            {"fileUrl": f"{key}/one.pdf"},
                            {"fileUrl": f"{key}/one.docx"},
                        ]
                    }
                }
            ],
        }

    calls = []

    def fetch(session, comment, variant, modified, deadline, etag):
        calls.append((comment["commentId"], variant["fileUrl"], etag))
        if etag:
            return "not_modified", "", etag
        text = (
            "River restoration. Contact example@example.invalid or +1 (202) 555-0100."
            if comment["commentId"] == "screen"
            else "body"
        )
        return "saved", text, "tag"

    monkeypatch.setattr(mirror, "_fetch_variant", fetch)
    redacted = "River restoration. Contact [email] or [phone number]."
    monkeypatch.setattr(mirror, "MAX_CACHE_BYTES", len(redacted) + 5)
    database = tmp_path / "discovery.sqlite3"
    (tmp_path / "manifest.json").write_text("{}")
    feed = tmp_path / "discovery.json"
    feed.write_text("{}")
    package = tmp_path / "featured.zip"
    with closing(sqlite3.connect(database)) as db:
        schema(db)
        db.executemany(
            "INSERT INTO records VALUES ('scope', ?, 'rev', ?)",
            [(key, json.dumps(row(key))) for key in ("a", "screen", "z")],
        )
        deadline = time.monotonic() + 10
        mirror.refresh_attachment_text(db, ["scope"], deadline)
        assert calls == [
            ("a", "a/one.pdf", None),
            ("screen", "screen/one.pdf", None),
            ("z", "z/one.pdf", None),
        ]
        assert db.execute(
            "SELECT comment_id, status, body FROM attachment_bodies ORDER BY comment_id"
        ).fetchall() == [
            ("a", "saved", "body"),
            ("screen", "saved", redacted),
            ("z", "cache_full", ""),
        ]
        with db:
            db.execute("UPDATE attachment_bodies SET retry_at = '2000' WHERE comment_id = 'a'")
        mirror.refresh_attachment_text(db, ["scope"], deadline)
        assert ("a", "a/one.pdf", "tag") in calls
        verify_upload(tmp_path, feed, package)
        rows = {key: row for key, _, row in mirror.rows_with_attachment_text(db, "scope")}
        assert rows["screen"]["comment"] == f"See attached.\n\n{redacted}"
        assert rows["screen"]["attachmentTextsIncluded"] == 1
        with db:
            db.execute(
                "UPDATE attachment_bodies SET body = '(202) 555-0100' WHERE comment_id = 'a'"
            )
        with pytest.raises(ValueError, match="unscreened"):
            verify_upload(tmp_path, feed, package)


def test_checkpoint_drops_legacy_unfiltered_cache_and_stays_within_restore_limit(tmp_path):
    import sqlite3
    from contextlib import closing

    from refresh_discovery import compact_checkpoint, schema

    database = tmp_path / "discovery.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        with db:
            db.execute("CREATE TABLE attachment_text (body TEXT)")
            db.execute("INSERT INTO attachment_text VALUES ('previously unscreened body')")
        schema(db)
        with db:
            db.execute("INSERT INTO records VALUES ('old', 'id', 'rev', ?)", ("a" * 100_000,))
            db.execute("INSERT INTO scope_progress VALUES ('old', 1)")
        compact_checkpoint(db, max_bytes=100_000)
        assert db.execute("SELECT * FROM records").fetchall() == []
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'attachment_text'"
        ).fetchone()
    assert database.stat().st_size <= 100_000
    assert b"previously unscreened body" not in database.read_bytes()


def test_attachment_cursor_makes_progress_across_runs_and_multiple_slots(tmp_path, monkeypatch):
    import json
    import sqlite3
    from collections import Counter
    from contextlib import closing
    from datetime import UTC, datetime, timedelta

    import explorer_attachments as mirror
    from refresh_discovery import schema

    start = datetime(2026, 1, 1, tzinfo=UTC)
    day = 0
    elapsed = 0

    class Calendar(datetime):
        @classmethod
        def now(cls, tz=None):
            return (start + timedelta(days=day)).astimezone(tz)

    def comment(key, slots):
        return {
            "commentId": key,
            "attachments": [
                {"attributes": {"fileFormats": [{"fileUrl": f"{key}/attachment_{slot}.pdf"}]}}
                for slot in range(slots)
            ],
        }

    monkeypatch.setattr(mirror, "datetime", Calendar)
    monkeypatch.setattr(mirror.time, "monotonic", lambda: elapsed)
    rows = [("a", comment("A", 2)), *[("b", comment(str(i), 1)) for i in range(6)]]
    for outcome in ("saved", "http_404"):
        visits = Counter()

        def fetch(_session, _row, variant, _modified, _deadline, etag):
            nonlocal elapsed
            elapsed += 6  # A seven-second budget allows one transfer per run.
            visits[variant["fileUrl"]] += 1
            if outcome == "saved":
                return ("not_modified", "", etag) if etag else ("saved", "body", "etag")
            return outcome, "", None

        monkeypatch.setattr(mirror, "_fetch_variant", fetch)
        checkpoint = tmp_path / f"{outcome}.sqlite3"
        with closing(sqlite3.connect(checkpoint)) as db, db:
            schema(db)
            db.executemany(
                "INSERT INTO records VALUES (?, ?, 'rev', ?)",
                [(scope, row["commentId"], json.dumps(row)) for scope, row in rows],
            )
        for day in range(16):
            elapsed = 0
            scopes = ["a", "b"] if day % 2 == 0 else ["b", "a"]
            with closing(sqlite3.connect(checkpoint)) as db:
                mirror.refresh_attachment_text(db, scopes, 7)
        assert len(visits) == 8
        assert set(visits.values()) == {2}


def test_contact_screening_preserves_email_and_phone_matching():
    from explorer_attachments import contains_contact

    contacts = (
        "Write to someone@example.invalid",
        "Élodie+tag@sous-domaine.example",
        "…+local.part@some.example",
        "Contact 123-456.7890",
        "token@aa.b-remaining",
    )
    not_contacts = (
        "word@localhost",
        "unknown@.com",
        ".-+@example.invalid",
        "part@domain.",
        "1-234-567",
        "word @ domain.example",
    )
    assert all(contains_contact(text) for text in contacts)
    assert not any(contains_contact(text) for text in not_contacts)


def test_contact_screening_completes_for_long_negative_inputs():
    import time

    from explorer_attachments import _bounded_output

    scripts = Path(__file__).resolve().parents[1] / "scripts"
    code = (
        f"import sys; sys.path.insert(0, {str(scripts)!r}); "
        "from explorer_attachments import contains_contact, mask_attachment_contacts; "
        "text = 'a-' * 50_000; "
        "assert not contains_contact(text); "
        "assert not contains_contact(text + '@no-tld'); "
        "assert not contains_contact('a@' + '-.' * 50_000); "
        "assert contains_contact(text + '@valid.example'); "
        "assert mask_attachment_contacts(text + '@no-tld') == text + '@no-tld'; "
        "assert mask_attachment_contacts(text + '@valid.example') == '[email]'; "
        "print('ok')"
    )
    assert _bounded_output([sys.executable, "-c", code], time.monotonic() + 5).strip() == b"ok"


def test_mask_attachment_contacts_keeps_the_rest_of_the_body():
    from explorer_attachments import contains_attachment_contact, mask_attachment_contacts

    text = (
        "Review the water quality data. Email Élodie+report@example.invalid or call "
        "+1 (202) 555-0100 ext. 99. Backup: 415.555.0101. "
        "The docket reference USCBP-2026-1058-0001 stays visible.\n"
        "A phone-like email: 123-456-7890@example.invalid."
    )
    masked = mask_attachment_contacts(text)
    assert masked == (
        "Review the water quality data. Email [email] or call [phone number]. Backup: [phone number]. "
        "The docket reference USCBP-2026-1058-0001 stays visible.\n"
        "A phone-like email: [email]."
    )
    assert not contains_attachment_contact(masked)
    assert mask_attachment_contacts(masked) == masked


def test_checkpoint_recovers_previously_screened_attachments(tmp_path, monkeypatch):
    import json
    import sqlite3
    import time
    from contextlib import closing

    import explorer_attachments as mirror
    from discovery_assets import verify_upload
    from refresh_discovery import analyze, schema

    source = "https://downloads.regulations.gov/SYN-2026-0001-0002/attachment_1.pdf"
    row = {
        "commentId": "SYN-2026-0001-0002",
        "comment": "See attached.",
        "attachments": [{"attributes": {"fileFormats": [{"fileUrl": source}]}}],
    }
    with closing(sqlite3.connect(tmp_path / "discovery.sqlite3")) as db:
        schema(db)
        with db:
            db.execute("PRAGMA user_version = 0")
            db.execute(
                "INSERT INTO records VALUES ('scope', ?, 'rev', ?)",
                (row["commentId"], json.dumps(row)),
            )
            db.execute(
                "INSERT INTO attachment_bodies VALUES ('scope', ?, 'rev', 0, ?, 'screened', '', NULL, '2099')",
                (row["commentId"], source),
            )
            db.execute(
                "INSERT INTO attachment_bodies VALUES ('other', 'other', 'rev', 0, ?, 'saved', ?, NULL, '2099')",
                (source, "Call (202) 555-0100."),
            )
        schema(db)
        assert db.execute("SELECT scope, body FROM attachment_bodies").fetchall() == [
            ("other", "Call [phone number].")
        ]
        monkeypatch.setattr(
            mirror,
            "_fetch_variant",
            lambda *_: ("saved", "Please preserve native plants. Call (202) 555-0100.", "tag"),
        )
        deadline = time.monotonic() + 10
        mirror.refresh_attachment_text(db, ["scope"], deadline)
        assert db.execute(
            "SELECT status, body FROM attachment_bodies WHERE scope = 'scope'"
        ).fetchall() == [("saved", "Please preserve native plants. Call [phone number].")]
        assert analyze(db, "scope", None, deadline)["withAttachmentText"] == 1
        output = next(mirror.rows_with_attachment_text(db, "scope"))[2]
        assert (
            output["comment"]
            == "See attached.\n\nPlease preserve native plants. Call [phone number]."
        )
        (tmp_path / "manifest.json").write_text("{}")
        feed = tmp_path / "discovery.json"
        feed.write_text("{}")
        verify_upload(tmp_path, feed, tmp_path / "featured.zip")


def test_incomplete_feed_with_no_candidates_can_restore_curated_progress():
    import json

    import pytest
    from discovery_assets import validate_feed
    from refresh_discovery import CATEGORIES

    feed = {
        "schemaVersion": 1,
        "candidateCount": 0,
        "incompleteRefresh": True,
        "categories": {category: [] for category in CATEGORIES},
    }
    assert validate_feed(json.dumps(feed)) == feed
    feed["incompleteRefresh"] = False
    with pytest.raises(ValueError, match="Invalid discovery feed"):
        validate_feed(json.dumps(feed))


def test_curated_sample_reuses_details_without_ranking_it_as_complete(monkeypatch):
    import sqlite3
    import time
    from contextlib import closing
    from types import SimpleNamespace

    import refresh_discovery as pipeline

    candidates = pipeline.CURATED_DOCUMENTS[:2]
    headers = [
        {
            "id": f"SYN-{index}",
            "attributes": {
                "lastModifiedDate": "2026-12-20",
                "postedDate": f"2026-12-{10 + index // 500:02}T05:00:00Z",
            },
        }
        for index in range(5000)
    ]
    calls = []

    class Client:
        def __init__(self):
            self.budget = SimpleNamespace(limit=750, used=0, deadline=time.monotonic() + 120)

        def _fetch_detail(self, _collection, key, *_args, **_kwargs):
            if self.budget.used >= self.budget.limit:
                raise pipeline.BudgetExceeded
            self.budget.used += 1
            calls.append(key)
            return {"commentId": key}

        def get_request_json(self, _endpoint, params, **_kwargs):
            return header_page(headers, params)

    monkeypatch.setattr(pipeline, "CURATED_DOCUMENTS", candidates)
    broad = [
        {"id": f"SYN-2026-000{i}-0001", "objectId": str(i), "scope": "document"} for i in range(6)
    ]
    monkeypatch.setattr(pipeline, "initial_candidates", lambda *_: broad)
    monkeypatch.setattr(
        pipeline,
        "activity_inventory",
        lambda *_: (5000, [{"attributes": {"postedDate": "2026-12-20T04:00:00Z"}}]),
    )
    with closing(sqlite3.connect(":memory:")) as db:
        pipeline.schema(db)
        client = Client()
        featured = pipeline.refresh_curated(client, db)
        feed = pipeline.refresh(client, db, date(2026, 12, 21), None, featured_scopes=featured)
        assert feed["candidateCount"] == 6
        assert len(feed["categories"]["active"]) == 5
        assert {entry["id"] for entry in feed["categories"]["active"]} <= {
            candidate["id"] for candidate in broad
        }
        # The unfinished document is listed for the package but not offered for analysis.
        assert [entry.get("incomplete", False) for entry in featured] == [False, True]
        assert len(featured[1]["listed"]) == 5000
        assert featured[0]["total"] == 5000
        assert featured[0]["sampleLimit"] == 500
        assert featured[0]["postedCounts"] == [[f"2026-12-{day}", 500] for day in range(10, 20)]
        expected = sorted(
            (row["id"] for row in headers), key=lambda key: hashlib.sha256(key.encode()).digest()
        )[:500]
        assert calls == expected

        featured = pipeline.refresh_curated(Client(), db)
        assert calls == expected * 2
        assert {scope["id"] for scope in featured} == {document for document, *_ in candidates}


def test_sample_is_deterministic_stable_and_counts_every_posted_date():
    from refresh_discovery import sample_headers

    rows = synthetic_headers(6000)
    total, sample, counts = sample_headers(HeaderApi(rows), "internal", 500)
    assert total == 6000
    assert counts == [["2026-11-01", 2000], ["2026-11-02", 2000], ["2026-11-03", 2000]]
    ids = [row["id"] for row in sample]
    assert len(set(ids)) == 500
    reordered = sample_headers(HeaderApi(rows[::-1]), "internal", 500)[1]
    assert [row["id"] for row in reordered] == ids

    # A uniform sample keeps almost all of its members as comments arrive.
    grown = sample_headers(HeaderApi(rows + synthetic_headers(60, start=6000)), "internal", 500)
    added = {f"SYN-{index}" for index in range(6000, 6060)}
    kept = {row["id"] for row in grown[1]}
    assert kept - set(ids) <= added
    assert len(set(ids) - kept) <= len(added)
    assert sum(count for _, count in grown[2]) == 6060


def test_sample_skips_small_documents_and_rejects_a_mismatched_inventory():
    import pytest
    from refresh_discovery import sample_headers

    from regulations_public_comments._errors import PaginationError

    api = HeaderApi(synthetic_headers(4999))
    assert sample_headers(api, "internal", 500) == (4999, [], None)
    assert len(api.queries) == 1
    with pytest.raises(PaginationError):
        sample_headers(HeaderApi(synthetic_headers(5000), total=5001), "internal", 500)


def test_posted_counts_use_record_calendar_dates_and_withhold_partial_dates():
    from refresh_discovery import posted_counts

    def posted(value):
        return {"attributes": {"postedDate": value}}

    assert posted_counts([posted("2026-11-03T23:30:00-05:00"), posted("2026-11-03T05:00:00Z")]) == [
        ["2026-11-03", 1],
        ["2026-11-04", 1],
    ]
    assert posted_counts([posted("2026-11-03T05:00:00Z"), posted(None)]) is None
    assert posted_counts([posted("unknown")]) is None


def test_official_status_uses_eastern_deadline_and_newest_later_rule():
    import requests
    from refresh_discovery import official_status

    document = "SYN-2026-0001-0001"
    requests_made = []

    def rule(identifier, posted, kind="Rule"):
        return {
            "id": identifier,
            "attributes": {"documentType": kind, "postedDate": posted, "title": "Water rule"},
        }

    rows = [
        rule("SYN-2026-0001-0009", "2026-09-01T04:00:00Z", "Notice"),
        rule("SYN-2026-0001-0008", "2026-08-01T04:00:00Z"),
        rule("SYN-2026-0001-0007", "2026-07-20T04:00:00Z"),
        rule("SYN-2026-0001-0002", "2026-01-01T05:00:00Z"),
    ]

    def request(url, params=None):
        requests_made.append(url)
        if params is None:
            return {
                "data": {
                    "id": document,
                    "attributes": {
                        "documentType": "Proposed Rule",
                        "postedDate": "2026-05-01T04:00:00Z",
                        "commentEndDate": "2026-07-14T03:59:59Z",
                    },
                }
            }
        assert params["filter[documentType]"] == "Rule"
        return {"data": rows, "meta": {"totalElements": 4, "lastPage": True}}

    assert official_status(request, "SYN-2026-0001", document) == {
        "documentType": "Proposed Rule",
        "commentEnd": "2026-07-13",
        "laterRule": {
            "id": "SYN-2026-0001-0008",
            "title": "Water rule",
            "posted": "2026-08-01",
        },
    }
    assert len(requests_made) == 2

    def failing(url, params=None):
        raise requests.ConnectionError

    assert official_status(failing, "SYN-2026-0001", document) is None


def test_featured_insight_names_the_sample():
    from automatic_featured import insight_for

    dataset = {
        "records": [{}] * 456,
        "messages": [{"groupId": "g", "members": ["a"] * 72}],
        "topics": [],
        "provenance": {"sampling": "random"},
    }
    assert insight_for(dataset) == "72 of 456 sampled comments share repeated wording."
    dataset["provenance"] = {}
    assert insight_for(dataset) == "72 comments share repeated wording across 1 groups."
    dataset["messages"] = []
    assert insight_for(dataset) == "Browse the published comments and their posting history."


def test_optional_snapshot_fields_are_validated_and_status_is_patched_in():
    import json

    from automatic_featured import valid_optional_fields, with_status

    document = "SYN-2026-0001-0001"
    status = {
        "documentType": "Proposed Rule",
        "commentEnd": "2026-07-13",
        "laterRule": {"id": "SYN-2026-0001-0008", "title": "Water rule", "posted": "2026-08-01"},
    }
    dataset = {
        "provenance": {"sourceTotal": 3, "sampling": "random"},
        "postedCounts": [["2026-07-01", 1], ["2026-07-02", 2]],
        "officialStatus": status,
    }
    assert valid_optional_fields(dataset, document)
    assert valid_optional_fields({"provenance": {}}, document)
    for field, value in (
        ("postedCounts", [["2026-07-02", 2], ["2026-07-01", 1]]),
        ("postedCounts", [["2026-07-01", 4]]),
        ("postedCounts", [["2026-07-01", True], ["2026-07-02", 2]]),
        ("officialStatus", {**status, "commentEnd": "07/13/2026"}),
        ("officialStatus", {**status, "stance": "none"}),
        ("officialStatus", {**status, "laterRule": {**status["laterRule"], "id": "X-1"}}),
        ("provenance", {"sourceTotal": 3, "sampling": "window"}),
    ):
        assert not valid_optional_fields({**dataset, field: value}, document), (field, value)

    raw = json.dumps({"dataset": {"title": "Synthetic"}}).encode()
    entry, updated = with_status(({"sha256": "old"}, raw), status)
    assert json.loads(updated)["dataset"]["officialStatus"] == status
    assert entry["sha256"] == hashlib.sha256(updated).hexdigest()
    assert with_status((entry, updated), status) == (entry, updated)
    assert with_status((entry, raw), None) == (entry, raw)


def test_snapshot_topics_record_their_nearest_representatives():
    import pytest
    from prepare_explorer_snapshot import prepare_rows

    from regulations_public_comments.analytics import EmbeddingModel, Token

    pytest.importorskip("sklearn")

    class Provider:
        model = EmbeddingModel("synthetic", "1" * 40, 2)
        max_tokens = 256

        def tokenize(self, text):
            return [Token(1 if "creek" in text else 2, 0, len(text))]

        def encode(self, batch):
            # Two separated directions with a little spread, so each forms its own cluster.
            return [
                [1.0, index / 200] if 1 in ids else [index / 200, 1.0]
                for index, ids in enumerate(batch)
            ]

    words = "spring summer autumn winter morning evening midday dusk dawn night".split()
    rows = [
        {"commentId": f"SYN-{index:02}", "comment": f"The {subject} matters in the {word}."}
        for index, (subject, word) in enumerate(
            (subject, word) for subject in ("creek", "prairie") for word in words
        )
    ]
    dataset = prepare_rows(
        "SYN-2025-0001-0001",
        "A fictional document",
        500,
        rows,
        Provider(),
        reconciled=True,
    )["dataset"]
    assigned = {message["representative"]: message.get("topic") for message in dataset["messages"]}
    assert dataset["topics"]
    for topic in dataset["topics"]:
        assert 1 <= len(topic["examples"]) <= 3
        assert all(assigned[key] == topic["id"] for key in topic["examples"])


def test_analysis_page_escapes_official_text():
    import automatic_featured

    page = automatic_featured.analysis_page(
        {"id": "syn-2025-0001-0001", "title": '<script>"x"&', "insight": '"><img src=x>'}
    )
    assert "<script>" not in page
    assert "<img" not in page
    assert "&lt;script&gt;&quot;x&quot;&amp;" in page
    assert (
        'href="https://willjobs.com/regulations-public-comments/analyses/syn-2025-0001-0001/"'
        in (page)
    )


class DetailApi(HeaderApi):
    """Curated details where chosen IDs fail with an HTTP status, or 404 as missing."""

    def __init__(self, rows, failures=(), limit=2000):
        from types import SimpleNamespace

        super().__init__(rows)
        self.failures = dict(failures)
        self.calls = []
        self.budget = SimpleNamespace(limit=limit, used=0)

    def _fetch_detail(self, _collection, key, *_args, **_kwargs):
        import requests

        self.calls.append(key)
        status = self.failures.get(key)
        if status == 404:
            return object()
        if status:
            response = requests.Response()
            response.status_code = status
            raise requests.HTTPError(response=response)
        return {"commentId": key}


def hash_order(rows):
    return sorted(
        (row["id"] for row in rows), key=lambda key: hashlib.sha256(key.encode()).digest()
    )


def one_curated_document(monkeypatch):
    import refresh_discovery as pipeline

    monkeypatch.setattr(pipeline, "CURATED_DOCUMENTS", pipeline.CURATED_DOCUMENTS[:1])
    return pipeline, pipeline.CURATED_DOCUMENTS[0][0]


def test_curated_sample_substitutes_unavailable_details_and_remembers_them(monkeypatch):
    import sqlite3
    from contextlib import closing

    pipeline, document = one_curated_document(monkeypatch)
    rows = synthetic_headers(5000)
    order = hash_order(rows)
    expected = set(order[:502]) - {order[0], order[7]}
    with closing(sqlite3.connect(":memory:")) as db:
        pipeline.schema(db)
        api = DetailApi(rows, {order[0]: 404, order[7]: 410})
        [scope] = pipeline.refresh_curated(api, db)
        assert not scope.get("incomplete")
        assert api.calls == order[:502]
        assert {key for (key,) in db.execute("SELECT id FROM records")} == expected
        assert not {order[0], order[7]} & set(scope["listed"])

        # Substitutes are reused and known-unavailable details are not requested again.
        api = DetailApi(rows)
        [scope] = pipeline.refresh_curated(api, db)
        assert not scope.get("incomplete")
        assert api.calls == []
        assert {key for (key,) in db.execute("SELECT id FROM records")} == expected

        # An unavailable detail is asked for again after a while, and then rejoins the sample.
        db.execute("UPDATE unavailable SET checked = '2000-01-01' WHERE id = ?", (order[0],))
        api = DetailApi(rows)
        [scope] = pipeline.refresh_curated(api, db)
        assert api.calls == [order[0]]
        assert order[0] in scope["listed"]
        assert {key for (key,) in db.execute("SELECT id FROM records")} == set(order[:501]) - {
            order[7]
        }


@pytest.mark.parametrize("status", [500, 503, 403])
def test_curated_sample_does_not_substitute_temporary_failures(monkeypatch, status):
    import sqlite3
    from contextlib import closing

    pipeline, document = one_curated_document(monkeypatch)
    rows = synthetic_headers(5000)
    order = hash_order(rows)
    with closing(sqlite3.connect(":memory:")) as db:
        pipeline.schema(db)
        api = DetailApi(rows, {order[3]: status})
        [scope] = pipeline.refresh_curated(api, db)
        assert scope["incomplete"]
        assert api.calls == order[:500]
        assert db.execute("SELECT COUNT(*) FROM unavailable").fetchone() == (0,)


def test_curated_sample_caps_new_substitutions_in_each_run(monkeypatch):
    import sqlite3
    from contextlib import closing

    pipeline, document = one_curated_document(monkeypatch)
    rows = synthetic_headers(5000)
    order = hash_order(rows)
    cap = pipeline.SUBSTITUTION_CAP
    failures = dict.fromkeys(order[: cap + 5], 404)
    with closing(sqlite3.connect(":memory:")) as db:
        pipeline.schema(db)
        [scope] = pipeline.refresh_curated(DetailApi(rows, failures), db)
        assert scope["incomplete"]
        api = DetailApi(rows, failures)
        [scope] = pipeline.refresh_curated(api, db)
        assert not scope.get("incomplete")
        assert not set(api.calls) & set(failures)
        stored = {key for (key,) in db.execute("SELECT id FROM records")}
        assert stored == set(order[cap + 5 : cap + 505])


def test_curated_listing_marks_documents_below_the_threshold(monkeypatch):
    import sqlite3
    from contextlib import closing

    pipeline, document = one_curated_document(monkeypatch)
    with closing(sqlite3.connect(":memory:")) as db:
        pipeline.schema(db)
        assert pipeline.refresh_curated(DetailApi(synthetic_headers(10)), db) == [
            {"id": document, "incomplete": True, "listed": []}
        ]


def synthetic_package(path, documents, *, verified, entry_verified=None):
    """Write a minimal earlier package with one two-record snapshot for each document."""
    import json
    import zipfile

    entries, files = [], {}
    for document in documents:
        dataset = {
            "origin": "snapshot",
            "source": f"https://www.regulations.gov/document/{document}",
            "title": f"Synthetic {document}",
            "snapshot": "2025-05-01",
            "records": [{"id": "SYN-1"}, {"id": "SYN-2"}],
            "provenance": {},
        }
        raw = json.dumps({"schemaVersion": 1, "dataset": dataset}).encode()
        digest = hashlib.sha256(raw).hexdigest()
        key = document.lower()
        files[f"featured/{key}-{digest}.json"] = raw
        entries.append(
            {
                "id": key,
                "document": document,
                "title": dataset["title"],
                "agency": document.split("-")[0],
                "date": dataset["snapshot"],
                "records": 2,
                "insight": "Fictional.",
                "sha256": digest,
                "inputFingerprint": "old",
                **({"verifiedAt": entry_verified} if entry_verified else {}),
            }
        )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "featured.json",
            json.dumps({"schemaVersion": 1, "verifiedAt": verified, "datasets": entries}),
        )
        for name, raw in files.items():
            archive.writestr(name, raw)


def days_ago(days):
    from datetime import UTC, datetime, timedelta

    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


@pytest.fixture(autouse=True)
def no_deadline_search(request, monkeypatch):
    """Most tests replace discovery, so only the test of deadlines runs that search."""
    import refresh_discovery

    if "popular" not in request.node.name:
        monkeypatch.setattr(refresh_discovery, "popular_candidates", lambda *_: [])


@pytest.fixture
def carrying(tmp_path, monkeypatch):
    """Prepare a package from an earlier one, a checkpoint and this run's scopes."""
    import json
    import sqlite3
    from contextlib import closing

    import automatic_featured
    from refresh_discovery import schema

    documents = [f"SYN{i}-2025-0001-0001" for i in range(13)]
    database, prior, current = (tmp_path / name for name in ("s.db", "prior.zip", "new.zip"))
    with closing(sqlite3.connect(database)) as db:
        schema(db)

    def prepare(scopes):
        path = tmp_path / "scopes.json"
        path.write_text(json.dumps(scopes), encoding="utf-8")
        automatic_featured.prepare_package(database, path, None, prior, current)
        return automatic_featured.load_package(current)

    return automatic_featured, documents, database, prior, current, prepare


def test_featured_package_carries_earlier_snapshot_while_listed(carrying, tmp_path):
    import json

    automatic_featured, documents, _, prior, current, prepare = carrying
    document, verified = documents[0], days_ago(3)
    synthetic_package(prior, [document], verified=verified)

    def incomplete(listed):
        return [{"id": document, "incomplete": True, "listed": listed}]

    for scopes in ([], incomplete(["SYN-1", "SYN-2", "SYN-3"])):
        [(entry, raw)] = prepare(scopes)
        # The package had no time for this entry, so it takes the earlier package time.
        assert entry["verifiedAt"] == verified
        assert json.loads(raw)["dataset"]["snapshot"] == "2025-05-01"
    current.replace(prior)
    [(entry, _)] = prepare([])
    assert entry["verifiedAt"] == verified

    automatic_featured.stage(current, tmp_path / "public")
    [published] = json.loads((tmp_path / "public/featured.json").read_bytes())["datasets"]
    assert published["document"] == document
    assert published.keys().isdisjoint({"verifiedAt", "inputFingerprint"})

    # A comment no longer listed, or a document below the threshold, retires the snapshot.
    assert prepare(incomplete(["SYN-1"])) == []
    assert prepare(incomplete([])) == []


def test_featured_package_drops_stale_and_withdrawn_snapshots(carrying):
    import sqlite3
    from contextlib import closing

    automatic_featured, documents, database, prior, _, prepare = carrying
    document = documents[0]
    synthetic_package(prior, [document], verified=days_ago(0), entry_verified=days_ago(13))
    assert len(prepare([])) == 1
    for stale in (days_ago(15), days_ago(-1), "yesterday", "2025-05-01"):
        synthetic_package(prior, [document], verified=days_ago(0), entry_verified=stale)
        assert prepare([]) == [], stale
    synthetic_package(prior, [document], verified=days_ago(15))
    assert prepare([]) == []
    synthetic_package(prior, [document], verified="unknown")
    assert prepare([]) == []

    synthetic_package(prior, [document], verified=days_ago(1))
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            "INSERT INTO records VALUES (?, 'SYN-2', 'rev', ?)", (document, '{"withdrawn": true}')
        )
    assert prepare([]) == []
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("DELETE FROM records")
    assert len(prepare([])) == 1


def test_fresh_snapshots_take_places_before_carried_ones(carrying, monkeypatch):
    import json
    import sqlite3
    from contextlib import closing

    automatic_featured, documents, database, prior, current, prepare = carrying
    synthetic_package(prior, documents[:12], verified=days_ago(2))
    fresh = documents[12]
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("INSERT INTO records VALUES (?, 'SYN-1', 'rev', '{}')", (fresh,))

    def prepare_rows(document, title, *_args, **_kwargs):
        return {
            "schemaVersion": 1,
            "dataset": {
                "origin": "snapshot",
                "source": f"https://www.regulations.gov/document/{document}",
                "title": title,
                "snapshot": "2026-01-01",
                "records": [{"id": "SYN-1"}],
                "messages": [],
                "topics": [],
                "provenance": {},
            },
        }

    monkeypatch.setattr(automatic_featured, "MiniLMProvider", lambda _: object())
    monkeypatch.setattr(automatic_featured, "prepare_rows", prepare_rows)
    scopes = database.parent / "scopes.json"
    candidate = {"id": fresh, "agency": "SYN5", "title": "Fresh", "total": 1, "listed": ["SYN-1"]}
    scopes.write_text(json.dumps([candidate]), encoding="utf-8")
    automatic_featured.prepare_package(database, scopes, database.parent, prior, current)
    built = automatic_featured.load_package(current)
    assert len(built) == automatic_featured.MAX_FEATURED
    # Larger corpora still lead, and the fresh snapshot keeps its place despite being smallest.
    assert [entry["document"] for entry, _ in built] == [
        *sorted(documents[:11]),
        fresh,
    ]
    assert built[-1][0]["verifiedAt"] > built[0][0]["verifiedAt"]

    # A matching fingerprint verifies the entry again.
    current.replace(prior)
    earlier = built[-1][0]["verifiedAt"]
    automatic_featured.prepare_package(database, scopes, None, prior, current)
    again = {entry["document"]: entry for entry, _ in automatic_featured.load_package(current)}
    assert again[fresh]["verifiedAt"] > earlier
    assert again[documents[0]]["verifiedAt"] == built[0][0]["verifiedAt"]


@pytest.mark.parametrize(("count", "sampled"), [(49, None), (60, False), (620, True)])
def test_completed_discovery_corpora_are_offered_for_analysis(monkeypatch, count, sampled):
    import sqlite3
    import time
    from contextlib import closing
    from types import SimpleNamespace

    import refresh_discovery as pipeline

    rows = synthetic_headers(count)
    scope = "SYN-2025-0001-0001"
    candidate = {
        "id": scope,
        "objectId": "internal",
        "scope": "document",
        "title": "Synthetic",
        "agency": "SYN",
    }

    class Client:
        budget = SimpleNamespace(limit=1000, used=0, deadline=time.monotonic() + 120)

        def _fetch_detail(self, _collection, key, *_args, **_kwargs):
            self.budget.used += 1
            return {"commentId": key}

        def get_request_json(self, *_args, **_kwargs):
            raise AssertionError("Lookups are replaced in this test")

    monkeypatch.setattr(pipeline, "initial_candidates", lambda *_: [candidate])
    recent = [{"attributes": {"postedDate": "2026-12-20T05:00:00Z"}}]
    monkeypatch.setattr(pipeline, "activity_inventory", lambda *_: (count, recent))
    monkeypatch.setattr(pipeline, "comment_headers", lambda *_: rows)
    monkeypatch.setattr(pipeline, "official_summary", lambda *_: None)
    status = {"documentType": "Proposed Rule"}
    monkeypatch.setattr(pipeline, "official_status", lambda *_: status)
    with closing(sqlite3.connect(":memory:")) as db:
        scopes = []
        pipeline.refresh(Client(), db, date(2026, 12, 21), None, featured_scopes=scopes)
    [entry] = scopes
    assert entry["listed"] == sorted(row["id"] for row in rows)
    if sampled is None:
        assert entry["incomplete"] is True
        return
    assert (entry["id"], entry["total"], entry["agency"]) == (scope, count, "SYN")
    assert entry["officialStatus"] == status
    assert ("sample" in entry) is sampled
    if sampled:
        assert entry["sampleLimit"] == 500
        assert entry["sample"] == sorted(hash_order(rows)[:500])
        assert sum(total for _, total in entry["postedCounts"]) == count


def test_interrupted_discovery_corpus_is_listed_but_not_offered(monkeypatch):
    import sqlite3
    import time
    from contextlib import closing
    from types import SimpleNamespace

    import refresh_discovery as pipeline

    rows = synthetic_headers(60)
    candidates = [
        {
            "id": f"SYN-2025-000{i}-0001",
            "objectId": str(i),
            "scope": "document",
            "title": "Synthetic",
            "agency": "SYN",
        }
        for i in range(2)
    ]

    class Client:
        budget = SimpleNamespace(limit=40, used=0, deadline=time.monotonic() + 120)

        def _fetch_detail(self, _collection, key, *_args, **_kwargs):
            if self.budget.used >= self.budget.limit:
                raise pipeline.BudgetExceeded
            self.budget.used += 1
            return {"commentId": key}

    monkeypatch.setattr(pipeline, "initial_candidates", lambda *_: candidates)
    # The second document no longer has any comments.
    monkeypatch.setattr(
        pipeline,
        "activity_inventory",
        lambda _api, item, _today: (60 if item["objectId"] == "0" else 0, None),
    )
    monkeypatch.setattr(pipeline, "comment_headers", lambda *_: rows)
    with closing(sqlite3.connect(":memory:")) as db:
        scopes = []
        client = Client()
        pipeline.refresh(client, db, date(2026, 12, 21), None, featured_scopes=scopes)
        # A quarter of the remaining requests are held back for official lookups.
        assert client.budget.used == 30
    listed = {entry["id"]: (entry["incomplete"], len(entry["listed"])) for entry in scopes}
    assert listed == {candidates[0]["id"]: (True, 60), candidates[1]["id"]: (True, 0)}


def test_featured_package_analyses_only_the_sampled_rows(carrying, monkeypatch):
    import json
    import sqlite3
    from contextlib import closing

    automatic_featured, documents, database, prior, current, _ = carrying
    with closing(sqlite3.connect(database)) as db, db:
        db.executemany(
            "INSERT INTO records VALUES (?, ?, 'rev', ?)",
            [(documents[0], f"SYN-{i}", json.dumps({"commentId": f"SYN-{i}"})) for i in range(5)],
        )
    seen = []

    def prepare_rows(_document, _title, limit, rows, *_args, **kwargs):
        seen.append((limit, [row["commentId"] for row in rows], kwargs["source_total"]))
        raise ValueError("Enough for this test")

    monkeypatch.setattr(automatic_featured, "MiniLMProvider", lambda _: object())
    monkeypatch.setattr(automatic_featured, "prepare_rows", prepare_rows)
    scopes = database.parent / "scopes.json"
    candidate = {
        "id": documents[0],
        "agency": "SYN",
        "title": "Synthetic",
        "total": 5,
        "sampleLimit": 2,
        "sample": ["SYN-1", "SYN-3"],
        "listed": [f"SYN-{i}" for i in range(5)],
    }
    scopes.write_text(json.dumps([candidate]), encoding="utf-8")
    automatic_featured.prepare_package(database, scopes, database.parent, prior, current)
    assert seen == [(2, ["SYN-1", "SYN-3"], 5)]


def test_featured_package_stays_within_the_restore_limit(carrying, monkeypatch):
    automatic_featured, documents, _, prior, current, prepare = carrying
    synthetic_package(prior, documents[:3], verified=days_ago(1))
    assert len(prepare([])) == 3
    monkeypatch.setattr(automatic_featured, "MAX_FEATURED_PACKAGE", 106_000)
    assert len(prepare([])) == 2
    assert current.stat().st_size < 106_000


def test_popular_candidates_count_documents_near_their_deadline(monkeypatch):
    import sqlite3
    from contextlib import closing

    import refresh_discovery as pipeline

    totals = {"1": 2000, "2": 80, "3": 49, "4": 3001, "5": 700}
    rows = [
        {
            "id": f"SYN-2025-000{key}-0001",
            "attributes": {
                "objectId": key,
                "title": f"Synthetic {key}",
                "agencyId": "SYN",
                "commentEndDate": f"2026-12-{20 + int(key)}T04:59:59Z",
            },
        }
        for key in totals
    ]
    counted = []

    class Api:
        limit = 100

        def get_request_json(self, endpoint, params, **_kwargs):
            if endpoint.endswith("/documents"):
                assert params["filter[commentEndDate][ge]"] == "2026-11-30"
                assert params["filter[commentEndDate][le]"] == "2027-01-11"
                return header_page(rows, params)
            if len(counted) >= self.limit:
                raise pipeline.BudgetExceeded
            key = params["filter[commentOnId]"]
            counted.append(key)
            page = header_page([], params)
            page["meta"]["totalElements"] = totals[key]
            return page

    monkeypatch.setattr(
        pipeline,
        "search_page",
        lambda page, *_: {"data": page["data"], "total": page["meta"]["totalElements"]},
    )
    with closing(sqlite3.connect(":memory:")) as db:
        pipeline.schema(db)
        api = Api()
        found = pipeline.popular_candidates(api, db, date(2026, 12, 21))
        # Most commented first, without documents outside 50 to 3,000 comments.
        assert [item["objectId"] for item in found] == ["1", "5", "2"]
        assert counted == ["2", "1", "3", "4", "5"]
        # Counts are reused, then taken again once they are old.
        assert pipeline.popular_candidates(api, db, date(2026, 12, 21)) == found
        assert len(counted) == 5
        with db:
            db.execute("UPDATE comment_totals SET checked = ?", (days_ago(6),))
        counted.clear()
        api.limit = 2
        found = pipeline.popular_candidates(api, db, date(2026, 12, 21))
        assert [item["objectId"] for item in found] == ["1", "2"]


def test_shortest_samples_finish_before_the_rest_of_larger_documents(monkeypatch):
    import sqlite3
    import time
    from contextlib import closing
    from types import SimpleNamespace

    import refresh_discovery as pipeline

    sizes = {"SYN-2025-0001-0001": 700, "SYN-2025-0002-0001": 60}
    candidates = [
        {"id": key, "objectId": key, "scope": "document", "title": "Synthetic", "agency": "SYN"}
        for key in sizes
    ]

    class Client:
        # The held-back quarter is capped at 40 requests, which leaves 580 details.
        budget = SimpleNamespace(limit=620, used=0, deadline=time.monotonic() + 120)

        def _fetch_detail(self, _collection, key, *_args, **_kwargs):
            if self.budget.used >= self.budget.limit:
                raise pipeline.BudgetExceeded
            self.budget.used += 1
            return {"commentId": key}

    monkeypatch.setattr(pipeline, "initial_candidates", lambda *_: candidates)
    monkeypatch.setattr(
        pipeline, "activity_inventory", lambda _api, item, _today: (sizes[item["id"]], None)
    )
    monkeypatch.setattr(
        pipeline,
        "comment_headers",
        lambda _api, params, _limit: synthetic_headers(sizes[params["filter[commentOnId]"]]),
    )
    monkeypatch.setattr(pipeline, "add_official_context", lambda *_: None)
    with closing(sqlite3.connect(":memory:")) as db:
        scopes = []
        feed = pipeline.refresh(Client(), db, date(2026, 12, 21), None, featured_scopes=scopes)
        stored = dict(db.execute("SELECT scope, COUNT(*) FROM records GROUP BY scope"))
    assert stored == {"SYN-2025-0001-0001": 520, "SYN-2025-0002-0001": 60}
    # The larger document is ready from its sample although its full collection is unfinished.
    assert {entry["id"]: entry.get("incomplete", False) for entry in scopes} == dict.fromkeys(
        sizes, False
    )
    assert feed["coverageCounts"] == {"partial": 1, "complete": 1}

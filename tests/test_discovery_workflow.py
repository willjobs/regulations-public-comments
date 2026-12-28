"""Offline checks for acquisition dates and aggregate eligibility."""

import hashlib
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import discovery_assets  # noqa: E402
import refresh_discovery as pipeline  # noqa: E402
from discovery_assets import validate_feed, verify_upload  # noqa: E402
from refresh_discovery import activity_counts, rankings  # noqa: E402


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


def test_rankings_keep_activity_rules_and_leave_retired_lists_empty():
    entries = [
        {"id": "B", "recent": 25, "prior": 0},
        {"id": "A", "recent": 25, "prior": 0},
        {"id": "C", "recent": None, "prior": None},
        {"id": "D", "recent": 70, "prior": 56},
    ]
    result = rankings(entries)
    assert [item["id"] for item in result["active"]] == ["D", "A", "B"]
    assert [item["id"] for item in result["emerging"]] == ["A", "B"]
    assert result["emerging"][0]["growth"] is None
    # Pages that predate the two retired rankings still require their lists.
    assert result["repeated"] == result["diverse"] == []


DOCUMENT = "SYN-2025-0001-0001"


def legacy_checkpoint(database, observed):
    """A checkpoint as written when the feed also analyzed comment text."""
    candidate = {
        "id": DOCUMENT,
        "title": "A fictional rule",
        "agency": "SYN",
        "objectId": "internal",
        "scope": "document",
        "url": f"https://www.regulations.gov/document/{DOCUMENT}",
    }
    with closing(sqlite3.connect(database)) as db, db:
        db.executescript("""
            CREATE TABLE scopes (id TEXT PRIMARY KEY, candidate TEXT, observed TEXT);
            CREATE TABLE attempts (scope TEXT PRIMARY KEY, attempted TEXT);
            CREATE TABLE records (scope TEXT, id TEXT, revision TEXT, row TEXT);
            CREATE TABLE analyses (scope TEXT PRIMARY KEY, revision TEXT, metrics TEXT);
            CREATE TABLE attachment_bodies (body TEXT);
        """)
        db.execute(
            "INSERT INTO scopes VALUES (?, ?, ?)", (DOCUMENT, json.dumps(candidate), observed)
        )
        db.execute("INSERT INTO records VALUES ('s', 'c', 'r', ?)", ("stored comment " * 5000,))


def run_job(tmp_path, monkeypatch, api):
    """Run the scheduled command against a fake Regulations.gov."""
    monkeypatch.setattr(requests.Session, "get", lambda _session, url, **kwargs: api(url, kwargs))
    feed, state = tmp_path / "discovery.json", tmp_path / "state"
    monkeypatch.setattr(
        sys, "argv", ["refresh_discovery.py", "--state", str(state), "--feed", str(feed)]
    )
    pipeline.main()
    return json.loads(feed.read_bytes()), state


def reply(status, body):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def test_job_counts_comments_and_migrates_an_older_checkpoint(tmp_path, monkeypatch):
    today = datetime.now(UTC).date()
    (tmp_path / "state").mkdir()
    legacy_checkpoint(tmp_path / "state/discovery.sqlite3", today.isoformat())
    monkeypatch.setenv("REGULATIONS_GOV_API_KEY", "synthetic")
    posted = [today - timedelta(days=1)] * 40 + [today - timedelta(days=10)] * 10
    urls = []

    def api(url, kwargs):
        urls.append(url)
        params = kwargs.get("params") or {}
        rows = []
        if "filter[commentOnId]" in params:
            rows = [
                {"id": f"C-{i}", "attributes": {"postedDate": f"{day}T12:00:00Z"}}
                for i, day in enumerate(posted)
            ]
        meta = {"totalElements": len(rows), "lastPage": True, "pageNumber": 1}
        return reply(200, {"data": rows, "meta": meta})

    feed, state = run_job(tmp_path, monkeypatch, api)
    for category in ("active", "emerging"):
        (row,) = feed["categories"][category]
        assert (row["total"], row["recent"], row["prior"], row["increase"]) == (50, 40, 10, 30)
    assert feed["categories"]["repeated"] == feed["categories"]["diverse"] == []
    # Two listings, then a total and one page of dates. No comment is opened.
    assert len(urls) == 4 and not any("/comments/" in url for url in urls)
    database = state / "discovery.sqlite3"
    assert b"stored comment" not in database.read_bytes()
    verify_upload(state, tmp_path / "discovery.json")


def test_job_keeps_the_previous_feed_when_rate_limited(tmp_path, monkeypatch):
    monkeypatch.setenv("REGULATIONS_GOV_API_KEY", "synthetic")
    previous = {
        "schemaVersion": 1,
        "generatedAt": "2026-12-20T00:00:00Z",
        "candidateCount": 1,
        "categories": {
            "active": [],
            "emerging": [],
            "repeated": [{"id": DOCUMENT}],
            "diverse": [],
        },
    }
    (tmp_path / "discovery.json").write_text(json.dumps(previous), encoding="utf-8")
    urls = []

    def api(url, _kwargs):
        urls.append(url)
        return reply(429, {})

    feed, state = run_job(tmp_path, monkeypatch, api)
    assert len(urls) == 1
    assert feed["generatedAt"] == previous["generatedAt"]
    assert feed["categories"]["repeated"] == []
    verify_upload(state, tmp_path / "discovery.json")


def test_job_requires_an_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("REGULATIONS_GOV_API_KEY", raising=False)
    with pytest.raises(KeyError, match="REGULATIONS_GOV_API_KEY"):
        run_job(tmp_path, monkeypatch, lambda *_: pytest.fail("Unexpected request"))


def test_upload_refuses_a_checkpoint_with_other_data(tmp_path):
    legacy_checkpoint(tmp_path / "discovery.sqlite3", "2026-12-20")
    (tmp_path / "manifest.json").write_text("{}")
    feed = tmp_path / "discovery.json"
    feed.write_text("{}")
    with pytest.raises(ValueError, match="must not be uploaded"):
        verify_upload(tmp_path, feed)


def test_restore_rejects_a_corrupt_newer_checkpoint(tmp_path, monkeypatch):
    import io
    import zipfile

    database = tmp_path / "original.sqlite3"
    legacy_checkpoint(database, "2026-12-20")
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
                    "sha256": pipeline.file_digest(database),
                    "feedSha256": pipeline.file_digest(tmp_path / "source.json"),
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
    assert pipeline.file_digest(directory / "discovery.sqlite3") == pipeline.file_digest(database)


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
    output = subprocess.check_output([sys.executable, "-c", code], timeout=5)
    assert output.strip() == b"ok"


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


def test_incomplete_feed_with_no_candidates_is_accepted():

    feed = {
        "schemaVersion": 1,
        "candidateCount": 0,
        "incompleteRefresh": True,
        "categories": {category: [] for category in ("active", "emerging")},
    }
    assert validate_feed(json.dumps(feed)) == feed
    feed["incompleteRefresh"] = False
    with pytest.raises(ValueError, match="Invalid discovery feed"):
        validate_feed(json.dumps(feed))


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


def test_optional_snapshot_fields_are_validated_and_status_is_patched_in():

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


def analysis_entry(**changes):
    return {
        "id": "syn-2025-0001-0001",
        "title": "Synthetic water rule",
        "agency": "SYN",
        "insight": "Words that stand out: professional degree (51%), graduate (41%).",
        "records": 500,
        "sourceTotal": 19629,
        **changes,
    }


def staged_page(public, entry):
    import automatic_featured

    automatic_featured.stage_assets([({**entry, "sha256": "0" * 64}, b'{"dataset": {}}')], public)
    return (public / "analyses" / entry["id"] / "index.html").read_text(encoding="utf-8")


def test_analysis_page_uses_the_site_image_without_pillow(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", None)
    monkeypatch.delitem(sys.modules, "PIL.Image", raising=False)
    monkeypatch.delitem(sys.modules, "PIL.ImageFont", raising=False)

    page = staged_page(tmp_path, analysis_entry())

    site = "https://willjobs.com/regulations-public-comments/social.png"
    assert f'<meta property="og:image" content="{site}">' in page
    assert '<meta property="og:image:width" content="1200">' in page
    assert '<meta property="og:image:height" content="630">' in page
    assert '<meta name="twitter:card" content="summary_large_image">' in page
    assert not (tmp_path / "analyses/syn-2025-0001-0001/social.png").exists()


def test_analysis_page_links_its_own_image_and_one_failure_keeps_the_rest(tmp_path, monkeypatch):
    import social_images

    def card(entry):
        if entry["id"] == "broken":
            raise OSError("no font")
        return b"synthetic image"

    monkeypatch.setattr(social_images, "analysis_card", card)

    own = staged_page(tmp_path, analysis_entry(title='A "quoted" rule'))
    other = staged_page(tmp_path, analysis_entry(id="broken"))

    version = hashlib.sha256(b"synthetic image").hexdigest()[:12]
    assert f"analyses/syn-2025-0001-0001/social.png?v={version}" in own
    assert 'og:image:alt" content="A &quot;quoted&quot; rule. Words that stand out' in own
    assert 'content="https://willjobs.com/regulations-public-comments/social.png"' in other


def test_social_image_text_wraps_inside_its_box():
    from social_images import LATIN, clamp, fit, wrap

    text = "Words that stand out: professional degree (51%), graduate (41%), shortages (40%)."
    lines = wrap(text, 30, len)
    assert " ".join(lines) == text
    assert all(len(line) <= 30 and not line.startswith("(") for line in lines)
    assert wrap("unbreakable", 5, len) is None

    size, lines = fit(text, 800, 200, (80, 40), lambda size: lambda value: len(value) * size / 2)
    assert size == 40
    assert " ".join(lines) == text
    with pytest.raises(ValueError, match="does not fit"):
        fit(text, 100, 50, (80,), lambda size: lambda value: len(value) * size)

    assert clamp("one two three", 20, 2, len) == ["one two three"]
    clamped = clamp("one two three four five six", 9, 2, len)
    assert len(clamped) == 2
    assert clamped[-1].endswith("…")

    assert LATIN.fullmatch("Café “rules” cost €5")
    assert not LATIN.fullmatch("水")


def test_social_images_are_drawn_at_the_declared_size():
    pytest.importorskip("PIL")
    import social_images

    if not social_images.FONTS.is_dir():
        pytest.skip("The Explorer fonts are not installed")
    for image in (social_images.analysis_card(analysis_entry()), social_images.site_card()):
        assert image.startswith(b"\x89PNG")
        assert int.from_bytes(image[16:20]) == social_images.WIDTH
        assert int.from_bytes(image[20:24]) == social_images.HEIGHT

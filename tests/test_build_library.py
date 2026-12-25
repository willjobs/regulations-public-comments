"""The library builder against a fake archive, with synthetic comments and vectors."""

import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote

import pytest
import requests

from regulations_public_comments.analytics import EmbeddingModel, Token

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_library  # noqa: E402
from automatic_featured import load_package, stage  # noqa: E402

pytest.importorskip("sklearn")

ENTRY = {"document": "SYN-2025-0001-0001", "agency": "SYN", "title": "A fictional rule"}
OTHER = {"document": "SYN-2025-0002-0001", "agency": "SYN", "title": "Another fictional rule"}
TEMPLATE = (
    "Please withdraw this fictional rule because it would harm the imaginary wetlands near our "
    "town and the people who rely on them for their daily work and recreation every year."
)


class Provider:
    model = EmbeddingModel("synthetic", "1" * 40, 2)
    max_tokens = 256

    def __init__(self):
        self.encoded = 0

    def tokenize(self, text):
        return [Token(1 + len(text) % 7, 0, len(text))]

    def encode(self, batch):
        self.encoded += len(batch)
        return [[1.0, ids[0] / 10] for ids in batch]


def resource(docket, number, text, **attributes):
    identifier = f"{docket}-{number:04d}"
    return {
        "data": {
            "id": identifier,
            "attributes": {
                "comment": text,
                "postedDate": f"2025-03-{1 + number % 3:02d}T05:00:00Z",
                "docketId": docket,
                "commentOn": "0900synthetic",
                "commentOnDocumentId": f"{docket}-0001",
                "withdrawn": False,
                "modifyDate": "2025-03-05T00:00:00Z",
                "firstName": "Fictional",
                **attributes,
            },
        }
    }


def files_for(entry, resources):
    prefix = build_library.comment_prefix(entry)
    return {f"{prefix}{name}.json": json.dumps(value).encode() for name, value in resources.items()}


def docket_files(entry=ENTRY, repeats=30, extra=None):
    docket = entry["document"].rsplit("-", 1)[0]
    resources = {}
    for number in range(2, repeats + 2):
        resources[f"{docket}-{number:04d}"] = resource(docket, number, TEMPLATE)
    for number in range(100, 105):
        resources[f"{docket}-{number:04d}"] = resource(
            docket, number, f"A distinct fictional remark about topic {'x' * number}."
        )
    return files_for(entry, resources | (extra or {}))


class FakeS3:
    """Serve paginated listings and objects, optionally failing chosen keys."""

    def __init__(self, files, page=7):
        self.files = dict(files)
        self.page = page
        self.broken = set()
        self.fetched = []

    def get(self, url, params=None, limit=None):
        if params is not None:
            keys = sorted(key for key in self.files if key.startswith(params["prefix"]))
            start = int(params.get("continuation-token", 0))
            contents = "".join(
                f"<Contents><Key>{key}</Key><Size>{len(self.files[key])}</Size>"
                f"<ETag>{hashlib.md5(self.files[key]).hexdigest()}</ETag></Contents>"
                for key in keys[start : start + self.page]
            )
            more = start + self.page < len(keys)
            return (
                '<?xml version="1.0"?><ListBucketResult '
                'xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<IsTruncated>{str(more).lower()}</IsTruncated>"
                + (f"<NextContinuationToken>{start + self.page}</NextContinuationToken>" * more)
                + f"{contents}</ListBucketResult>"
            ).encode()
        key = unquote(url.removeprefix(f"{build_library.MIRROR}/"))
        self.fetched.append(key)
        if key in self.broken:
            raise requests.ConnectionError("synthetic failure")
        return self.files[key]


def no_sleep(_):
    pass


def build(tmp_path, mirror, dockets=(ENTRY,), prior=None, name="featured.zip", **options):
    provider = Provider()
    destination = tmp_path / name
    assets, failures = build_library.build_library(
        list(dockets),
        prior or destination,
        destination,
        mirror=mirror,
        provider=lambda: provider,
        threads=4,
        sleep=no_sleep,
        **options,
    )
    return {entry["document"]: (entry, json.loads(raw)) for entry, raw in assets}, failures


def test_listing_dedupes_filters_and_screens(tmp_path):
    docket = "SYN-2025-0001"
    duplicate = resource(docket, 2, TEMPLATE)
    extra = {
        f"{docket}-0002(1)": duplicate,
        f"{docket}-0200": resource(docket, 200, "Gone.", withdrawn=True),
        f"{docket}-0201": resource(docket, 201, "Write to person@example.com today."),
        f"{docket}-0202": resource(docket, 202, "Elsewhere.", commentOnDocumentId=f"{docket}-0009"),
        f"{docket}-0203": resource(docket, 203, "Fallback parent.", commentOnDocumentId=None),
        f"{docket}-0204": resource(
            docket, 204, "Unknown parent.", commentOnDocumentId=None, commentOn="0900other"
        ),
        f"{docket}-0205": resource(docket, 205, None),
    }
    mirror = FakeS3(docket_files(extra=extra))
    results, failures = build(tmp_path, mirror)
    assert not failures
    entry, snapshot = results[ENTRY["document"]]
    dataset = snapshot["dataset"]
    full = dataset["fullAnalysis"]
    # 30 templates, 5 distinct, contact, fallback parent and a blank comment.
    assert full["comments"] == dataset["provenance"]["sourceTotal"] == 38
    assert sum(count for _, count in dataset["postedCounts"]) == 38
    assert full["analyzed"] == 36
    assert (full["distinct"], full["repeated"], full["groupCount"]) == (7, 30, 1)
    assert full["groups"][0]["count"] == 30
    assert full["groups"][0]["share"] == round(30 / 36, 4)
    ids = {record["id"] for record in dataset["records"]}
    assert f"{docket}-0203" in ids
    assert not ids & {f"{docket}-{number}" for number in ("0200", "0201", "0202", "0204")}
    assert "person@example.com" not in json.dumps(snapshot)
    assert "Fictional" not in json.dumps(snapshot)
    assert entry["insight"] == "30 of 36 analyzed comments closely match one text."
    assert full["failed"] == 0 and "verified" not in full


def test_full_numbers_cover_every_comment_while_records_are_a_sample(tmp_path, monkeypatch):
    monkeypatch.setattr(build_library, "CURATED_SAMPLE", 10)
    results, _ = build(tmp_path, FakeS3(docket_files()))
    _, snapshot = results[ENTRY["document"]]
    dataset = snapshot["dataset"]
    ids = [f"SYN-2025-0001-{number:04d}" for number in [*range(2, 32), *range(100, 105)]]
    expected = sorted(sorted(ids, key=lambda key: hashlib.sha256(key.encode()).digest())[:10])
    assert [record["id"] for record in dataset["records"]] == expected
    provenance = dataset["provenance"]
    assert (provenance["sampling"], provenance["sourceTotal"], provenance["recordLimit"]) == (
        "random",
        35,
        10,
    )
    full = dataset["fullAnalysis"]
    assert full["groups"][0]["count"] == 30
    members = [member for message in dataset["messages"] for member in message["members"]]
    assert sorted(members) == expected
    for message in dataset["messages"]:
        assert ("groupId" in message) == (len(message["members"]) > 1)
    used = {message["topic"] for message in dataset["messages"] if "topic" in message}
    assert used == {topic["id"] for topic in dataset["topics"]}
    assigned = sum(topic["submissions"] for topic in full["topics"])
    assert assigned + full["unassigned"]["submissions"] == full["analyzed"] == 35


def test_a_lone_sampled_member_of_a_group_has_no_group_id(tmp_path, monkeypatch):
    monkeypatch.setattr(build_library, "CURATED_SAMPLE", 1)
    results, _ = build(tmp_path, FakeS3(docket_files()))
    dataset = results[ENTRY["document"]][1]["dataset"]
    (message,) = dataset["messages"]
    assert message["members"] == [dataset["records"][0]["id"]]
    assert "groupId" not in message and message["point"] == [0.5, 0.5]


def test_failures_are_tolerated_only_at_a_small_rate(tmp_path, monkeypatch):
    mirror = FakeS3(docket_files())
    mirror.broken.add(sorted(mirror.files)[0])
    results, failures = build(tmp_path, mirror)
    assert failures == [ENTRY["document"]] and not results
    monkeypatch.setattr(build_library, "FAILURE_RATE", 0.05)
    results, failures = build(tmp_path, mirror)
    assert not failures
    assert results[ENTRY["document"]][1]["dataset"]["fullAnalysis"]["failed"] == 1


def test_unchanged_listings_are_reused_and_a_failed_docket_keeps_its_entry(tmp_path):
    mirror = FakeS3(docket_files() | docket_files(OTHER))
    first, failures = build(tmp_path, mirror, (ENTRY, OTHER))
    assert not failures and len(first) == 2
    mirror.fetched.clear()
    second, _ = build(tmp_path, mirror, (ENTRY, OTHER))
    assert mirror.fetched == []
    assert {key: value[1] for key, value in second.items()} == {
        key: value[1] for key, value in first.items()
    }
    # One docket changes and fails, while the other changes and is rebuilt.
    prefix = build_library.comment_prefix(ENTRY)
    mirror.files[f"{prefix}SYN-2025-0001-0900.json"] = b"not json"
    docket = "SYN-2025-0002"
    mirror.files |= files_for(
        OTHER, {f"{docket}-0900": resource(docket, 900, "A new fictional remark.")}
    )
    third, failures = build(tmp_path, mirror, (ENTRY, OTHER))
    assert failures == [ENTRY["document"]]
    assert third[ENTRY["document"]][1] == first[ENTRY["document"]][1]
    assert third[OTHER["document"]][1]["dataset"]["fullAnalysis"]["comments"] == 36
    # Building one document leaves the other entry in place.
    fourth, failures = build(tmp_path, mirror, (ENTRY, OTHER), only=[OTHER["document"]])
    assert not failures and len(fourth) == 2


def test_library_package_stages_and_has_its_own_age_limit(tmp_path, monkeypatch):
    build(tmp_path, FakeS3(docket_files()))
    package = tmp_path / "featured.zip"
    stage(package, tmp_path / "public", **build_library.LIBRARY_LIMITS)
    feed = json.loads((tmp_path / "public/featured.json").read_bytes())
    assert [row["document"] for row in feed["datasets"]] == [ENTRY["document"]]
    later = datetime.fromtimestamp(datetime.now(UTC).timestamp() + 20 * 86_400, UTC)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return later

    monkeypatch.setattr("automatic_featured.datetime", Later)
    assert load_package(package) == []
    assert len(load_package(package, **build_library.LIBRARY_LIMITS)) == 1


def test_verification_drops_comments_no_longer_published(tmp_path, monkeypatch):
    published = {f"SYN-2025-0001-{number:04d}" for number in range(3, 32)}
    monkeypatch.setattr(
        build_library,
        "verify_listing",
        lambda api, document: {
            "published": published,
            "officialSummary": None,
            "officialStatus": {"documentType": "Proposed Rule"},
        },
    )
    results, _ = build(tmp_path, FakeS3(docket_files()), api=object())
    dataset = results[ENTRY["document"]][1]["dataset"]
    assert dataset["fullAnalysis"]["comments"] == 29
    assert dataset["fullAnalysis"]["verified"] == datetime.now(UTC).date().isoformat()
    assert dataset["officialStatus"] == {"documentType": "Proposed Rule"}

    def unavailable(api, document):
        raise requests.ConnectionError

    monkeypatch.setattr(build_library, "verify_listing", unavailable)
    kept, failures = build(tmp_path, FakeS3(docket_files()), api=object())
    assert failures == [ENTRY["document"]]
    assert kept[ENTRY["document"]][1]["dataset"] == dataset


def test_dockets_file_and_listing_are_validated(tmp_path):
    assert build_library.load_dockets(build_library.DOCKETS)
    path = tmp_path / "dockets.json"
    for entries in (
        [],
        [ENTRY, ENTRY],
        [{**ENTRY, "extra": "no"}],
        [{**ENTRY, "document": "../x"}],
        [{**ENTRY, "mirrorFolder": "a/b"}],
        [{key: value for key, value in ENTRY.items() if key != "title"}],
    ):
        path.write_text(json.dumps(entries), encoding="utf-8")
        with pytest.raises(ValueError):
            build_library.load_dockets(path)
    with pytest.raises(ValueError):
        build_library.parse_listing(b'<!DOCTYPE a [<!ENTITY b "c">]><ListBucketResult/>')
    with pytest.raises(ValueError):
        build_library.parse_listing(b"<Error/>")


def test_insight_does_not_claim_more_than_wording_matches():
    def insight(groups, repeated):
        full = {"analyzed": 6452, "repeated": repeated, "groups": [{"count": n} for n in groups]}
        return build_library.insight_for({"fullAnalysis": full})

    assert (
        insight([3000, 2000, 900], 5900)
        == "5,900 of 6,452 analyzed comments closely match one of 3 texts."
    )
    assert (
        insight([5, 4], 9)
        == "9 of 6,452 analyzed comments closely match at least one other comment."
    )
    assert insight([], 0) == "6,452 comments analyzed, with no closely matching wording found."

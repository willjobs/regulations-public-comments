"""The library builder against a fake archive, with synthetic comments and vectors."""

import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote

import pytest
import requests

from regulations_public_comments.analytics import EmbeddingModel, Token

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_library  # noqa: E402
import library_text  # noqa: E402
import library_topics  # noqa: E402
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

    def save(self, url, path, limit, *, truncate=False):
        key = unquote(url.removeprefix(f"{build_library.MIRROR}/"))
        self.fetched.append(key)
        if key in self.broken:
            raise requests.ConnectionError("synthetic failure")
        data = self.files[key]
        if len(data) > limit and not truncate:
            raise ValueError("Oversized archive response")
        path.write_bytes(data[:limit])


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
    # 30 templates, 5 distinct, contact, fallback parent and a blank comment. The contact
    # comment is counted but not shown.
    assert full["comments"] == dataset["provenance"]["sourceTotal"] == 38
    assert sum(count for _, count in dataset["postedCounts"]) == 38
    assert full["analyzed"] == 37 and full["countedOnly"] == 1
    assert (full["distinct"], full["repeated"], full["groupCount"]) == (8, 30, 1)
    assert full["groups"][0]["count"] == 30
    assert full["groups"][0]["share"] == round(30 / 37, 4)
    ids = {record["id"] for record in dataset["records"]}
    assert f"{docket}-0203" in ids
    assert not ids & {f"{docket}-{number}" for number in ("0200", "0201", "0202", "0204")}
    assert "person@example.com" not in json.dumps(snapshot)
    assert "Fictional" not in json.dumps(snapshot)
    assert entry["insight"] == "81% of comments closely match a single text."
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


def test_stored_analyses_are_rebuilt_for_a_new_version_but_not_a_code_edit(monkeypatch):
    listing = [("key", "1", "etag", "")]
    before = build_library.input_fingerprint(ENTRY, listing)
    assert build_library.input_fingerprint(ENTRY, listing) == before
    for name in (
        "LIBRARY_ANALYSIS_VERSION",
        "WORDS_VERSION",
        "LIBRARY_TOPIC_VERSION",
        "DUPLICATE_VERSION",
        "MINILM_REVISION",
    ):
        with monkeypatch.context() as patch:
            patch.setattr(build_library, name, "changed")
            assert build_library.input_fingerprint(ENTRY, listing) != before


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


def test_insight_leads_with_dominant_texts_or_else_standout_words():
    def insight(groups, words=(), analyzed=6452):
        full = {"analyzed": analyzed, "groups": [{"count": n} for n in groups]}
        full["words"] = [{"term": term, "query": term, "count": n} for term, n in words]
        return build_library.insight_for({"fullAnalysis": full})

    words = [("harbors", 3200), ("ferry", 645)]
    assert insight([3000, 2000, 900], words) == (
        "91% of comments closely match one of three texts."
    )
    assert insight([6450]) == "99% of comments closely match a single text."
    assert insight([500, 400], words) == "Words that stand out: harbors (50%), ferry (10%)."
    assert insight([5, 4]) == "6,452 comments analyzed."


BODY = "We farm near the imaginary river. Please keep the fictional rule as it stands today."
SIGNED = [
    "Sincerely, Zelda Quimby zelda@example.com 12 Nowhere Lane Faketon, Vermont 05001",
    "Sincerely,\nZelda Quimby\nFaketon, VT 05001",
    "Thank you.Sincerely, zq [email] the lane road Faketon , Colorado 80403",
    "<br/><br/>Thank you.<br/><br/>Sincerely,<br/>Zelda Quimby<br/>555-010-0199",
    "Zelda Quimby zelda@example.com 12 Nowhere Ln. Faketon, Vermont 05001",
    "\nZelda Quimby\n12 Nowhere St.\nFaketon, VT 05001",
    "Best regards, Ms. Zelda Quimby OR",
]


@pytest.mark.parametrize("signature", SIGNED)
def test_trailing_signatures_are_removed_for_analysis(signature):
    assert library_text.analysis_text(f"{BODY} {signature}") == BODY


@pytest.mark.parametrize(
    "text",
    [
        BODY,
        f"{BODY} Thank you. We will be watching what you do with it.",
        "Sincerely, I believe that this fictional rule is wrong and should be withdrawn.",
        "Thank you, but no. The imaginary river must not be sold to anyone at all.",
        f"Thank you for reading. {BODY} " + "The river matters to all of us. " * 20 + "Truly.",
        "I moved to Faketon, Vermont 05001 and I do not want this rule to pass.",
        f"{BODY} Do not do it.",
        f"{BODY}\nStop the sale of the river.",
        "Sincerely, Zelda Quimby",
    ],
)
def test_the_signature_rule_never_cuts_the_body(text):
    assert library_text.analysis_text(text) == text


def test_contacts_in_the_body_are_masked_without_losing_the_sentences_around_them():
    text = f"Write to me at zq@example.com if you have questions about this. {BODY}"
    assert library_text.analysis_text(text) == (
        f"Write to me at if you have questions about this. {BODY}"
    )
    assert library_text.has_contact("zq&#64;example.com")
    assert library_text.has_contact("Call (555) 010-0199")


def test_placeholders_are_short_pointers_to_a_file():
    assert library_text.is_placeholder("See attached file(s)")
    assert library_text.is_placeholder("Please see the enclosed comment letter.")
    assert not library_text.is_placeholder("I oppose this rule. See attached.")
    assert not library_text.is_placeholder("Short remark")
    assert not library_text.is_placeholder("See attached. " + "More words here. " * 10)


def test_shared_wording_needs_enough_writers():
    shared = "This invented sentence is in every copy. So is this second invented sentence."
    texts = [f"Opening number {n}. {shared} Closing number {n}." for n in range(6)]
    assert library_text.shared_wording(texts) == shared
    assert library_text.shared_wording(texts[:4]) is None
    # A run in fewer than half of the members is not shared.
    others = [f"Something else entirely, number {n}." for n in range(7)]
    assert library_text.shared_wording(texts + others) is None
    assert library_text.shared_wording(["Too short."] * 9) is None
    # The contact screen applies to shared wording too.
    assert library_text.shared_wording([f"{shared} Mail zq@example.com now."] * 5) is None


class TwoThemes(Provider):
    """Vectors that separate two invented themes."""

    def tokenize(self, text):
        theme = 1 if "orchard" in text else 2 if "harbor" in text else 3
        return [Token(theme * 100 + len(text) % 13, 0, len(text))]

    def encode(self, batch):
        axes = {1: [1.0, 0.0, 0.0], 2: [0.0, 1.0, 0.0], 3: [0.0, 0.0, 1.0]}
        return [[value + (ids[0] % 100) / 1000 for value in axes[ids[0] // 100]] for ids in batch]

    model = EmbeddingModel("synthetic", "1" * 40, 3)


def themed_text(theme, number):
    words = "alpha bravo carol delta echo foxtrot golf hotel india juliet kilo lima".split()
    filler = " ".join(words[(number + step * 5) % 12] for step in range(8))
    return f"The {theme} floods every spring. {filler} {number}."


def signed(number):
    return f" Sincerely, Zelda{number} Quimby zelda{number}@example.com Faketon, Vermont 05001"


def themed_rows():
    """Two themes, one signed campaign with and one without a contact-free copy."""
    texts = [themed_text("orchard", n) for n in range(8)]
    texts += [themed_text("harbor", n) + signed(n) for n in range(8)]
    lantern = (
        "Our invented lantern festival depends on this meadow staying open to every visitor "
        "who walks there. We ask the fictional bureau to keep the current wording in place."
    )
    texts += [lantern + signed(n) for n in range(20, 29)]
    bridge = (
        "The pretend bridge toll would fall hardest on people who cross it twice a day to "
        "reach their work at the imaginary cannery on the far bank of the water."
    )
    texts += [bridge + signed(n) for n in range(40, 43)]
    kite = (
        "Kite flying on the made up bluff has been a family habit for many years and the "
        "closure would end it without any reason that we have been able to find anywhere."
    )
    texts += [kite + signed(50), kite, kite + signed(51)]
    texts += ["See attached file(s)"] * 3
    return [
        build_library.slim_row(json.dumps(resource("SYN-2025-0001", 1000 + n, text)).encode())
        for n, text in enumerate(texts)
    ]


def test_contact_comments_are_counted_and_never_published():
    rows = themed_rows()
    hidden = {row["commentId"] for row in rows if library_text.has_contact(row["comment"])}
    snapshot, _ = build_library.build_snapshot(ENTRY, rows, TwoThemes())
    dataset = snapshot["dataset"]
    full = dataset["fullAnalysis"]
    # The three pointers to a file are counted but not compared.
    assert full["comments"] == len(rows) == full["analyzed"] + 3
    assert full["countedOnly"] == len(hidden) == 22
    assert full["attachmentOnly"] == {"submissions": 3}
    published = json.dumps(snapshot)
    assert not any(key in published for key in hidden)
    for private in ("Zelda", "zelda", "Quimby", "Faketon", "Vermont", "05001", "@example"):
        assert private.casefold() not in published.casefold()
    groups = {group["count"]: group for group in full["groups"]}
    # Nine signed copies of one letter have no contact-free member.
    assert groups[9]["representative"]["sharedWording"] is True
    assert set(groups[9]["representative"]) == {"sharedWording", "text"}
    assert groups[9]["representative"]["text"].startswith("Our invented lantern festival")
    assert groups[9]["shown"] == []
    # Three copies are too few to publish anything but the count.
    assert "representative" not in groups[3]
    topics = full["topics"]
    assert topics
    for topic in topics:
        assert all(set(example) == {"id", "text"} for example in topic["examples"])
        assert not any(word.startswith("attach") for word in topic["keywords"])
    total = sum(topic["submissions"] for topic in topics)
    assert total + full["unassigned"]["submissions"] == full["analyzed"]


def test_a_contact_free_member_represents_its_group():
    text = (
        "Kite flying on the made up bluff has been a family habit for many years and the "
        "closure would end it without any reason that we have been able to find anywhere."
    )
    rows = [
        build_library.slim_row(
            json.dumps(resource("SYN-2025-0001", 1000 + n, text + tail)).encode()
        )
        for n, tail in enumerate([signed(1), "", signed(2)])
    ]
    snapshot, _ = build_library.build_snapshot(ENTRY, rows, TwoThemes())
    (group,) = snapshot["dataset"]["fullAnalysis"]["groups"]
    assert group["count"] == 3
    assert group["representative"]["id"] == "SYN-2025-0001-1001"
    assert group["shown"] == ["SYN-2025-0001-1001"]


def test_a_dominant_cluster_is_divided_only_with_support(monkeypatch):
    np = pytest.importorskip("numpy")
    random = np.random.default_rng(1)
    blob = random.normal(0, 0.02, (40, 20))
    halves = np.eye(20)[0] + blob
    halves[20:] += np.eye(20)[1] * 0.6
    monkeypatch.setattr(library_topics, "DOMINANT_SHARE", 0.4)
    parts = library_topics._split(halves / np.linalg.norm(halves, axis=1, keepdims=True), 5)
    assert len(set(parts[:20])) == len(set(parts[20:])) == 1 and parts[0] != parts[-1]
    # Directions scattered evenly about one centre have no parts worth publishing.
    noise = np.eye(20)[0] * 3 + random.normal(0, 1, (200, 20))
    assert library_topics._split(noise / np.linalg.norm(noise, axis=1, keepdims=True), 5) is None

    vectors = np.vstack([halves, np.eye(20)[5] + random.normal(0, 0.02, (10, 20))])
    found = library_topics.cluster_messages(vectors, min_cluster_size=5, min_samples=3)
    again = library_topics.cluster_messages(vectors, min_cluster_size=5, min_samples=3)
    assert found == again
    assert max(map(len, found)) <= 0.4 * len(vectors)


def test_keywords_need_support_in_several_messages():
    texts = [f"orchard flooding zelda{n % 2}" for n in range(6)]
    texts += [f"harbor dredging number {n}" for n in range(6)]
    first, second = library_topics.topic_keywords(texts, [range(6), range(6, 12)])
    assert first == ["orchard flooding"] and any("harbor" in word for word in second)
    assert not any("zelda" in word for word in first)


@pytest.mark.parametrize(
    "text",
    [
        "Write from 12 Nowhere Lane, please.",
        "I live at 475 N.E. Example Dr and object.",
        "475 N.E. EXAMPLE DRIVE, SUITE 210",
        "111 W. 70th St.",
        "at 123 main street, apt 4",
        "PO Box 125",
        "P.O. Box 3",
        "Post Office Box 9",
        "HC 63 Box 12",
        "4455 County Road 12",
        "Faketon, VT 05001",
        "Faketon, co 80403-1234",
        "Faketon,\nVermont 05001",
        "zq at example dot com",
        "zq (at) example (dot) org",
        "zq @ example.com",
        "Call 5555550199",
        "12&nbsp;Nowhere&nbsp;Road",
    ],
)
def test_addresses_and_hidden_contacts_are_screened(text):
    assert library_text.has_contact(f"A fictional remark. {text}")


@pytest.mark.parametrize(
    "text",
    [
        "See 43 CFR 4100 and 88 FR 19583.",
        "Send it to 1200 New Jersey Avenue SE, Washington, DC 20590.",
        "Bureau of Land Management, 1849 C St. NW, Washington, DC 20240",
        "APHIS, 4700 River Road, Unit 118, Riverdale, MD 20737",
        "We moved 100 cattle down the road.",
        "The 2010 South Trail Fire burned 15,000 acres.",
        "In 2025 the Bureau closed 3 Million Acres Of The Way.",
        "Docket BLM-2025-0001-5555550199 and ID 0900006480123456.",
        "It costs $5555550199 or 12 percent of the road budget.",
        "We met at noon dot the i and cross the t.",
    ],
)
def test_citations_and_agency_addresses_are_not_personal(text):
    assert not library_text.has_contact(text)


def test_screens_stay_fast_on_long_input():
    started = time.monotonic()
    for unit in ("1 ", "a.", "12 Ab ", ", CA ", "12345 ", " ", "x at ", "9 N "):
        library_text.has_contact(unit * 30_000)
    assert time.monotonic() - started < 10


def test_addresses_are_masked_in_analysis_text():
    text = f"{BODY} We are at 12 Nowhere Lane and will stay there for the season."
    assert "Nowhere" not in library_text.analysis_text(text)


def test_signed_copies_are_recognized():
    assert library_text.has_signature(f"{BODY}\nZelda Quimby")
    assert library_text.has_signature(f"{BODY} - Zelda Quimby")
    assert library_text.has_signature(f"{BODY} Sincerely, Zelda Quimby")
    assert not library_text.has_signature(BODY)


def test_an_unsigned_copy_represents_its_group():
    text = themed_text("orchard", 1) * 2
    rows = [
        build_library.slim_row(
            json.dumps(resource("SYN-2025-0001", 1000 + n, text + tail)).encode()
        )
        for n, tail in enumerate(["\nZelda Quimby", "", "\nZelda Quimby"])
    ]
    snapshot, _ = build_library.build_snapshot(ENTRY, rows, TwoThemes())
    (group,) = snapshot["dataset"]["fullAnalysis"]["groups"]
    assert group["representative"]["id"] == "SYN-2025-0001-1001"


def test_attachment_only_comments_form_no_groups():
    rows = themed_rows() + [
        build_library.slim_row(json.dumps(resource("SYN-2025-0001", 2000 + n, text)).encode())
        for n, text in enumerate(["Comment attached"] * 6 + [""] * 2)
    ]
    for row in rows[-2:]:
        row["attachmentCount"] = 1 if row["commentId"].endswith("2006") else 0
    snapshot, _ = build_library.build_snapshot(ENTRY, rows, TwoThemes())
    full = snapshot["dataset"]["fullAnalysis"]
    assert full["attachmentOnly"] == {"submissions": 10}
    assert full["comments"] == full["analyzed"] + 10 + 1
    assert all("attach" not in json.dumps(group).lower() for group in full["groups"])
    for message in snapshot["dataset"]["messages"]:
        if "groupId" in message:
            assert not any(key.startswith("SYN-2025-0001-200") for key in message["members"])


def test_keywords_never_straddle_a_boundary_or_repeat_a_word():
    texts = [
        f"Protect the economies. Tribes rely on the river and tribal {n} gatherings. "
        "Buffalo hides matter."
        for n in range(8)
    ]
    texts += [f"Harbor dredging plan number {n}." for n in range(8)]
    first, _ = library_topics.topic_keywords(texts, [range(8), range(8, 16)])
    assert "buffalo hides" in first
    assert "economies tribes" not in first
    assert not {"rely river", "protect economies"} & set(first)
    assert sum(word.startswith("trib") for term in first for word in term.split()) <= 1
    assert 3 <= len(first) <= 4


@pytest.mark.parametrize(
    "tail",
    [
        " Sincerely, Zelda Quimby, Faketon, Illinois",
        " Zelda Quimby Faketon, IL",
        "\nZelda Quimby\nFaketon, VT",
        "<br/><br/>Thank you,<br/>Zelda Quimby",
        "&lt;br/&gt;Sincerely,&lt;br/&gt;Zelda Quimby&lt;br/&gt;Director&lt;br/&gt;Friends of Nowhere",
        " SINCERELY, ZELDA QUIMBY",
        " sincerely, zelda quimby",
        " -Zelda Quimby",
        "\nZelda Quimby",
        " Thank you for your consideration.\nZelda Quimby",
    ],
)
def test_published_text_ends_with_a_mark_where_a_signature_was(tail):
    shown = library_text.hide_signature(BODY + tail)
    assert shown.startswith(BODY) and shown.endswith("\n[signature removed]")
    assert "quimby" not in shown.casefold()
    # The same holds for a text that is read alone, such as an attachment.
    assert library_text.hide_signature(shown) == shown


@pytest.mark.parametrize(
    "text",
    [
        BODY,
        "I live in Faketon, Oregon.",
        f"{BODY} I live in Faketon, Oregon.",
        f"{BODY} We camp near Faketon, Utah",
        f"{BODY} Thank you. Stop Mining",
        f"{BODY} Thank you. Wolves Matter.",
        f"{BODY}\nSave Our River",
        f"{BODY}\nThank you",
        f"{BODY} Thank you for your time. Sincerely,",
        f"{BODY} Sincerely, I hope you listen.",
        f"{BODY} Thank you, Secretary Quimby",
        f"{BODY}\nSYN-2025-0001 Docket Entry",
        "Our demands are:\nClean Air\nClean Rivers",
        "Keep Faketon Wild",
    ],
)
def test_body_text_is_never_taken_for_a_signature(text):
    assert library_text.hide_signature(text) == text


def test_a_comment_that_is_only_a_signature_keeps_only_the_mark():
    assert library_text.hide_signature("Zelda Quimby, Faketon, IL") == "[signature removed]"
    assert (
        library_text.hide_signature("Sincerely, Zelda Quimby") == "Sincerely,\n[signature removed]"
    )


def test_signature_search_stays_fast_on_long_input():
    started = time.monotonic()
    for unit in (
        "\n",
        "A ",
        "a. ",
        "Sincerely, ",
        ", CA ",
        "<",
        "<br/>",
        "thanks for ",
        "A\n",
        " ",
    ):
        library_text.hide_signature(unit * 30_000)
    assert time.monotonic() - started < 10


def test_every_published_text_hides_signatures_and_the_analysis_text_is_unchanged():
    text = themed_text("orchard", 1) * 2
    signature = " Sincerely, Zelda Quimby"
    rows = [
        build_library.slim_row(
            json.dumps(resource("SYN-2025-0001", 1000 + n, text + signature)).encode()
        )
        for n in range(6)
    ]
    snapshot, _ = build_library.build_snapshot(ENTRY, rows, TwoThemes())
    published = json.dumps(snapshot)
    assert "Quimby" not in published and "[signature removed]" in published
    assert "Signatures are removed" in snapshot["dataset"]["description"]
    assert library_text.analysis_text(text + signature) == text.strip()

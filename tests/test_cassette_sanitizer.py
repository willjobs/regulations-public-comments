import gzip
import json

import pytest
import vcr
from vcr.request import Request

from regulations_public_comments import CommentsDownloader
from tests.cassette_sanitizer import API, CassetteSanitizer, SanitizationError, replay_request

CANARY = "Xandra Canary, xandra@private.invalid, (303) 867-5309"
KEY = "secret-canary-key"


def response(payload):
    return {
        "status": {"code": 200, "message": CANARY},
        "headers": {
            "Content-Type": ["application/vnd.api+json;charset=UTF-8"],
            "Set-Cookie": [KEY],
            "Location": [f"https://private.invalid/{KEY}"],
            "X-RateLimit-Remaining": ["80"],
        },
        "body": {"string": json.dumps(payload).encode()},
    }


def resource(kind="comments", identifier="original-comment", **attributes):
    return {"id": identifier, "type": kind, "attributes": attributes, "links": {"self": CANARY}}


def test_response_schema_and_replacements():
    sanitizer = CassetteSanitizer()
    initial = response(
        {
            "data": [
                resource(
                    title=CANARY,
                    firstName=CANARY,
                    lastName=None,
                    email=CANARY,
                    phone=CANARY,
                    commentOn="real-object",
                    commentOnDocumentId="real-document",
                    withdrawn=False,
                    postedDate="2020-02-29T12:09:10Z",
                    duplicateComments=0,
                    unreviewed={CANARY: [CANARY, 3038675309]},
                ),
                resource(identifier="other-comment", title=CANARY, phone="other"),
                resource(identifier="third-comment", title="something else", withdrawn=None),
            ],
            "meta": {"pageNumber": 1, "lastPage": True, "aggregations": {CANARY: CANARY}},
        }
    )
    sanitized = sanitizer.response(initial)
    payload = json.loads(sanitized["body"]["string"])
    attrs, second, third = [item["attributes"] for item in payload["data"]]
    assert CANARY not in json.dumps(sanitized)
    assert KEY not in json.dumps(sanitized)
    assert attrs["title"] == second["title"] != third["title"]
    assert attrs["firstName"].startswith("Synthetic ")
    assert attrs["lastName"] is None and "lastName" not in second
    assert attrs["email"] == "fixture-1@example.com"
    assert attrs["phone"] == "202-555-0100" and second["phone"] == "202-555-0101"
    assert attrs["withdrawn"] is False and third["withdrawn"] is None
    assert attrs["duplicateComments"] == 0
    assert attrs["postedDate"] == "2020-02-29T12:09:10Z"
    assert "unreviewed" not in attrs
    assert payload["meta"] == {"pageNumber": 1, "lastPage": True}
    assert sanitized["headers"] == {
        "content-type": ["application/json"],
        "x-ratelimit-remaining": ["80"],
    }
    assert CassetteSanitizer().response(initial) == sanitized
    assert CassetteSanitizer(verify=True).response(sanitized) == sanitized


@pytest.mark.parametrize("body", [b"\xff\x00", b"{", b'{"data":[],"data":[]}', b'{"data":NaN}'])
def test_rejects_unsupported_body(body):
    bad = response({})
    bad["body"]["string"] = body
    with pytest.raises(SanitizationError, match=r"response\.body"):
        CassetteSanitizer().response(bad)


@pytest.mark.parametrize(
    "header, value",
    [
        ("Content-Type", ["application/pdf"]),
        ("Content-Encoding", ["unsupported"]),
    ],
)
def test_rejects_unsupported_content_header(header, value):
    bad = response({"data": []})
    bad["headers"][header] = value
    with pytest.raises(SanitizationError, match=r"response\.headers"):
        CassetteSanitizer().response(bad)


@pytest.mark.parametrize(
    "bad_request",
    [
        Request("GET", f"{API}/comments", CANARY, {}),
        Request("GET", f"{API}/comments?unreviewed={KEY}", None, {}),
        Request("GET", "https://private.invalid/v4/comments", None, {}),
    ],
)
def test_rejects_unsupported_request_without_exposing_values(bad_request):
    with pytest.raises(SanitizationError) as error:
        CassetteSanitizer().request(bad_request)
    assert CANARY not in str(error.value)
    assert KEY not in str(error.value)


def test_compressed_cassette_serialization_and_production_replay(tmp_path):
    path = tmp_path / "canary.json"
    sanitizer = CassetteSanitizer()
    config = vcr.VCR(
        serializer="json",
        record_mode="once",
        decode_compressed_response=True,
        before_record_request=sanitizer.request,
        before_record_response=sanitizer.response,
    )
    raw_request = Request(
        "GET", f"{API}/documents/real-document?api_key={KEY}", None, {"X-Api-Key": KEY}
    )
    raw_doc = response(
        {"data": resource("documents", "real-document", objectId="real-object", title=CANARY)}
    )
    compressed = gzip.compress(raw_doc["body"]["string"])
    raw_doc["headers"]["Content-Encoding"] = ["gzip"]
    raw_doc["headers"]["Content-Length"] = [str(len(compressed))]
    raw_doc["body"]["string"] = compressed

    raw_comments = Request(
        "GET",
        f"{API}/comments?filter%5BcommentOnId%5D=real-object&page%5Bsize%5D=250",
        None,
        {"Cookie": KEY},
    )
    comment = resource(commentOn="real-object", commentOnDocumentId="real-document", comment=CANARY)
    comment["relationships"] = {
        "attachments": {"data": [{"id": "real-attachment", "type": "attachments"}]}
    }
    attachment = resource(
        "attachments",
        "real-attachment",
        fileFormats=[{"fileUrl": f"https://private.invalid/{KEY}", "format": "pdf", "size": 190}],
    )
    with config.use_cassette(str(path)) as cassette:
        cassette.append(raw_request, raw_doc)
        cassette.append(raw_comments, response({"data": [comment], "included": [attachment]}))
    assert raw_request.headers["X-Api-Key"] == KEY
    assert KEY in raw_request.uri
    assert raw_doc["body"]["string"] == compressed
    text = path.read_text()
    for original in (
        "Xandra",
        "867-5309",
        "private.invalid",
        KEY,
        "real-document",
        "real-object",
        "real-attachment",
    ):
        assert original not in text

    replay = vcr.VCR(
        serializer="json",
        record_mode="none",
        match_on=("method", "uri"),
        before_record_request=replay_request,
    )
    client = CommentsDownloader("dummy")
    try:
        with replay.use_cassette(str(path)) as cassette:
            document = client.get_request_json(f"{API}/documents/fixture-documents-1")["data"]
            result = client.get_request_json(
                f"{API}/comments", {"filter[commentOnId]": document["attributes"]["objectId"]}
            )
            assert result["data"][0]["attributes"]["commentOnDocumentId"] == document["id"]
            ref = result["data"][0]["relationships"]["attachments"]["data"][0]
            assert ref["id"] == result["included"][0]["id"]
            assert result["included"][0]["attributes"]["fileFormats"] == [
                {"fileUrl": "https://example.com/fixture-files-1", "format": "pdf", "size": 190},
            ]
            assert cassette.all_played
    finally:
        client.close()

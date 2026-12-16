import json
from pathlib import Path

import pytest
from vcr.request import Request
from vcr.serialize import serialize
from vcr.serializers import jsonserializer

from tests.cassette_sanitizer import CassetteSanitizer
from tests.cassette_scenarios import INPUT_KINDS
from tests.cassette_validation import (
    CassetteValidationError,
    _scan_text,
    load_cassette_metadata,
    validate_cassette,
    validate_cassette_inventory,
)

CASSETTES = Path(__file__).parent / "cassettes"
URL = "https://api.regulations.gov/v4/comments?page%5Bsize%5D=1"
CANARY = "Sensitive Canary"
API_KEY = "recording-key-canary"


@pytest.fixture
def cassette(tmp_path):
    sanitizer = CassetteSanitizer()
    request = sanitizer.request(Request("GET", URL, None, {"X-Api-Key": API_KEY}))
    response = sanitizer.response(
        {
            "status": {"code": 200, "message": "OK"},
            "headers": {"Content-Type": ["application/json"]},
            "body": {
                "string": json.dumps(
                    {"data": [], "meta": {"totalElements": 0, "lastPage": True}}
                ).encode()
            },
        }
    )
    path = tmp_path / "sample.vcr.json"
    path.write_text(
        serialize({"requests": [request], "responses": [response]}, jsonserializer),
        encoding="utf-8",
    )
    return path


def test_recording_credential_and_fixture_validation(cassette):
    assert len(validate_cassette(cassette, API_KEY)["interactions"]) == 1


@pytest.mark.parametrize(
    ("part", "field", "value"),
    [
        ("request", "body", CANARY),
        ("request", "headers", {"Cookie": [CANARY]}),
        ("request", "uri", f"{URL}&api_key={API_KEY}"),
        ("request", CANARY, "omitted by hook"),
        ("response", "headers", {"Location": [f"https://example.net/{CANARY}"]}),
        ("response", "body", {"string": json.dumps({"data": [], CANARY: CANARY})}),
        ("response", "body", {"string": '{"data":[],"data":[],"meta":{}}'}),
        ("response", "body", {"string": '{"data":[NaN]}'}),
        ("response", "body", {"string": ["encoded", "binary"]}),
        ("response", "status", {"code": 200, "message": CANARY}),
    ],
)
def test_rejects_serialized_data_before_replay(cassette, part, field, value):
    content = json.loads(cassette.read_text(encoding="utf-8"))
    content["interactions"][0][part][field] = value
    cassette.write_text(json.dumps(content), encoding="utf-8")
    with pytest.raises(CassetteValidationError) as error:
        validate_cassette(cassette)
    message = str(error.value)
    assert f"{cassette.name} $.interactions[0].{part}" in message
    assert CANARY not in message
    assert API_KEY not in message


def test_rejects_duplicate_wrapper_fields(cassette):
    original = cassette.read_text(encoding="utf-8")
    content = original.replace('"version": 1', '"version": "hidden", "version": 1')
    cassette.write_text(content, encoding="utf-8")
    with pytest.raises(CassetteValidationError, match="expected strict JSON"):
        validate_cassette(cassette)


def test_rejects_raw_name_in_an_allowlisted_field(cassette):
    content = json.loads(cassette.read_text(encoding="utf-8"))
    body = content["interactions"][0]["response"]["body"]
    body["string"] = json.dumps(
        {
            "data": [
                {
                    "id": "fixture-comments-1",
                    "type": "comments",
                    "attributes": {"firstName": CANARY},
                }
            ],
        }
    )
    cassette.write_text(json.dumps(content), encoding="utf-8")
    with pytest.raises(
        CassetteValidationError, match="response outside the approved schema"
    ) as error:
        validate_cassette(cassette)
    assert CANARY not in str(error.value)


def test_rejects_recording_key_without_echoing_it(cassette):
    content = cassette.read_text(encoding="utf-8").replace("comments?", f"comments?{API_KEY}&")
    cassette.write_text(content, encoding="utf-8")
    with pytest.raises(CassetteValidationError, match="contains the recording credential") as error:
        validate_cassette(cassette, API_KEY)
    assert API_KEY not in str(error.value)


@pytest.mark.parametrize(
    "value",
    ["fixture-person@example.net", "+1 (703) 555-0100", "123-45-6789", "Bearer abcdef"],
)
def test_secondary_patterns_do_not_echo_matches(value):
    def fail(field, reason):
        raise CassetteValidationError(f"{field}: {reason}")

    with pytest.raises(CassetteValidationError, match=r"^\$\.field: contains") as error:
        _scan_text(value, "$.field", fail, None)
    assert value not in str(error.value)


def test_secondary_patterns_accept_reserved_contacts():
    _scan_text("fixture-person@example.com 202-555-0100", "$.field", pytest.fail, None)


@pytest.fixture
def valid_metadata():
    return {"input_id": "fixture-dockets-1", "request_count": 1, "expected": {}}


def test_loads_staging_metadata(tmp_path, valid_metadata):
    path = tmp_path / "docket.json"
    path.write_text(json.dumps(valid_metadata), encoding="utf-8")
    assert load_cassette_metadata(path, "dockets") == valid_metadata


@pytest.mark.parametrize(
    ("field", "value"),
    [("input_id", CANARY), ("request_count", True), ("item_budget", 0), (CANARY, API_KEY)],
)
def test_rejects_unapproved_staging_inputs(tmp_path, valid_metadata, field, value):
    valid_metadata[field] = value
    path = tmp_path / "docket.json"
    path.write_text(json.dumps(valid_metadata), encoding="utf-8")
    with pytest.raises(CassetteValidationError) as error:
        load_cassette_metadata(path, "dockets")
    assert CANARY not in str(error.value)
    assert API_KEY not in str(error.value)


def test_tracked_cassettes_are_safe():
    validate_cassette_inventory(CASSETTES, INPUT_KINDS)
    for name, kind in INPUT_KINDS.items():
        validate_cassette(CASSETTES / f"{name}.vcr.json")
        load_cassette_metadata(CASSETTES / f"{name}.json", kind)


@pytest.mark.parametrize("extra", ["debug.json", "raw.yaml", ".raw"])
def test_inventory_rejects_unregistered_entries(tmp_path, extra):
    (tmp_path / "docket.json").touch()
    (tmp_path / "docket.vcr.json").touch()
    (tmp_path / extra).write_text(CANARY, encoding="utf-8")
    with pytest.raises(CassetteValidationError, match="1 unexpected entries") as error:
        validate_cassette_inventory(tmp_path, ("docket",))
    assert extra not in str(error.value)
    assert CANARY not in str(error.value)


def test_inventory_rejects_missing_metadata(tmp_path):
    (tmp_path / "docket.vcr.json").touch()
    with pytest.raises(CassetteValidationError, match="1 missing"):
        validate_cassette_inventory(tmp_path, ("docket",))


def test_inventory_rejects_directory_in_place_of_metadata(tmp_path):
    (tmp_path / "docket.vcr.json").touch()
    (tmp_path / "docket.json").mkdir()
    with pytest.raises(CassetteValidationError, match="must be regular files"):
        validate_cassette_inventory(tmp_path, ("docket",))

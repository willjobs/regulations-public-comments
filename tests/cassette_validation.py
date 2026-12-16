"""Validate the serialized fixture before VCR has a chance to filter it."""

import json
import re
from copy import deepcopy
from pathlib import Path
from urllib.parse import unquote_plus

from vcr.request import Request

from tests.cassette_sanitizer import CassetteSanitizer, SanitizationError


class CassetteValidationError(ValueError):
    """A cassette failed the fixture privacy policy."""


def validate_cassette_inventory(directory, scenario_names):
    """Require exactly one cassette and one metadata file per registered scenario."""
    expected = {f"{name}{suffix}" for name in scenario_names for suffix in (".json", ".vcr.json")}
    entries = {entry.name: entry for entry in directory.iterdir()}
    missing = len(expected - entries.keys())
    unexpected = len(entries.keys() - expected)
    if missing or unexpected:
        raise CassetteValidationError(
            f"Cassette directory has {missing} missing and {unexpected} unexpected entries"
        )
    if any(entry.is_symlink() or not entry.is_file() for entry in entries.values()):
        raise CassetteValidationError("Cassette directory entries must be regular files")


_EMAIL = re.compile(r"[\w.+%-]+@[\w.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(
    r"(?<![\w-])(?:\+?1[ .-]?)?(?:\(\d{3}\)[ .-]?|\d{3}[ .-]?)"
    r"\d{3}[ .-]?\d{4}(?![\w-])"
)
_SSN = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
_CREDENTIAL = re.compile(
    r"AIza[\w-]{35}|(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|(?i:\bBearer\s+[\w.-]+|(?:api[_-]?key|token|secret|password)\s*=)"
)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("Invalid JSON number")


def _parse_json(text, fail, field):
    try:
        return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        fail(field, "expected strict JSON")


def _require_keys(value, keys, field, fail):
    if type(value) is not dict or set(value) != set(keys):
        fail(field, "unexpected or missing fields")


def _failure_for(path):
    def fail(field, reason):
        raise CassetteValidationError(f"{path.name} {field}: {reason}") from None

    return fail


def _read_text(path, fail):
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        fail("$", "cannot read UTF-8 fixture")


def _first_difference(actual, expected, path):
    """Report only field names from the approved structure."""
    if type(actual) is not type(expected):
        return path
    if isinstance(expected, dict):
        if actual.keys() != expected.keys():
            return path
        for key, value in expected.items():
            difference = _first_difference(actual[key], value, f"{path}.{key}")
            if difference:
                return difference
        return None
    if isinstance(expected, list):
        if len(actual) != len(expected):
            return path
        for index, (item, clean) in enumerate(zip(actual, expected)):
            difference = _first_difference(item, clean, f"{path}[{index}]")
            if difference:
                return difference
        return None
    return path if actual != expected else None


def _scan_text(value, field, fail, api_key):
    if api_key and api_key in value:
        fail(field, "contains the recording credential")
    if _CREDENTIAL.search(value):
        fail(field, "contains a credential-like pattern")
    if any(not match.group().endswith("@example.com") for match in _EMAIL.finditer(value)):
        fail(field, "contains a non-fixture email pattern")
    if _SSN.search(value):
        fail(field, "contains an SSN-like pattern")
    for match in _PHONE.finditer(value):
        if re.fullmatch(r"202-555-01\d\d", match.group()) is None:
            fail(field, "contains a non-fixture phone pattern")


def _scan_tree(value, path, fail, api_key):
    # Only walk approved parsed structures, so labels in paths are safe.
    if isinstance(value, dict):
        for key, item in value.items():
            field = f"{path}.{key}"
            _scan_text(key, field, fail, api_key)
            _scan_tree(item, field, fail, api_key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _scan_tree(item, f"{path}[{index}]", fail, api_key)
    elif isinstance(value, str):
        _scan_text(value, path, fail, api_key)


def _validate_request(request, path, verifier, fail, api_key):
    _require_keys(request, ("method", "uri", "body", "headers"), path, fail)
    for key in ("method", "uri"):
        if type(request[key]) is not str:
            fail(f"{path}.{key}", "expected a string")
    if request["body"] is not None:
        fail(f"{path}.body", "request bodies are unsupported")
    if request["headers"] != {}:
        fail(f"{path}.headers", "request headers are unsupported")
    try:
        # VCR logs the constructor URI at DEBUG. Validate the untrusted URI
        # without passing it through that constructor.
        parsed = Request(request["method"], "", None, {})
        parsed.uri = request["uri"]
        clean = verifier.request(parsed)
    except (SanitizationError, ValueError):
        fail(f"{path}.uri", "unexpected API request")
    if clean is None or clean.method != request["method"] or clean.uri != request["uri"]:
        fail(f"{path}.uri", "request differs from approved form")
    _scan_text(unquote_plus(request["uri"]), f"{path}.uri", fail, api_key)


def _validate_response(response, path, verifier, fail, api_key):
    _require_keys(response, ("status", "headers", "body"), path, fail)
    body_path = f"{path}.body"
    _require_keys(response["body"], ("string",), body_path, fail)
    body = response["body"]["string"]
    if type(body) is not str:
        fail(body_path, "expected a JSON string body")
    payload = _parse_json(body, fail, body_path)
    try:
        clean = verifier.response(deepcopy(response))
    except (SanitizationError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        fail(path, "response outside the approved schema")
    for key in ("status", "headers"):
        difference = _first_difference(response[key], clean[key], f"{path}.{key}")
        if difference:
            fail(difference, "response differs from approved form")
    clean_payload = json.loads(clean["body"]["string"])
    difference = _first_difference(payload, clean_payload, body_path)
    if difference:
        fail(difference, "response differs from approved form")
    _scan_tree(clean_payload, body_path, fail, api_key)
    for key in ("status", "headers"):
        _scan_tree(clean[key], f"{path}.{key}", fail, api_key)


def validate_cassette(path, api_key=None):
    """Return the parsed VCR JSON after checking the entire serialized fixture."""
    path = Path(path)
    fail = _failure_for(path)
    text = _read_text(path, fail)
    if api_key and api_key in text:
        fail("$", "contains the recording credential")
    cassette = _parse_json(text, fail, "$")
    _require_keys(cassette, ("version", "interactions"), "$", fail)
    if type(cassette["version"]) is not int or cassette["version"] != 1:
        fail("$.version", "unsupported cassette format")
    interactions = cassette["interactions"]
    if type(interactions) is not list or not interactions:
        fail("$.interactions", "expected at least one recorded interaction")
    verifier = CassetteSanitizer(verify=True)
    for index, interaction in enumerate(interactions):
        field = f"$.interactions[{index}]"
        _require_keys(interaction, ("request", "response"), field, fail)
        _validate_request(interaction["request"], f"{field}.request", verifier, fail, api_key)
        _validate_response(interaction["response"], f"{field}.response", verifier, fail, api_key)
    return cassette


def load_cassette_metadata(path, identifier_kind):
    """Validate inputs before replay. The replay report checks expected outputs."""
    path = Path(path)
    fail = _failure_for(path)
    metadata = _parse_json(_read_text(path, fail), fail, "$")
    keys = {"expected", "input_id", "request_count"}
    if isinstance(metadata, dict) and "item_budget" in metadata:
        keys.add("item_budget")
    _require_keys(metadata, keys, "$", fail)
    try:
        CassetteSanitizer(verify=True).identifier(identifier_kind, metadata["input_id"])
    except SanitizationError:
        fail("$.input_id", "expected an approved synthetic identifier")
    for key in ("request_count", "item_budget"):
        if key in metadata and (type(metadata[key]) is not int or metadata[key] < 1):
            fail(f"$.{key}", "expected a positive integer")
    if type(metadata["expected"]) is not dict:
        fail("$.expected", "expected an object")
    return metadata

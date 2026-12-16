"""Allowlisted capture policy for the Regulations.gov v4 test scenarios."""

import json
import re
from collections import defaultdict
from datetime import date, datetime
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from faker import Faker
from vcr.request import Request

API = "https://api.regulations.gov/v4"
RESOURCES = {"dockets", "documents", "comments"}
RESOURCE_TYPES = RESOURCES | {"attachments"}
IDS = {
    "docketId": "dockets",
    "documentId": "documents",
    "commentOnDocumentId": "documents",
    "commentOn": "objects",
    "objectId": "objects",
    "originalDocumentId": "documents",
}
DATE_FIELDS = {
    "lastModifiedDate",
    "postedDate",
    "commentStartDate",
    "commentEndDate",
    "effectiveDate",
    "modifyDate",
    "authorDate",
    "implementationDate",
    "postmarkDate",
    "receiveDate",
}
BOOL_FIELDS = {
    "allowLateComments",
    "openForComment",
    "withinCommentPeriod",
    "withdrawn",
}
META_BOOLS = {"hasNextPage", "hasPreviousPage", "firstPage", "lastPage"}
META_INTS = {"totalElements", "totalPages", "pageNumber", "pageSize", "numberOfElements"}
CATEGORIES = {
    "docketType": {"Rulemaking", "Nonrulemaking", "Other"},
    "documentType": {
        "Rule",
        "Proposed Rule",
        "Notice",
        "Supporting & Related Material",
        "Public Submission",
        "Other",
    },
}
TEXT_FIELDS = {
    "title",
    "shortTitle",
    "dkAbstract",
    "docAbstract",
    "comment",
    "firstName",
    "lastName",
    "organization",
    "city",
    "stateProvinceRegion",
    "country",
    "zip",
    "email",
    "phone",
    "phoneNumber",
    "address",
    "streetAddress",
    "authors",
    "frDocNum",
    "subtype",
}
FORMATS = {
    "pdf",
    "doc",
    "docx",
    "txt",
    "xlsx",
    "xls",
    "html",
    "htm",
    "rtf",
    "jpg",
    "png",
    "csv",
    "zip",
}
NULLABLE_NUMBER_FIELDS = {"duplicateComments", "paperLength", "paperWidth", "pageCount"}
RATE_HEADERS = {"x-ratelimit-limit", "x-ratelimit-remaining", "retry-after"}


class SanitizationError(ValueError):
    """Failure with a safe description that excludes source values."""


class _FilteredRequest(Request):
    """Marker for VCR's repeated filtering during a lookup."""


def _require(condition, path):
    if not condition:
        raise SanitizationError(f"{path}: unsupported cassette data")


def _date(value, path):
    _require(isinstance(value, str), path)
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        parser = date.fromisoformat
    else:
        _require(
            re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}"
                r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?",
                value,
            ),
            path,
        )
        parser = datetime.fromisoformat
    try:
        parser(value.replace("Z", "+00:00"))
    except ValueError:
        raise SanitizationError(f"{path}: invalid date") from None
    return value


def _number(value, path):
    _require(type(value) is int and 0 <= value <= 999_999_999, path)
    return value


def _synthetic_text(field, ordinal):
    if field == "email":
        return f"fixture-{ordinal}@example.com"
    if field in {"phone", "phoneNumber"}:
        _require(1 <= ordinal <= 100, "attributes.phone")
        return f"202-555-{99 + ordinal:04d}"
    # Keep the synthetic vocabulary independent of Faker's locale data.
    fake = Faker("en_US")
    fake.seed_instance(ordinal)
    words = ("amber", "bridge", "cedar", "delta", "elm", "fountain", "glade", "harbor")
    sample = " ".join(fake.words(nb=3, ext_word_list=words))
    return f"Synthetic {ordinal}: {sample}"


class CassetteSanitizer:
    def __init__(self, *, verify=False):
        self.verify = verify
        self._ids = defaultdict(dict)
        self._texts = defaultdict(dict)

    def identifier(self, kind, value):
        _require(kind in RESOURCE_TYPES | {"objects", "files"}, "identifier")
        _require(isinstance(value, str) and bool(value), "identifier")
        if self.verify:
            _require(re.fullmatch(rf"fixture-{kind}-[1-9][0-9]{{0,3}}", value), "identifier")
            return value
        values = self._ids[kind]
        if value not in values:
            values[value] = f"fixture-{kind}-{len(values) + 1}"
        return values[value]

    def _text(self, field, value, path):
        if value is None:
            return None
        if isinstance(value, list):
            return [self._text(field, item, path) for item in value]
        _require(isinstance(value, str), path)
        if not value:
            return value
        if self.verify:
            if field == "email":
                pattern = r"fixture-([1-9][0-9]{0,3})@example\.com"
            elif field in {"phone", "phoneNumber"}:
                match = re.fullmatch(r"202-555-(01[0-9]{2})", value)
                _require(match, path)
                return value
            else:
                pattern = r"Synthetic ([1-9][0-9]{0,3}): [a-z ]{5,30}"
            match = re.fullmatch(pattern, value)
            _require(match and _synthetic_text(field, int(match[1])) == value, path)
            return value
        values = self._texts[field]
        if value not in values:
            values[value] = _synthetic_text(field, len(values) + 1)
        return values[value]

    def request(self, request):
        """Return a fresh request so VCR can forward the original live request."""
        if isinstance(request, _FilteredRequest):
            return request
        _require(request.method == "GET" and request.body is None, "request")
        parsed = urlsplit(request.uri)
        _require(
            parsed.scheme == "https"
            and parsed.netloc == "api.regulations.gov"
            and not parsed.fragment,
            "request.uri",
        )
        match = re.fullmatch(r"/v4/(dockets|documents|comments)(?:/([^/]+))?", parsed.path)
        _require(match, "request.uri")
        kind, identifier = match.groups()
        path = f"/v4/{kind}"
        if identifier:
            path += f"/{self.identifier(kind, unquote(identifier))}"
        query = []
        seen = set()
        id_filters = {
            "filter[docketId]": "dockets",
            "filter[commentOnId]": "objects",
            "filter[searchTerm]": "dockets",
        }
        for key, value in parse_qsl(parsed.query, keep_blank_values=True):
            if key.lower() in {"api_key", "apikey"}:
                continue
            _require(key not in seen, "request.query")
            seen.add(key)
            if key in id_filters:
                value = self.identifier(id_filters[key], value)
            elif key in {"page[number]", "page[size]"}:
                _require(re.fullmatch(r"[1-9][0-9]{0,3}", value), "request.query.page")
            elif key == "sort":
                _require(
                    value in {"lastModifiedDate,docketId", "lastModifiedDate,documentId"},
                    "request.query.sort",
                )
            elif key == "include":
                _require(value == "attachments", "request.query.include")
            elif key in {"filter[lastModifiedDate]", "filter[lastModifiedDate][ge]"}:
                value = _date(value, "request.query.date")
            else:
                raise SanitizationError("request.query: unsupported query parameter")
            query.append((key, value))
        uri = urlunsplit(("https", "api.regulations.gov", path, urlencode(sorted(query)), ""))
        return _FilteredRequest("GET", uri, None, {})

    def _file_formats(self, value):
        if value is None:
            return None
        _require(isinstance(value, list), "attributes.fileFormats")
        result = []
        for item in value:
            _require(isinstance(item, dict), "attributes.fileFormats[]")
            file = {}
            for key in ("format", "size", "fileUrl"):
                if key not in item:
                    continue
                val = item[key]
                if val is not None and key == "format":
                    _require(
                        isinstance(val, str) and val in FORMATS, "attributes.fileFormats[].format"
                    )
                elif val is not None and key == "size":
                    val = _number(val, "attributes.fileFormats[].size")
                elif val is not None and key == "fileUrl":
                    if self.verify:
                        _require(
                            isinstance(val, str)
                            and re.fullmatch(
                                r"https://example\.com/fixture-files-[1-9][0-9]{0,3}", val
                            ),
                            "attributes.fileFormats[].fileUrl",
                        )
                    else:
                        val = f"https://example.com/{self.identifier('files', val)}"
                file[key] = val
            result.append(file)
        return result

    def _attributes(self, value):
        _require(isinstance(value, dict), "data.attributes")
        result = {}
        for key, item in value.items():
            path = f"data.attributes.{key}"
            if key in IDS:
                clean = item if item in (None, "") else self.identifier(IDS[key], item)
            elif key in DATE_FIELDS:
                clean = item if item in (None, "") else _date(item, path)
            elif key in BOOL_FIELDS:
                _require(item is None or type(item) is bool, path)
                clean = item
            elif key in NULLABLE_NUMBER_FIELDS:
                if isinstance(item, str):
                    # The API represents some numeric export columns as strings.
                    _require(re.fullmatch(r"[0-9]{0,7}", item), path)
                    clean = item
                else:
                    clean = item if item is None else _number(item, path)
            elif key in TEXT_FIELDS or key == "agencyId":
                clean = self._text(key, item, path)
            elif key in CATEGORIES:
                clean = (
                    item
                    if isinstance(item, str) and item in CATEGORIES[key]
                    else self._text(key, item, path)
                )
            elif key == "fileFormats":
                clean = self._file_formats(item)
            else:
                continue
            result[key] = clean
        return result

    def _resource(self, value):
        _require(isinstance(value, dict), "data")
        kind = value.get("type")
        _require(isinstance(kind, str) and kind in RESOURCE_TYPES, "data.type")
        item = {
            "id": self.identifier(kind, value.get("id")),
            "type": kind,
            "attributes": self._attributes(value.get("attributes")),
        }
        # Attachment references are the only relationship emitted by these schemas.
        if "relationships" in value:
            relationships = value["relationships"]
            _require(isinstance(relationships, dict), "data.relationships")
            if "attachments" in relationships:
                attachment = relationships["attachments"]
                _require(isinstance(attachment, dict), "data.relationships.attachments")
                if "data" in attachment:
                    refs = attachment["data"]
                    _require(
                        refs is None or isinstance(refs, list),
                        "data.relationships.attachments.data",
                    )
                    if refs is not None:
                        clean_refs = []
                        for ref in refs:
                            _require(
                                isinstance(ref, dict) and ref.get("type") == "attachments",
                                "data.relationships.attachments.data[]",
                            )
                            clean_refs.append(
                                {
                                    "type": "attachments",
                                    "id": self.identifier("attachments", ref.get("id")),
                                }
                            )
                        refs = clean_refs
                    item["relationships"] = {"attachments": {"data": refs}}
        return item

    def _payload(self, payload):
        _require(isinstance(payload, dict) and "data" in payload, "response.body")
        data = payload["data"]
        clean = {
            "data": [self._resource(item) for item in data]
            if isinstance(data, list)
            else self._resource(data)
        }
        if "meta" in payload:
            meta = payload["meta"]
            _require(isinstance(meta, dict), "response.body.meta")
            clean["meta"] = {}
            for key, value in meta.items():
                if key in META_INTS:
                    clean["meta"][key] = _number(value, "response.body.meta")
                elif key in META_BOOLS:
                    _require(type(value) is bool, "response.body.meta")
                    clean["meta"][key] = value
        if "included" in payload:
            included = payload["included"]
            _require(included is None or isinstance(included, list), "response.body.included")
            clean["included"] = (
                None if included is None else [self._resource(item) for item in included]
            )
        return clean

    def response(self, response):
        """Allow only successful JSON API data and relevant response metadata."""
        status = response.get("status", {})
        code = status.get("code")
        _require(type(code) is int and code == 200, "response.status")
        headers = {}
        for key, values in response.get("headers", {}).items():
            key = key.lower()
            if key == "content-encoding":
                _require(values == ["identity"], "response.headers.content-encoding")
            elif key == "content-type":
                _require(
                    len(values) == 1
                    and values[0].split(";")[0].strip().lower()
                    in {"application/json", "application/vnd.api+json"},
                    "response.headers.content-type",
                )
                headers["content-type"] = ["application/json"]
            elif key in RATE_HEADERS:
                _require(
                    len(values) == 1 and re.fullmatch(r"[0-9]{1,7}", values[0]), "response.headers"
                )
                headers[key] = values
        _require("content-type" in headers, "response.headers.content-type")
        body = response.get("body", {}).get("string")
        _require(isinstance(body, (str, bytes)), "response.body")
        try:
            payload = json.loads(
                body, object_pairs_hook=_unique_object, parse_constant=_reject_constant
            )
        except (ValueError, RecursionError):
            raise SanitizationError("response.body: invalid JSON") from None
        return {
            "status": {"code": code, "message": "OK"},
            "headers": headers,
            "body": {
                "string": json.dumps(
                    self._payload(payload), ensure_ascii=True, separators=(",", ":")
                )
            },
        }


def _unique_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate JSON key")
    return value


def _reject_constant(_):
    raise ValueError("non-finite JSON number")


def replay_request(request):
    return CassetteSanitizer(verify=True).request(request)

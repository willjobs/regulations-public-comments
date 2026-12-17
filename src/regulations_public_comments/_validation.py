"""Validate the response fields used by bulk downloads."""

from typing import TypedDict, cast

from ._errors import InvalidResponseError
from ._models import Attachment, JSONValue, Resource


def _invalid_response(label: str, field: str) -> InvalidResponseError:
    return InvalidResponseError(f"Incomplete download: invalid API response for {label} ({field})")


def _resource(value: JSONValue, label: str) -> Resource:
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("id"), str)
        or not value["id"]
        or not isinstance(value.get("attributes"), dict)
    ):
        raise _invalid_response(label, "resource id or attributes")
    return cast(Resource, value)


def _total_elements(meta: JSONValue, label: str) -> int:
    total = meta.get("totalElements") if isinstance(meta, dict) else None
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        raise _invalid_response(label, "meta.totalElements")
    return total


def search_total(payload: JSONValue, label: str) -> int:
    return _total_elements(payload.get("meta") if isinstance(payload, dict) else None, label)


class SearchPage(TypedDict):
    data: list[Resource]
    total: int
    last_page: bool
    page_number: int


def search_page(payload: JSONValue, label: str, requested_page: int) -> SearchPage:
    if not isinstance(payload, dict):
        raise _invalid_response(label, "response object")
    meta = payload.get("meta")
    if not isinstance(meta, dict):
        raise _invalid_response(label, "meta")
    total = _total_elements(meta, label)
    rows = payload.get("data")
    last_page = meta.get("lastPage")
    page_number = meta.get("pageNumber", requested_page)
    if not isinstance(rows, list):
        raise _invalid_response(label, "data")
    if not isinstance(last_page, bool):
        raise _invalid_response(label, "meta.lastPage")
    if not isinstance(page_number, int) or isinstance(page_number, bool):
        raise _invalid_response(label, "meta.pageNumber")
    return {
        "data": [_resource(row, label) for row in rows],
        "total": total,
        "last_page": last_page,
        "page_number": page_number,
    }


def detail_resource(payload: JSONValue, label: str, expected_id: str) -> Resource:
    resource = _resource(payload.get("data") if isinstance(payload, dict) else None, label)
    if resource["id"] != expected_id:
        raise InvalidResponseError(
            f"Incomplete download: API returned ID {resource['id']} for {expected_id}"
        )
    return resource


def included_attachments(payload: JSONValue, label: str) -> list[Attachment] | None:
    items = payload.get("included") if isinstance(payload, dict) else None
    if items is None:
        return None
    if not isinstance(items, list):
        raise _invalid_response(label, "included")
    attachments = []
    for item in items:
        if not isinstance(item, dict):
            raise _invalid_response(label, "included resource")
        kind = item.get("type")
        if not isinstance(kind, str) or not kind:
            raise _invalid_response(label, "included resource type")
        if kind != "attachments":
            continue
        attributes = item.get("attributes", {})
        if not isinstance(attributes, dict):
            raise _invalid_response(label, "attachment attributes")
        formats = attributes.get("fileFormats")
        if formats is not None and (
            not isinstance(formats, list)
            or any(
                not isinstance(file, dict) or not isinstance(file.get("fileUrl"), (str, type(None)))
                for file in formats
            )
        ):
            raise _invalid_response(label, "attachment fileFormats")
        attachments.append(cast(Attachment, item))
    # An explicit empty collection is authoritative. A compound response
    # containing only unrelated resources says nothing about attachments.
    return None if items and not attachments else attachments

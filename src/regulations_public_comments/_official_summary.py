"""Read the published abstract for an official docket or source document."""

import re
from collections.abc import Callable
from html import unescape
from typing import TypedDict

import requests

from ._config import API_BASE
from ._errors import InvalidResponseError
from ._models import JSONValue
from ._validation import detail_resource

PUBLIC_ID = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)+")
MAX_SUMMARY_LENGTH = 2400


class OfficialSummary(TypedDict):
    text: str
    url: str


def _published_abstract(
    attributes: dict[str, JSONValue], field: str, kind: str, identifier: str
) -> OfficialSummary | None:
    value = attributes.get(field)
    if not isinstance(value, str) or not PUBLIC_ID.fullmatch(identifier):
        return None
    text = " ".join(unescape(value).split())
    if not text:
        return None
    if len(text) > MAX_SUMMARY_LENGTH:
        text = text[: MAX_SUMMARY_LENGTH - 1].rsplit(" ", 1)[0].rstrip() + "…"
    return {"text": text, "url": f"https://www.regulations.gov/{kind}/{identifier}"}


def official_summary(
    request: Callable[[str], JSONValue],
    docket: str,
    document: str | None = None,
    attributes: dict[str, JSONValue] | None = None,
) -> OfficialSummary | None:
    """Prefer the docket abstract, reusing details already loaded for the requested record."""

    def get_attributes(kind: str, identifier: str) -> dict[str, JSONValue]:
        if not PUBLIC_ID.fullmatch(identifier):
            return {}
        url = f"{API_BASE}/{kind}s/{identifier}"
        try:
            return detail_resource(request(url), url, identifier)["attributes"]
        except requests.HTTPError as error:
            if error.response is not None and error.response.status_code == 429:
                raise
            return {}
        except (InvalidResponseError, requests.RequestException):
            return {}

    try:
        docket_attributes = get_attributes("docket", docket) if document else attributes
        summary = _published_abstract(docket_attributes or {}, "dkAbstract", "docket", docket)
        if summary or not document:
            return summary
        document_attributes = (
            attributes if attributes is not None else get_attributes("document", document)
        )
        return _published_abstract(document_attributes, "docAbstract", "document", document)
    except requests.HTTPError:
        # A rate limit on the optional docket lookup must not hide already available context.
        return (
            _published_abstract(attributes or {}, "docAbstract", "document", document)
            if document
            else None
        )

"""Exercise official docket context without live API calls."""

import requests

from regulations_public_comments._official_summary import official_summary

DOCKET = "SYN-2025-0001"
DOCUMENT = f"{DOCKET}-0001"


def test_official_summary_prefers_parent_and_falls_back_to_document():
    calls = []
    docket_abstract = "  The agency proposes an update.\nComments are invited.  "

    def request(url):
        calls.append(url)
        return {
            "data": {"id": DOCKET, "type": "dockets", "attributes": {"dkAbstract": docket_abstract}}
        }

    attributes = {"docAbstract": "This notice explains the proposed update."}
    assert official_summary(request, DOCKET, DOCUMENT, attributes) == {
        "text": "The agency proposes an update. Comments are invited.",
        "url": f"https://www.regulations.gov/docket/{DOCKET}",
    }
    assert len(calls) == 1
    docket_abstract = None
    assert official_summary(request, DOCKET, DOCUMENT, attributes) == {
        "text": attributes["docAbstract"],
        "url": f"https://www.regulations.gov/document/{DOCUMENT}",
    }
    assert len(calls) == 2
    assert official_summary(request, DOCKET, attributes={"dkAbstract": ""}) is None
    assert len(calls) == 2


def test_official_summary_keeps_existing_context_after_a_rate_limit():
    response = requests.Response()
    response.status_code = 429

    def request(_url):
        response.raise_for_status()

    summary = official_summary(request, DOCKET, DOCUMENT, {"docAbstract": "Published notice."})
    assert summary is not None
    assert summary["text"] == "Published notice."


def test_official_summary_fetches_the_document_when_docket_details_are_unavailable():
    def request(url):
        if "/dockets/" in url:
            return {"data": None}
        return {
            "data": {
                "id": DOCUMENT,
                "type": "documents",
                "attributes": {"docAbstract": "Notice " * 500},
            }
        }

    summary = official_summary(request, DOCKET, DOCUMENT)
    assert summary is not None
    assert summary["url"] == f"https://www.regulations.gov/document/{DOCUMENT}"
    assert len(summary["text"]) <= 2400
    assert summary["text"].endswith("…")

"""The collection limits must stop requests before they reach the transport."""

from unittest.mock import patch

import pytest
import requests

from scripts.record_cassettes import RecordingAdapter, RecordingError

API = "https://api.regulations.gov/v4"


def prepared(url):
    return requests.Request("GET", url).prepare()


@pytest.mark.parametrize(
    ("paths", "message"),
    [
        (("/documents", "/comments", "/dockets"), "HTTP request budget"),
        (("/comments/first", "/comments/second"), "Comment detail budget"),
    ],
)
def test_recording_checks_budgets_before_sending(paths, message):
    adapter = RecordingAdapter(request_budget=2, item_budget=1)
    with patch.object(requests.adapters.HTTPAdapter, "send") as transport:
        for path in paths[:-1]:
            adapter.send(prepared(API + path))
        with pytest.raises(RecordingError, match=message):
            adapter.send(prepared(API + paths[-1]))
        assert transport.call_count == len(paths) - 1


def test_recording_rejects_outbound_requests_to_other_hosts():
    adapter = RecordingAdapter(request_budget=2, item_budget=1)
    with patch.object(requests.adapters.HTTPAdapter, "send") as transport:
        with pytest.raises(RecordingError, match="Unexpected outbound request"):
            adapter.send(prepared("https://example.com/v4/comments"))
        transport.assert_not_called()


def test_pytest_blocks_live_http_outside_a_cassette():
    with pytest.raises(AssertionError, match="Network access is disabled"):
        requests.get(f"{API}/comments", timeout=1)

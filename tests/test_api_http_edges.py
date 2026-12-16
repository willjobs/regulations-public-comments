"""Synthetic HTTP responses for failures unsuitable for live recordings."""

from contextlib import closing
from unittest.mock import patch

import pytest
import requests
import responses

from regulations_public_comments import CommentsDownloader

URL = "https://api.regulations.gov/v4/comments"


@responses.activate
def test_gateway_retry_then_bad_json():
    responses.get(URL, status=503, headers={"Retry-After": "0"})
    responses.get(URL, status=200, body="{", content_type="application/json")
    with (
        closing(CommentsDownloader("offline-test-key")) as client,
        patch("regulations_public_comments.downloader.time.sleep") as sleep,
    ):
        with pytest.raises(requests.exceptions.JSONDecodeError):
            client.get_request_json(URL)
    sleep.assert_called_once_with(0)
    assert len(responses.calls) == 2

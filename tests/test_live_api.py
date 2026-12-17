"""Opt-in smoke test for the live Regulations.gov service."""

import os

import pytest

from regulations_public_comments import CommentsDownloader


@pytest.mark.live
@pytest.mark.skipif(
    os.environ.get("REGULATIONS_RUN_LIVE_TESTS") != "1",
    reason="Live requests require explicit opt-in",
)
def test_live_document_count():
    api_key = os.environ.get("REGULATIONS_GOV_API_KEY")
    if not api_key:
        pytest.fail("Set REGULATIONS_GOV_API_KEY to run live API tests", pytrace=False)
    with CommentsDownloader(api_key, rate_limit_wait_seconds=0) as client:
        total = client.get_items_count("documents", {"filter[docketId]": "FDA-2021-N-0270"})
    assert total > 0

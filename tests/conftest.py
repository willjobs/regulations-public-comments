"""Keep ordinary pytest runs offline, including tests outside VCR."""

import os

import pytest

from tests.cassette_scenarios import offline


@pytest.fixture(autouse=True)
def no_network(request):
    if (
        request.node.get_closest_marker("live") is not None
        and os.environ.get("REGULATIONS_RUN_LIVE_TESTS") == "1"
    ):
        yield
    else:
        with offline():
            yield

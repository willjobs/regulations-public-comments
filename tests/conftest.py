"""Keep ordinary pytest runs offline, including tests outside VCR."""

import pytest

from tests.cassette_scenarios import offline


@pytest.fixture(autouse=True)
def no_network():
    with offline():
        yield

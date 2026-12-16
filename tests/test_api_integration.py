import os
from pathlib import Path

import pytest

from tests.cassette_scenarios import DEFAULT_ITEM_BUDGET, INPUT_KINDS, SCENARIOS, replay_scenario
from tests.cassette_validation import load_cassette_metadata

staging = os.environ.get("REGULATIONS_VCR_DIR")
CASSETTE_DIR = Path(staging) if staging else Path(__file__).with_name("cassettes")
SCENARIOS_TO_REPLAY = tuple(
    name for name in SCENARIOS if not staging or (CASSETTE_DIR / f"{name}.json").exists()
)
if not SCENARIOS_TO_REPLAY:
    raise ValueError("No scenario metadata in the cassette staging directory")


@pytest.mark.parametrize("name", SCENARIOS_TO_REPLAY)
def test_real_api_replay(name, tmp_path):
    spec = load_cassette_metadata(CASSETTE_DIR / f"{name}.json", INPUT_KINDS[name])
    result = replay_scenario(
        name,
        CASSETTE_DIR,
        spec["input_id"],
        tmp_path,
        item_budget=spec.get("item_budget", DEFAULT_ITEM_BUDGET),
    )
    if result != {"expected": spec["expected"], "request_count": spec["request_count"]}:
        pytest.fail("Replay report differs from approved metadata", pytrace=False)

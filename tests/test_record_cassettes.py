"""Test collection limits and staging behavior without live HTTP."""

import logging
import subprocess
import sys
from unittest.mock import patch

import pytest
import requests

from scripts import record_cassettes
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


def test_recorder_refuses_live_collection_in_ci(monkeypatch, capsys):
    monkeypatch.setenv("CI", "true")
    monkeypatch.setattr(
        sys, "argv", ["record_cassettes.py", "--scenario", "docket", "--input-id", "FDA-2020-N-1"]
    )
    with patch.object(record_cassettes, "record") as record, pytest.raises(SystemExit) as error:
        record_cassettes.main()
    assert error.value.code == 2
    assert "live collection is disabled in CI" in capsys.readouterr().err
    record.assert_not_called()


@pytest.mark.parametrize("verification_passes", [True, False])
def test_recorder_keeps_stage_only_after_offline_verification(
    verification_passes, monkeypatch, tmp_path, capsys
):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setenv("REGULATIONS_GOV_API_KEY", "test-key")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "record_cassettes.py",
            "--scenario",
            "docket",
            "--input-id",
            "FDA-2020-N-1",
            "--staging-parent",
            str(tmp_path),
        ],
    )

    def record(args, stage, key):
        assert key == "test-key"
        assert args.input_id == "FDA-2020-N-1"
        (stage / "docket.vcr.json").write_text("{}", encoding="utf8")
        return "SYNTHETIC-DOCKET"

    def verify(stage, args, synthetic_id):
        assert args.scenario == "docket"
        assert synthetic_id == "SYNTHETIC-DOCKET"
        assert (stage / "docket.vcr.json").is_file()
        if not verification_passes:
            raise subprocess.CalledProcessError(1, ["offline verification"])

    monkeypatch.setattr(record_cassettes, "record", record)
    monkeypatch.setattr(record_cassettes, "verify", verify)
    original_level = logging.root.manager.disable
    try:
        result = record_cassettes.main()
    finally:
        logging.disable(original_level)

    output = capsys.readouterr()
    if verification_passes:
        assert result == 0
        (stage,) = tmp_path.iterdir()
        assert str(stage) in output.out
        assert (stage / "docket.vcr.json").is_file()
    else:
        assert result == 1
        assert "Offline staging verification failed" in output.err
        assert not list(tmp_path.iterdir())

"""Collect one sanitized Regulations.gov cassette in a fresh staging directory."""

import argparse
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from urllib.parse import urlsplit

import requests
import vcr

# Make the test helpers available when invoked as python scripts/record_cassettes.py.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from regulations_public_comments import CommentsDownloader
from tests.cassette_sanitizer import CassetteSanitizer, SanitizationError
from tests.cassette_scenarios import (
    DEFAULT_ITEM_BUDGET,
    INPUT_KINDS,
    SCENARIOS,
    ItemBudgetExceeded,
    run_scenario,
)
from tests.cassette_validation import CassetteValidationError, validate_cassette

ROOT = Path(__file__).resolve().parents[1]


class RecordingError(Exception):
    """An error with a message safe to show during live collection."""


class RecordingAdapter(requests.adapters.HTTPAdapter):
    def __init__(self, request_budget, item_budget):
        super().__init__(max_retries=0)
        self.request_budget = request_budget
        self.item_budget = item_budget
        self.request_count = 0
        self.comment_details = 0

    def send(self, request, **kwargs):
        url = urlsplit(request.url)
        if (
            request.method != "GET"
            or url.scheme != "https"
            or url.netloc != "api.regulations.gov"
            or request.body is not None
            or not re.fullmatch(r"/v4/(?:dockets|documents|comments)(?:/[\w.-]+)?", url.path)
        ):
            raise RecordingError("Unexpected outbound request during collection.")
        if self.request_count >= self.request_budget:
            raise RecordingError("HTTP request budget reached.")
        if url.path.startswith("/v4/comments/"):
            if self.comment_details >= self.item_budget:
                raise RecordingError("Comment detail budget reached.")
            self.comment_details += 1
        self.request_count += 1
        return super().send(request, **kwargs)


def record(args, stage, key):
    sanitizer = CassetteSanitizer()
    adapter = RecordingAdapter(args.request_budget, args.item_budget)

    def filter_response(response):
        status = response["status"]["code"]
        if status == 429:
            raise RecordingError("Regulations.gov rate limit reached. Collection stopped.")
        if status != 200:
            raise RecordingError(f"Regulations.gov returned HTTP {status:d}. Collection stopped.")
        return sanitizer.response(response)

    path = stage / f"{args.scenario}.vcr.json"
    client = CommentsDownloader(key, rate_limit_wait_seconds=0)
    client._session.mount("https://", adapter)
    client._session.mount("http://", adapter)
    client._session.max_redirects = 0
    recorder = vcr.VCR(
        serializer="json",
        record_mode="once",
        record_on_exception=False,
        decode_compressed_response=True,
        match_on=("method", "uri"),
        before_record_request=sanitizer.request,
        before_record_response=filter_response,
    )
    with (
        closing(client),
        open(os.devnull, "w") as discard,
        redirect_stdout(discard),
        redirect_stderr(discard),
    ):
        with recorder.use_cassette(str(path)) as cassette:
            run_scenario(args.scenario, client, args.input_id, item_budget=args.item_budget)
            if len(cassette) != adapter.request_count or adapter.request_count == 0:
                raise RecordingError("The cassette does not account for every HTTP request.")
    validate_cassette(path, api_key=key)
    return sanitizer.identifier(INPUT_KINDS[args.scenario], args.input_id)


def verify(stage, args, synthetic_id):
    env = os.environ.copy()
    env.pop("REGULATIONS_GOV_API_KEY", None)
    env["REGULATIONS_VCR_DIR"] = str(stage)
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from tests.cassette_scenarios import replay_scenario

stage, name, input_id, item_budget = sys.argv[1:]
stage, item_budget = Path(stage), int(item_budget)
with TemporaryDirectory(dir=stage) as output:
    metadata = replay_scenario(name, stage, input_id, Path(output), item_budget=item_budget)
metadata.update(input_id=input_id, item_budget=item_budget)
(stage / f'{name}.json').write_text(json.dumps(metadata, indent=2, sort_keys=True) + '\\n')
""",
            str(stage),
            args.scenario,
            synthetic_id,
            str(args.item_budget),
        ],
        cwd=ROOT,
        env=env,
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/test_api_integration.py",
        ],
        cwd=ROOT,
        env=env,
        check=True,
    )


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list", action="store_true", help="list scenarios and exit")
    action.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--input-id", help="public source docket or document ID")
    parser.add_argument("--request-budget", type=positive_int, default=20)
    parser.add_argument("--item-budget", type=positive_int, default=DEFAULT_ITEM_BUDGET)
    parser.add_argument("--staging-parent", type=Path, default=ROOT.parent)
    args = parser.parse_args()
    if args.list:
        for name in SCENARIOS:
            print(f"{name} ({INPUT_KINDS[name][:-1]} ID)")
        return 0
    if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
        parser.error("live collection is disabled in CI")
    if not args.input_id or not re.fullmatch(r"[A-Z0-9]+(?:-[A-Z0-9]+){1,8}", args.input_id):
        parser.error("provide a public docket or document identifier via --input-id")
    key = os.environ.get("REGULATIONS_GOV_API_KEY")
    if not key:
        parser.error("set REGULATIONS_GOV_API_KEY in the environment")
    parent = args.staging_parent.resolve()
    if parent.is_relative_to(ROOT):
        parser.error("the staging parent must be outside the repository")

    # VCR's debug logs can include unfiltered request or response data.
    logging.disable(logging.CRITICAL)
    stage = None
    keep = False
    try:
        stage = Path(tempfile.mkdtemp(prefix="regulations-cassettes-", dir=parent))
        synthetic_id = record(args, stage, key)
        verify(stage, args, synthetic_id)
        keep = True
        print(f"Sanitized and replayed {args.scenario}. Review staging at {stage}")
        return 0
    except (
        RecordingError,
        ItemBudgetExceeded,
        SanitizationError,
        CassetteValidationError,
    ) as error:
        print(error, file=sys.stderr)
    except subprocess.CalledProcessError:
        print("Offline staging verification failed.", file=sys.stderr)
    except Exception:
        print(
            "Collection stopped because a request, response, or scenario violated the recording policy.",
            file=sys.stderr,
        )
    finally:
        if stage is not None and not keep:
            shutil.rmtree(stage)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

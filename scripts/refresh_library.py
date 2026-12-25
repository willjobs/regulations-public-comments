"""Refresh the library one docket at a time, saving after each.

Dockets that have waited longest go first. A run that reaches its time or request budget
leaves the other entries as they were, and they go first next time. API requests are spread
out to stay within an hourly limit.
"""

import argparse
import json
import math
import os
import sys
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from automatic_featured import load_package
from build_library import (
    DOCKETS,
    LIBRARY_LIMITS,
    Mirror,
    build_library,
    load_dockets,
)
from prepare_explorer_snapshot import ROOT
from refresh_discovery import BudgetExceeded, DiscoveryClient

from regulations_public_comments.analytics import MiniLMProvider

# Requests for the document, its context and a partly filled last page of headers.
REQUEST_OVERHEAD = 10
COMMENTS_PER_REQUEST = 250


class Pace:
    """Delay API requests so that no hour holds more than the limit."""

    def __init__(self, hourly, clock=time.monotonic, sleep=time.sleep):
        self.hourly, self.clock, self.sleep = hourly, clock, sleep
        self.sent = deque()

    def wrap(self, session):
        send = session.get

        def get(url, **kwargs):
            now = self.clock()
            while self.sent and self.sent[0] <= now - 3600:
                self.sent.popleft()
            if len(self.sent) >= self.hourly:
                wait = self.sent[0] + 3600 - now
                if now + wait >= session.collection_deadline - 2:
                    raise BudgetExceeded
                self.sleep(wait)
                self.sent.popleft()
            self.sent.append(self.clock())
            return send(url, **kwargs)

        session.get = get


def published(package):
    return {
        entry["document"]: (entry, raw) for entry, raw in load_package(package, **LIBRARY_LIMITS)
    }


def waiting_order(dockets, assets):
    """New dockets first, then those confirmed longest ago."""
    return sorted(
        dockets,
        key=lambda docket: (
            assets[docket["document"]][0]["verifiedAt"] if docket["document"] in assets else ""
        ),
    )


def refresh(
    package,
    dockets,
    *,
    key=None,
    requests=3500,
    hourly=800,
    seconds=16200,
    clock=time.monotonic,
    pace=None,
    **options,
):
    """Return the documents that were refreshed, failed and deferred."""
    deadline = clock() + seconds
    pace = pace or Pace(hourly)
    used = 0
    done, failed, deferred = [], [], []
    for docket in waiting_order(dockets, published(package)):
        document = docket["document"]
        previous = published(package).get(document)
        verified = previous and "verified" in json.loads(previous[1])["dataset"]["fullAnalysis"]
        # Without a key, a verified analysis is never replaced with an unverified one.
        if clock() >= deadline or (verified and not key):
            deferred.append(document)
            continue
        api = None
        if key:
            total = previous[0].get("sourceTotal", 0) if previous else 0
            if requests - used < math.ceil(total / COMMENTS_PER_REQUEST) + REQUEST_OVERHEAD:
                deferred.append(document)
                continue
            api = DiscoveryClient(key, requests - used, deadline - clock())
            pace.wrap(api.budget)
        started = datetime.now(UTC).isoformat()
        temporary = package.with_name(f"next-{package.name}")
        try:
            _, failures = build_library(
                dockets,
                package,
                temporary,
                only=[document],
                **({"api": api} if api else {}),
                **options,
            )
            if temporary.is_file():
                temporary.replace(package)
        except (OSError, ValueError) as error:
            print(f"Failed {document}: {type(error).__name__}: {error}")
            failures = [document]
        finally:
            temporary.unlink(missing_ok=True)
            if api:
                used += api.budget.used
                api.close()
        current = published(package).get(document)
        if failures or not current or current[0]["verifiedAt"] < started:
            failed.append(document)
        else:
            done.append(document)
    print(f"Used {used} API requests.")
    return done, failed, deferred


def report(done, failed, deferred):
    lines = [f"Refreshed {len(done)} dockets, {len(failed)} failed, {len(deferred)} deferred."]
    if failed:
        lines.append("Failed, keeping any earlier analysis: " + ", ".join(failed))
    if deferred:
        lines.append("Deferred to the next run: " + ", ".join(deferred))
    print("\n".join(lines))
    if failed or deferred:
        print(f"::warning::{' '.join(lines)}")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as output:
            output.write("\n\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Package to update in place")
    parser.add_argument("--dockets", type=Path, default=DOCKETS)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--requests", type=int, default=3500, help="API requests in this run")
    parser.add_argument("--hourly", type=int, default=800, help="API requests in any hour")
    parser.add_argument("--seconds", type=int, default=16200, help="Start no docket after this")
    args = parser.parse_args()
    package = args.package.resolve()
    if package.is_relative_to(ROOT) and not package.is_relative_to(ROOT / "build"):
        parser.error("Write outside the checkout or under its ignored build directory")
    if min(args.requests, args.hourly, args.seconds) < 1:
        parser.error("Budgets must be positive")
    key = os.environ.get("REGULATIONS_GOV_API_KEY")
    if not key:
        print("::warning::No API key. Verified analyses are kept and new ones are unverified.")
    providers = []

    def provider():
        if not providers:
            providers.append(MiniLMProvider(args.model_dir, threads=os.cpu_count() or 1))
        return providers[0]

    package.parent.mkdir(parents=True, exist_ok=True)
    try:
        done, failed, deferred = refresh(
            package,
            load_dockets(args.dockets),
            key=key,
            requests=args.requests,
            hourly=args.hourly,
            seconds=args.seconds,
            mirror=Mirror(),
            provider=provider,
        )
    except (OSError, ValueError, KeyError) as error:
        # An unreadable package is left alone rather than rebuilt over.
        parser.error(f"{type(error).__name__}: {error}")
    report(done, failed, deferred)
    if failed and not done:
        sys.exit(1)


if __name__ == "__main__":
    main()

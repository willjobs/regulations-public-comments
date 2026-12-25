"""Refresh the library one docket at a time, saving after each.

An unchanged docket is reused and a new or changed one is built from the Mirrulations archive.
New dockets go first, then those confirmed longest ago, so a run that is cut short resumes
where it matters. With an API key, a few requests add the official summary and comment status
to each docket. A failed lookup never fails a docket.
"""

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from automatic_featured import (
    encode,
    load_package,
    valid_official_status,
    write_package,
)
from build_library import (
    DOCKETS,
    LIBRARY_LIMITS,
    Mirror,
    build_library,
    load_dockets,
)
from discovery_assets import MAX_SNAPSHOT
from prepare_explorer_snapshot import ROOT
from refresh_discovery import DiscoveryClient, official_status

from regulations_public_comments._official_summary import official_summary
from regulations_public_comments.analytics import MiniLMProvider

CONTEXT = ("officialSummary", "officialStatus")
# The docket, the document, its status and any later rule, with room for one retry.
CONTEXT_REQUESTS = 6
CONTEXT_SECONDS = 60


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


def official_context(key, document):
    """Look up what can be read about a document, and whether the API is rate limiting."""
    docket = document.rsplit("-", 1)[0]
    found = {}
    with DiscoveryClient(key, CONTEXT_REQUESTS, CONTEXT_SECONDS) as api:
        try:
            if summary := official_summary(api.get_request_json, docket, document):
                found["officialSummary"] = summary
            status = official_status(api.get_request_json, docket, document)
            if status and valid_official_status(status, document):
                found["officialStatus"] = status
        except Exception as error:  # Optional context never fails a docket.
            print(f"Official context unavailable for {document} ({type(error).__name__}).")
        return found, api.budget.rate_limited


def add_context(package, document, previous, found):
    """Put the official context on a saved entry, keeping earlier values that were not found."""
    assets = load_package(package, **LIBRARY_LIMITS)
    earlier = json.loads(previous[1])["dataset"] if previous else {}
    context = {name: earlier[name] for name in CONTEXT if name in earlier} | found
    for index, (entry, raw) in enumerate(assets):
        if entry["document"] != document:
            continue
        snapshot = json.loads(raw)
        if all(snapshot["dataset"].get(name) == value for name, value in context.items()):
            return
        snapshot["dataset"].update(context)
        updated = encode(snapshot)
        if len(updated) > MAX_SNAPSHOT:
            return
        assets[index] = {**entry, "sha256": hashlib.sha256(updated).hexdigest()}, updated
        temporary = package.with_name(f"next-{package.name}")
        write_package(temporary, assets)
        temporary.replace(package)


def refresh(package, dockets, *, key=None, **options):
    """Return the documents that were refreshed and those that failed."""
    done, failed = [], []
    for docket in waiting_order(dockets, published(package)):
        document = docket["document"]
        previous = published(package).get(document)
        started = datetime.now(UTC).isoformat()
        temporary = package.with_name(f"next-{package.name}")
        try:
            _, failures = build_library(dockets, package, temporary, only=[document], **options)
            if temporary.is_file():
                temporary.replace(package)
        except (OSError, ValueError) as error:
            print(f"Failed {document}: {type(error).__name__}: {error}")
            failures = [document]
        finally:
            temporary.unlink(missing_ok=True)
        current = published(package).get(document)
        if failures or not current or current[0]["verifiedAt"] < started:
            failed.append(document)
            continue
        done.append(document)
        found = {}
        if key:
            found, limited = official_context(key, document)
            if limited:
                print("::warning::The API is rate limiting, so later lookups are skipped.")
                key = None
        add_context(package, document, previous, found)
    return done, failed


def report(done, failed):
    lines = [f"Refreshed {len(done)} dockets, {len(failed)} failed."]
    if failed:
        lines.append("Failed, keeping any earlier analysis: " + ", ".join(failed))
        print(f"::warning::{' '.join(lines)}")
    print("\n".join(lines))
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as output:
            output.write("\n\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Package to update in place")
    parser.add_argument("--dockets", type=Path, default=DOCKETS)
    parser.add_argument("--model-dir", required=True, type=Path)
    args = parser.parse_args()
    package = args.package.resolve()
    if package.is_relative_to(ROOT) and not package.is_relative_to(ROOT / "build"):
        parser.error("Write outside the checkout or under its ignored build directory")
    providers = []

    def provider():
        if not providers:
            providers.append(MiniLMProvider(args.model_dir, threads=os.cpu_count() or 1))
        return providers[0]

    package.parent.mkdir(parents=True, exist_ok=True)
    try:
        done, failed = refresh(
            package,
            load_dockets(args.dockets),
            key=os.environ.get("REGULATIONS_GOV_API_KEY"),
            mirror=Mirror(),
            provider=provider,
        )
    except (OSError, ValueError, KeyError) as error:
        # An unreadable package is left alone rather than rebuilt over.
        parser.error(f"{type(error).__name__}: {error}")
    report(done, failed)
    if failed and not done:
        sys.exit(1)


if __name__ == "__main__":
    main()

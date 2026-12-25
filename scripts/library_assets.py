"""Carry the library package between workflow runs and stage it for Pages.

The library workflow stores each package as an artifact, and every deployment also publishes
it at `library/featured.zip`. The artifact gives earlier copies to fall back to, and the
published copy lasts after the artifacts expire. Before either exists, a package attached to a
GitHub release provides the first library.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

from automatic_featured import (
    SITE_URL,
    load_package,
    stage_assets,
    valid_optional_fields,
)
from build_library import (
    DOCKETS,
    LIBRARY_LIMITS,
    LIBRARY_MAX_AGE,
    MAX_LIBRARY_MANIFEST,
    MAX_LIBRARY_PACKAGE,
    load_dockets,
)
from discovery_assets import (
    MAX_SNAPSHOT,
    artifact_archive,
    download,
    featured,
    read_member,
    trusted_artifacts,
)
from prepare_explorer_snapshot import DOCUMENT_ID

ARTIFACT = "explorer-library-v1"
WORKFLOW = "library.yml"
EVENTS = {"schedule", "workflow_dispatch", "push"}
PACKAGE = "featured.zip"
PUBLISHED = "library/featured.zip"
# The first library, built and reviewed before the workflow existed. The digest means a replaced
# file is ignored.
SEED_URL = (
    "https://github.com/willjobs/regulations-public-comments/releases/download/"
    "library-seed/featured.zip"
)
SEED_SHA256 = "82a852533571a096b7722cbf8992a23508079c69ec00c00c5fdae29dae2331d9"
UNUSABLE = (
    OSError,
    KeyError,
    TypeError,
    ValueError,
    zipfile.BadZipFile,
    subprocess.SubprocessError,
)


def usable(path):
    """Whether a package passes validation and still holds an unexpired analysis."""
    return bool(load_package(path, **LIBRARY_LIMITS))


def restore_seed(candidate):
    """Fetch the first library. Without it the site builds normally and the library from nothing."""
    try:
        if not download(SEED_URL, candidate, MAX_LIBRARY_PACKAGE, redirects=True):
            print("There is no first library to start from.")
            return False
        if hashlib.sha256(candidate.read_bytes()).hexdigest() != SEED_SHA256:
            raise ValueError("Unexpected digest")
        if not usable(candidate):
            print("The first library has expired.")
            return False
    except UNUSABLE as error:
        print(f"::warning::Skipping the first library ({type(error).__name__}).")
        return False
    return True


def restore(destination, url):
    """Write the newest usable library package, or nothing when there is none."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
        candidate = Path(temporary) / PACKAGE
        try:
            # The artifact is a zip around the package, so allow for that overhead.
            for artifact_id, run_id in trusted_artifacts(
                ARTIFACT, WORKFLOW, EVENTS, MAX_LIBRARY_PACKAGE + 100_000
            ):
                try:
                    with artifact_archive(artifact_id) as archive:
                        candidate.write_bytes(read_member(archive, PACKAGE, MAX_LIBRARY_PACKAGE))
                    if not usable(candidate):
                        print(f"Library artifact {artifact_id} has expired.")
                        continue
                except UNUSABLE as error:
                    print(f"Skipping library artifact {artifact_id} ({type(error).__name__}).")
                    continue
                candidate.replace(destination)
                print(f"Restored the library from run {run_id}.")
                return
        except UNUSABLE as error:
            print(f"::warning::Library artifacts are unavailable ({type(error).__name__}).")
        # An error here stops the deployment, so the published site stays as it is.
        if not download(url, candidate, MAX_LIBRARY_PACKAGE):
            print("No library has been published yet.")
            if restore_seed(candidate):
                candidate.replace(destination)
                print("Restored the first library from its release.")
            return
        if not usable(candidate):
            print("::warning::The published library has expired.")
            return
        candidate.replace(destination)
        print("Restored the library from the published site.")


def published_analyses(base, wanted, taken):
    """Read the analyses that the live site shows for documents the library does not cover.

    This keeps shared links working until the library has its own analysis. `wanted` is None
    when there is no library yet, which keeps every published analysis.
    """
    assets = []
    with tempfile.TemporaryDirectory() as directory:
        manifest = Path(directory) / "featured.json"
        if not download(f"{base}featured.json", manifest, MAX_LIBRARY_MANIFEST):
            return assets
        try:
            rows = json.loads(manifest.read_bytes())["datasets"]
            rows = [row for row in rows if isinstance(row, dict)][: LIBRARY_LIMITS["max_entries"]]
        except (KeyError, TypeError, ValueError):
            print("::warning::The published feed of analyses is invalid and was not carried.")
            return assets
        today = datetime.now(UTC).date()
        for row in rows:
            document = row.get("document")
            try:
                key, digest = row["id"], row["sha256"]
                if (
                    not DOCUMENT_ID.fullmatch(document)
                    or key != document.lower()
                    or len(key) > 64
                    or len(digest) != 64
                    or not set(digest) <= set("0123456789abcdef")
                    or document in taken
                    or (wanted is not None and document not in wanted)
                    or today - date.fromisoformat(row["date"]) > LIBRARY_MAX_AGE
                ):
                    continue
                target = Path(directory) / "snapshot.json"
                if not download(f"{base}featured/{key}-{digest}.json", target, MAX_SNAPSHOT):
                    continue
                raw = target.read_bytes()
                dataset = json.loads(raw)["dataset"]
                if (
                    hashlib.sha256(raw).hexdigest() != digest
                    or dataset["source"] != f"https://www.regulations.gov/document/{document}"
                    or dataset["title"] != row["title"]
                    or len(dataset["records"]) != row["records"]
                    or not valid_optional_fields(dataset, document)
                    or not all(isinstance(row[name], str) for name in ("agency", "insight"))
                ):
                    raise ValueError("Published analysis does not match its feed entry")
            except (KeyError, TypeError, ValueError) as error:
                print(f"::warning::Not carrying {document!r} ({type(error).__name__}).")
                continue
            taken.add(document)
            assets.append(({name: value for name, value in row.items() if name != "page"}, raw))
    return assets


def stage(package, public, *, base=SITE_URL, dockets=DOCKETS):
    listed = {entry["document"] for entry in load_dockets(dockets)}
    assets = []
    if package.is_file():
        # A document removed from the list leaves the site with this deployment.
        assets = [
            asset
            for asset in load_package(package, **LIBRARY_LIMITS)
            if asset[0]["document"] in listed
        ]
        target = public / PUBLISHED
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(package, target)
    taken = {entry["document"] for entry, _ in assets}
    wanted = listed if package.is_file() else None
    carried = []
    if wanted is None or wanted - taken:
        carried = published_analyses(base, wanted, taken)
    print(f"Staging {len(assets)} library analyses and {len(carried)} already published.")
    if assets or carried:
        stage_assets(assets + carried, public)
    else:
        featured(public)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    restoring = subcommands.add_parser("restore")
    restoring.add_argument("package", type=Path)
    restoring.add_argument("--url", default=SITE_URL + PUBLISHED)
    staging = subcommands.add_parser("stage")
    staging.add_argument("package", type=Path)
    staging.add_argument("public", type=Path)
    staging.add_argument("--base", default=SITE_URL, help="Published site to carry entries from")
    args = parser.parse_args()
    if args.command == "restore":
        restore(args.package.resolve(), args.url)
    else:
        stage(args.package, args.public, base=args.base)


if __name__ == "__main__":
    main()

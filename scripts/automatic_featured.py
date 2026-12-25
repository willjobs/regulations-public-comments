"""Prepare and stage featured snapshots from a reconciled discovery checkpoint."""

import argparse
import hashlib
import json
import re
import sqlite3
import time
import zipfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from discovery_assets import MAX_FEATURED_PACKAGE, MAX_SNAPSHOT, read_member
from explorer_attachments import rows_with_attachment_text
from prepare_explorer_snapshot import ROOT, prepare_rows
from refresh_discovery import DOCUMENT_ID, file_digest

from regulations_public_comments.analytics import AnalysisCancelled, MiniLMProvider

MAX_FEATURED = 5
MAX_AGE = timedelta(days=14)


def load_package(path):
    if not path.is_file():
        return []
    if path.stat().st_size > MAX_FEATURED_PACKAGE:
        raise ValueError("Oversized featured package")
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(read_member(archive, "featured.json", 32_000))
        datasets = manifest["datasets"]
        verified = datetime.fromisoformat(manifest["verifiedAt"])
        now = datetime.now(UTC)
        if manifest["schemaVersion"] != 1 or len(datasets) > MAX_FEATURED:
            raise ValueError("Invalid featured package manifest")
        if not now - MAX_AGE <= verified <= now:
            return []
        assets = []
        ids = set()
        for entry in datasets:
            document, key, digest = entry["document"], entry["id"], entry["sha256"]
            if (
                not DOCUMENT_ID.fullmatch(document)
                or key != document.lower()
                or len(key) > 64
                or key in ids
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
            ):
                raise ValueError("Invalid featured package entry")
            ids.add(key)
            raw = read_member(archive, f"featured/{key}-{digest}.json", MAX_SNAPSHOT)
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("Featured snapshot checksum mismatch")
            snapshot = json.loads(raw)
            dataset = snapshot["dataset"]
            if (
                snapshot["schemaVersion"] != 1
                or dataset["origin"] != "snapshot"
                or dataset["source"] != f"https://www.regulations.gov/document/{document}"
                or dataset["title"] != entry["title"]
                or dataset["snapshot"] != entry["date"]
                or not 1 <= len(dataset["records"]) == entry["records"] <= 500
                or entry.get("sourceTotal") != dataset["provenance"].get("sourceTotal")
            ):
                raise ValueError("Featured snapshot metadata mismatch")
            assets.append((entry, raw))
        return assets


def encode(snapshot):
    return json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def prepare_package(database, scopes, model_dir, prior, destination, *, seconds=260):
    deadline = time.monotonic() + seconds
    try:
        cached = {entry["id"]: (entry, raw) for entry, raw in load_package(prior)}
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        cached = {}
    candidates = json.loads(scopes.read_bytes())
    # Prefer a larger published corpus and spread coverage across agencies.
    candidates.sort(key=lambda entry: (-entry["total"], entry["id"]))
    remaining = candidates.copy()
    agencies = set()
    ordered = []
    for entry in candidates:
        if entry["agency"] not in agencies:
            agencies.add(entry["agency"])
            ordered.append(entry)
            remaining.remove(entry)
    ordered.extend(remaining)

    provider = None
    assets = []
    inputs_version = (
        file_digest(Path(__file__))
        + file_digest(ROOT / "scripts/prepare_explorer_snapshot.py")
        + file_digest(ROOT / "scripts/explorer_attachments.py")
        + file_digest(ROOT / "uv.lock")
    )
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as db:
        for candidate in ordered:
            document = candidate["id"]
            key = document.lower()
            if len(assets) == MAX_FEATURED:
                break
            if len(key) > 64 or not DOCUMENT_ID.fullmatch(document):
                continue
            stored = list(rows_with_attachment_text(db, document))
            if len(stored) != candidate.get("sampleLimit", candidate["total"]) or not all(
                revision and re.fullmatch(r"[A-Z0-9-]+", identifier)
                for identifier, revision, _ in stored
            ):
                continue
            fingerprint = hashlib.sha256(encode([inputs_version, candidate, stored])).hexdigest()
            previous = cached.get(key)
            if previous and previous[0]["inputFingerprint"] == fingerprint:
                assets.append(previous)
                continue
            if model_dir is None or time.monotonic() >= deadline:
                continue
            try:
                if provider is None:
                    provider = MiniLMProvider(model_dir)
                import numpy as np

                vectors = {
                    key: np.frombuffer(vector, dtype="<f4")
                    for key, vector in db.execute(
                        "SELECT key, vector FROM embeddings WHERE scope = ?", (document,)
                    )
                }
                snapshot = prepare_rows(
                    document,
                    candidate["title"],
                    len(stored),
                    [row for _, _, row in stored],
                    provider,
                    reconciled=True,
                    source_total=candidate["total"] if "sampleLimit" in candidate else None,
                    cache=vectors,
                    cancelled=lambda: time.monotonic() >= deadline,
                )
                if summary := candidate.get("officialSummary"):
                    snapshot["dataset"]["officialSummary"] = summary
                raw = encode(snapshot)
            except AnalysisCancelled:
                continue
            except (ValueError, RuntimeError, OSError, ImportError) as error:
                print(f"Skipped featured scope {document} ({type(error).__name__}).")
                continue
            if len(raw) > MAX_SNAPSHOT:
                continue
            dataset = snapshot["dataset"]
            groups = [message for message in dataset["messages"] if "groupId" in message]
            if groups:
                repeated = sum(len(message["members"]) for message in groups)
                insight = (
                    f"{repeated:,} comments share repeated wording across {len(groups):,} groups."
                )
            elif dataset["topics"]:
                insight = f"{len(dataset['topics']):,} topics identified in the published comments."
            else:
                insight = "Browse the published comments and their posting history."
            assets.append(
                (
                    {
                        "id": key,
                        "document": document,
                        "title": dataset["title"],
                        "agency": candidate["agency"],
                        "date": dataset["snapshot"],
                        "records": len(dataset["records"]),
                        **(
                            {"sourceTotal": dataset["provenance"]["sourceTotal"]}
                            if "sourceTotal" in dataset["provenance"]
                            else {}
                        ),
                        "insight": insight,
                        "sha256": hashlib.sha256(raw).hexdigest(),
                        "inputFingerprint": fingerprint,
                    },
                    raw,
                )
            )
    temporary = destination.with_suffix(".tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "featured.json",
            encode(
                {
                    "schemaVersion": 1,
                    "verifiedAt": datetime.now(UTC).isoformat(),
                    "datasets": [entry for entry, _ in assets],
                }
            ),
        )
        for entry, raw in assets:
            archive.writestr(f"featured/{entry['id']}-{entry['sha256']}.json", raw)
    temporary.replace(destination)
    print(f"Prepared {len(assets)} automatic featured snapshots.")


def stage(package, public):
    assets = load_package(package)
    if not assets:
        return
    directory = public / "featured"
    directory.mkdir(parents=True, exist_ok=True)
    for entry, raw in assets:
        (directory / f"{entry['id']}-{entry['sha256']}.json").write_bytes(raw)
    (public / "featured.json").write_bytes(
        encode(
            {
                "schemaVersion": 1,
                "datasets": [
                    {key: value for key, value in entry.items() if key != "inputFingerprint"}
                    for entry, _ in assets
                ],
            }
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    prepare = subcommands.add_parser("prepare")
    prepare.add_argument("database", type=Path)
    prepare.add_argument("scopes", type=Path)
    prepare.add_argument("prior", type=Path)
    prepare.add_argument("destination", type=Path)
    prepare.add_argument("--model-dir", type=Path)
    publish = subcommands.add_parser("stage")
    publish.add_argument("package", type=Path)
    publish.add_argument("public", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare_package(args.database, args.scopes, args.model_dir, args.prior, args.destination)
    else:
        stage(args.package, args.public)


if __name__ == "__main__":
    main()

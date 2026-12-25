"""Prepare and stage featured snapshots from a reconciled discovery checkpoint."""

import argparse
import hashlib
import html
import json
import re
import sqlite3
import time
import zipfile
import zlib
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from discovery_assets import MAX_FEATURED_PACKAGE, MAX_SNAPSHOT, read_member
from explorer_attachments import rows_with_attachment_text
from prepare_explorer_snapshot import ROOT, prepare_rows
from refresh_discovery import DOCUMENT_ID, file_digest

from regulations_public_comments.analytics import AnalysisCancelled, MiniLMProvider

MAX_FEATURED = 12
SITE_URL = "https://willjobs.com/regulations-public-comments/"
MAX_AGE = timedelta(days=14)


def iso_date(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def valid_posted_counts(value, total):
    if not isinstance(value, list) or not all(
        isinstance(pair, list)
        and len(pair) == 2
        and iso_date(pair[0])
        and type(pair[1]) is int
        and pair[1] > 0
        for pair in value
    ):
        return False
    days = [day for day, _ in value]
    return days == sorted(set(days)) and sum(count for _, count in value) == total


def valid_official_status(value, document):
    if (
        not isinstance(value, dict)
        or not value.keys() <= {"documentType", "commentEnd", "laterRule"}
        or not isinstance(value.get("documentType"), str)
        or not value["documentType"].strip()
        or len(value["documentType"]) > 100
        or ("commentEnd" in value and not iso_date(value["commentEnd"]))
    ):
        return False
    if "laterRule" not in value:
        return True
    rule = value["laterRule"]
    return (
        isinstance(rule, dict)
        and rule.keys() == {"id", "title", "posted"}
        and isinstance(rule["id"], str)
        and bool(DOCUMENT_ID.fullmatch(rule["id"]))
        and rule["id"].startswith(document.rsplit("-", 1)[0] + "-")
        and isinstance(rule["title"], str)
        and 0 < len(rule["title"].strip())
        and len(rule["title"]) <= 500
        and iso_date(rule["posted"])
    )


def valid_optional_fields(dataset, document):
    """Check the optional sampling and docket fields that newer snapshots carry."""
    total = dataset["provenance"].get("sourceTotal")
    return (
        dataset["provenance"].get("sampling", "random") == "random"
        and ("sampling" not in dataset["provenance"] or type(total) is int)
        and (
            "postedCounts" not in dataset
            or type(total) is int
            and valid_posted_counts(dataset["postedCounts"], total)
        )
        and (
            "officialStatus" not in dataset
            or valid_official_status(dataset["officialStatus"], document)
        )
    )


def with_status(asset, status):
    """Update the docket status of a prepared snapshot without repeating its analysis."""
    entry, raw = asset
    if not status:
        return asset
    snapshot = json.loads(raw)
    if snapshot["dataset"].get("officialStatus") == status:
        return asset
    snapshot["dataset"]["officialStatus"] = status
    updated = encode(snapshot)
    if len(updated) > MAX_SNAPSHOT:
        return asset
    return {**entry, "sha256": hashlib.sha256(updated).hexdigest()}, updated


def insight_for(dataset):
    """Describe what the analysis found, naming the sample when the records are one."""
    records = len(dataset["records"])
    sampled = dataset["provenance"].get("sampling") == "random"
    groups = [message for message in dataset["messages"] if "groupId" in message]
    if groups:
        repeated = sum(len(message["members"]) for message in groups)
        if sampled:
            return f"{repeated:,} of {records:,} sampled comments share repeated wording."
        return f"{repeated:,} comments share repeated wording across {len(groups):,} groups."
    if dataset["topics"]:
        topics = f"{len(dataset['topics']):,} topics identified in"
        return (
            f"{topics} a sample of {records:,} comments."
            if sampled
            else f"{topics} the published comments."
        )
    if sampled:
        return f"Browse a random sample of {records:,} comments."
    return "Browse the published comments and their posting history."


def recently(value, now):
    try:
        return now - MAX_AGE <= datetime.fromisoformat(value) <= now
    except (TypeError, ValueError):
        return False


def agency_first(items, total, name, agency):
    """Prefer a larger published corpus and spread coverage across agencies."""
    remaining = sorted(items, key=lambda item: (-total(item), name(item)))
    agencies = set()
    ordered = []
    for item in list(remaining):
        if agency(item) not in agencies:
            agencies.add(agency(item))
            ordered.append(item)
            remaining.remove(item)
    return ordered + remaining


def published_total(asset):
    return asset[0].get("sourceTotal", asset[0]["records"])


def carried_assets(cached, built, listed, db):
    """Choose earlier snapshots that still stand in for documents without a new one.

    A listed document must still list every comment in its snapshot, so a withdrawn or
    removed comment retires it. The age limit is applied when the package is loaded.
    """
    carried = []
    for entry, raw in cached:
        document = entry["document"]
        if document in built:
            continue
        records = {record["id"] for record in json.loads(raw)["dataset"]["records"]}
        if document in listed and not records <= listed[document]:
            continue
        if any(
            key in records and row.get("withdrawn") not in (None, False, 0, "false", "0")
            for key, _, row in rows_with_attachment_text(db, document)
        ):
            continue
        carried.append((entry, raw))
    return carried


def load_package(path):
    """Read the verified assets of a package, leaving out any not verified recently."""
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
                or not valid_optional_fields(dataset, document)
            ):
                raise ValueError("Featured snapshot metadata mismatch")
            # Older packages record only when the whole package was verified.
            entry.setdefault("verifiedAt", manifest["verifiedAt"])
            if recently(entry["verifiedAt"], now):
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
    scope_entries = json.loads(scopes.read_bytes())
    # The comment IDs each document listed this run, where it could be listed.
    listed = {entry["id"]: set(entry["listed"]) for entry in scope_entries if "listed" in entry}
    ordered = agency_first(
        [entry for entry in scope_entries if not entry.get("incomplete")],
        lambda entry: entry["total"],
        lambda entry: entry["id"],
        lambda entry: entry["agency"],
    )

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
            sample = set(candidate["sample"]) if "sample" in candidate else None
            stored = [
                row
                for row in rows_with_attachment_text(db, document)
                if sample is None or row[0] in sample
            ]
            if len(stored) != candidate.get("sampleLimit", candidate["total"]) or not all(
                revision and re.fullmatch(r"[A-Z0-9-]+", identifier)
                for identifier, revision, _ in stored
            ):
                continue
            # The docket status is patched in separately, so a changed or failed lookup
            # never forces a new analysis. A failed lookup keeps the previous status.
            inputs = {
                name: value
                for name, value in candidate.items()
                if name not in ("officialStatus", "listed")
            }
            fingerprint = hashlib.sha256(encode([inputs_version, inputs, stored])).hexdigest()
            previous = cached.get(key)
            status = candidate.get("officialStatus")
            if status and not valid_official_status(status, document):
                status = None
            if not status and previous:
                status = json.loads(previous[1])["dataset"].get("officialStatus")
            if previous and previous[0]["inputFingerprint"] == fingerprint:
                entry, raw = with_status(previous, status)
                assets.append(({**entry, "verifiedAt": datetime.now(UTC).isoformat()}, raw))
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
                    posted_counts=candidate.get("postedCounts"),
                    cache=vectors,
                    cancelled=lambda: time.monotonic() >= deadline,
                )
                if summary := candidate.get("officialSummary"):
                    snapshot["dataset"]["officialSummary"] = summary
                if status:
                    snapshot["dataset"]["officialStatus"] = status
                raw = encode(snapshot)
            except AnalysisCancelled:
                continue
            except (ValueError, RuntimeError, OSError, ImportError) as error:
                print(f"Skipped featured scope {document} ({type(error).__name__}).")
                continue
            if len(raw) > MAX_SNAPSHOT:
                continue
            dataset = snapshot["dataset"]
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
                        "insight": insight_for(dataset),
                        "sha256": hashlib.sha256(raw).hexdigest(),
                        "inputFingerprint": fingerprint,
                        "verifiedAt": datetime.now(UTC).isoformat(),
                    },
                    raw,
                )
            )
        # Documents without a new snapshot keep their earlier one in any remaining places.
        built = {entry["document"] for entry, _ in assets}
        carried = carried_assets(cached.values(), built, listed, db)
    if carried := carried[: MAX_FEATURED - len(assets)]:
        assets = agency_first(
            assets + carried,
            published_total,
            lambda asset: asset[0]["document"],
            lambda asset: asset[0]["agency"],
        )
    # Leave out the last snapshots rather than write a package too large to restore.
    size = 0
    kept = []
    for entry, raw in assets:
        size += len(zlib.compress(raw)) + 2_000
        if size > MAX_FEATURED_PACKAGE - 100_000:
            print(f"Left out {entry['document']} to keep the featured package restorable.")
            break
        kept.append((entry, raw))
    assets = kept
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


def analysis_page(entry):
    """A static address with its own title and description that forwards to the analysis."""
    title = html.escape(f"{entry['title']} | Public Comment Explorer")
    description = html.escape(entry["insight"])
    canonical = f"{SITE_URL}analyses/{entry['id']}/"
    target = html.escape(f"../../?data=snapshot&featured={entry['id']}")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{description}">
<meta property="og:type" content="website">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{canonical}">
<link rel="canonical" href="{canonical}">
<meta http-equiv="refresh" content="0; url={target}">
</head>
<body>
<p><a href="{target}">Open this analysis in Public Comment Explorer</a></p>
</body>
</html>
"""


def stage(package, public):
    assets = load_package(package)
    if not assets:
        return
    directory = public / "featured"
    directory.mkdir(parents=True, exist_ok=True)
    for entry, raw in assets:
        (directory / f"{entry['id']}-{entry['sha256']}.json").write_bytes(raw)
        page = public / "analyses" / entry["id"]
        page.mkdir(parents=True, exist_ok=True)
        (page / "index.html").write_text(analysis_page(entry), encoding="utf-8")
    (public / "featured.json").write_bytes(
        encode(
            {
                "schemaVersion": 1,
                "datasets": [
                    {
                        key: value
                        for key, value in entry.items()
                        if key not in ("inputFingerprint", "verifiedAt")
                    }
                    | {"page": f"analyses/{entry['id']}/"}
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

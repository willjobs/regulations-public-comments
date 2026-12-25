"""Restore trusted Actions checkpoints and stage approved Explorer assets."""

import argparse
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
from urllib.parse import urlparse

from explorer_attachments import contains_attachment_contact, contains_contact
from refresh_discovery import DOCUMENT_ID, MAX_CHECKPOINT, MAX_CHECKPOINT_DB

MAX_FEED = 500_000
MAX_SNAPSHOT = 5_000_000
MAX_FEATURED_PACKAGE = 26_000_000
ARTIFACT = "explorer-discovery-v1"


def github(*args):
    return subprocess.check_output(["gh", "api", *args], timeout=90)


def read_member(archive, name, limit):
    item = archive.getinfo(name)
    if item.file_size > limit:
        raise ValueError(f"Oversized artifact member {name}")
    return archive.read(item)


def validate_feed(raw):
    feed = json.loads(raw)
    candidate_count = feed.get("candidateCount")
    if (
        feed.get("schemaVersion") != 1
        or type(candidate_count) is not int
        or candidate_count < 0
        or (candidate_count == 0 and feed.get("incompleteRefresh") is not True)
        or set(feed.get("categories", {})) != {"active", "emerging", "repeated", "diverse"}
    ):
        raise ValueError("Invalid discovery feed")
    return feed


def trusted_artifacts(name, workflow_file, events, max_size):
    """Yield retained artifacts from completed master runs of one workflow, newest first."""
    repo = os.environ["GITHUB_REPOSITORY"]
    current = os.environ["GITHUB_RUN_ID"]
    artifacts = json.loads(github(f"repos/{repo}/actions/artifacts?name={name}&per_page=100"))[
        "artifacts"
    ]
    if not artifacts:
        return
    artifacts.sort(key=lambda artifact: artifact["created_at"], reverse=True)
    workflow = json.loads(github(f"repos/{repo}/actions/workflows/{workflow_file}"))["id"]
    for artifact in artifacts:
        if artifact["expired"] or artifact["size_in_bytes"] > max_size:
            continue
        run_id = artifact["workflow_run"]["id"]
        if str(run_id) == current or artifact["workflow_run"]["head_branch"] != "master":
            continue
        previous = json.loads(github(f"repos/{repo}/actions/runs/{run_id}"))
        if (
            previous["status"] != "completed"
            or previous["workflow_id"] != workflow
            or previous["event"] not in events
            or previous["head_repository"]["full_name"] != repo
            or previous["head_branch"] != "master"
        ):
            continue
        yield artifact["id"], previous["id"]


def artifact_archive(artifact_id):
    repo = os.environ["GITHUB_REPOSITORY"]
    raw = github(f"repos/{repo}/actions/artifacts/{artifact_id}/zip")
    return zipfile.ZipFile(io.BytesIO(raw))


def restore(directory, feed_path):
    unusable = False
    for artifact_id, run_id in trusted_artifacts(
        ARTIFACT, "docs.yml", {"schedule", "workflow_dispatch"}, MAX_CHECKPOINT
    ):
        try:
            with artifact_archive(artifact_id) as archive:
                manifest_raw = read_member(archive, "state/manifest.json", 4096)
                manifest = json.loads(manifest_raw)
                corpus = read_member(archive, "state/discovery.sqlite3", MAX_CHECKPOINT)
                feed_raw = read_member(archive, "discovery.json", MAX_FEED)
            feed = validate_feed(feed_raw)
            if (
                manifest["schemaVersion"] != 1
                or len(corpus) != manifest["size"]
                or hashlib.sha256(corpus).hexdigest() != manifest["sha256"]
                or hashlib.sha256(feed_raw).hexdigest() != manifest["feedSha256"]
                or feed["generatedAt"] != manifest["generatedAt"]
            ):
                raise ValueError("Unmatched artifact revisions")
            with tempfile.TemporaryDirectory(dir=directory.parent) as temporary:
                database = Path(temporary) / "discovery.sqlite3"
                database.write_bytes(corpus)
                with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as db:
                    if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                        raise ValueError("Invalid checkpoint database")
                    tables = {
                        row[0]
                        for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                    }
                    if not {"scopes", "records", "analyses"} <= tables:
                        raise ValueError("Missing checkpoint tables")
                directory.mkdir(parents=True, exist_ok=True)
                database.replace(directory / database.name)
            (directory / "manifest.json").write_bytes(manifest_raw)
            feed_path.write_bytes(feed_raw)
            print(f"Restored discovery checkpoint from run {run_id}.")
            return
        except (
            OSError,
            KeyError,
            ValueError,
            sqlite3.Error,
            zipfile.BadZipFile,
            subprocess.SubprocessError,
        ):
            unusable = True
            print(f"Skipping unusable discovery artifact {artifact_id}.")
    if unusable:
        raise ValueError("No valid checkpoint remains among the retained discovery artifacts")
    print("No retained valid checkpoint was found.")


def verify_upload(directory, feed):
    """Verify artifact size and attachment screening before upload."""
    database = directory / "discovery.sqlite3"
    manifest = directory / "manifest.json"
    files = (
        (database, MAX_CHECKPOINT_DB),
        (manifest, 4096),
        (feed, MAX_FEED),
    )
    if any(path.stat().st_size > limit for path, limit in files):
        raise ValueError("Discovery artifact exceeds its restore size limits")
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'attachment_text'").fetchone():
            raise ValueError("Legacy unscreened attachment cache cannot be uploaded")
        for body, comment_id, withdrawn, inline in db.execute("""
            SELECT attachment_bodies.body, records.id,
                   json_extract(records.row, '$.withdrawn'), json_extract(records.row, '$.comment')
            FROM attachment_bodies
            LEFT JOIN records ON records.scope = attachment_bodies.scope
                AND records.id = attachment_bodies.comment_id
                AND records.revision = attachment_bodies.revision
            WHERE attachment_bodies.body != ''
        """):
            if (
                comment_id is None
                or withdrawn not in (None, False, 0, "false", "0")
                or contains_attachment_contact(body)
                or contains_contact(str(inline or ""))
            ):
                raise ValueError("Discovery artifact contains unscreened attachment text")


def download(url, destination, limit):
    """Fetch a file from the published site. Return False when it is not published."""
    response = subprocess.check_output(
        [
            "curl",
            "--silent",
            "--show-error",
            "--proto",
            "=https",
            "--max-time",
            "60",
            "--max-filesize",
            str(limit),
            "--output",
            str(destination),
            "--write-out",
            "%{http_code}",
            "--",
            url,
        ],
        timeout=65,
    )
    if response == b"404":
        return False
    if response != b"200" or destination.stat().st_size > limit:
        raise ValueError(f"Could not verify the currently published file at {url}")
    return True


def previous_feed(destination, url):
    """Carry the feed forward on a code deployment after checkpoint expiry."""
    with tempfile.TemporaryDirectory() as directory:
        downloaded = Path(directory) / "discovery.json"
        if not download(url, downloaded, MAX_FEED):
            return
        raw = downloaded.read_bytes()
        validate_feed(raw)
        destination.write_bytes(raw)


def featured(public):
    config = json.loads(os.environ.get("EXPLORER_FEATURED_SNAPSHOTS") or "[]")
    if not isinstance(config, list) or len(config) > 5:
        raise ValueError("Expected a list of up to five approved snapshots")
    if not config:
        return
    destination = public / "featured"
    destination.mkdir(parents=True, exist_ok=True)
    manifest = []
    ids = set()
    for entry in config:
        key, url, digest = entry["id"], entry["url"], entry["sha256"]
        if (
            not re.fullmatch(r"[a-z0-9-]{1,64}", key)
            or key in ids
            or urlparse(url).scheme != "https"
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
        ):
            raise ValueError("Invalid approved snapshot configuration")
        ids.add(key)
        target = destination / f"{key}-{digest}.json"
        subprocess.run(
            [
                "curl",
                "--fail",
                "--silent",
                "--location",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "--max-filesize",
                str(MAX_SNAPSHOT),
                "--max-time",
                "60",
                "--output",
                str(target),
                "--",
                url,
            ],
            check=True,
            timeout=65,
        )
        if target.stat().st_size > MAX_SNAPSHOT:
            raise ValueError("Oversized featured snapshot")
        raw = target.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Unapproved featured snapshot checksum")
        snapshot = json.loads(raw)
        dataset = snapshot["dataset"]
        document = dataset["source"].removeprefix("https://www.regulations.gov/document/")
        if (
            snapshot["schemaVersion"] != 1
            or dataset["origin"] != "snapshot"
            or dataset["source"] != f"https://www.regulations.gov/document/{document}"
            or not DOCUMENT_ID.fullmatch(document)
            or not 1 <= len(dataset["records"]) <= 500
            or not entry["insight"].strip()
            or not entry["agency"].strip()
        ):
            raise ValueError("Invalid featured snapshot")
        manifest.append(
            {
                "id": key,
                "document": document,
                "title": dataset["title"],
                "agency": entry["agency"],
                "date": dataset["snapshot"],
                "records": len(dataset["records"]),
                **(
                    {"sourceTotal": dataset["provenance"]["sourceTotal"]}
                    if "sourceTotal" in dataset.get("provenance", {})
                    else {}
                ),
                "insight": entry["insight"],
                "sha256": digest,
            }
        )
    (public / "featured.json").write_text(
        json.dumps({"schemaVersion": 1, "datasets": manifest}), encoding="utf-8"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    checkpoint = subcommands.add_parser("restore")
    checkpoint.add_argument("directory", type=Path)
    checkpoint.add_argument("feed", type=Path)
    upload = subcommands.add_parser("verify-upload")
    upload.add_argument("directory", type=Path)
    upload.add_argument("feed", type=Path)
    previous = subcommands.add_parser("previous-feed")
    previous.add_argument("destination", type=Path)
    previous.add_argument("url")
    approved = subcommands.add_parser("featured")
    approved.add_argument("public", type=Path)
    args = parser.parse_args()
    if args.command == "restore":
        restore(args.directory.resolve(), args.feed)
    elif args.command == "verify-upload":
        verify_upload(args.directory, args.feed)
    elif args.command == "previous-feed":
        previous_feed(args.destination, args.url)
    else:
        featured(args.public)


if __name__ == "__main__":
    main()

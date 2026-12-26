"""Command-line interface for the Regulations.gov downloader."""

import logging
import os
import sqlite3
import sys
from argparse import ArgumentParser
from collections.abc import Sequence
from pathlib import Path

import requests

from ._attachments import attachment_rows, download_attachments
from ._mirror_downloader import MirrulationsDownloader
from .downloader import CommentsDownloader


def main(argv: Sequence[str] | None = None) -> int:
    parser = ArgumentParser(description="Download Regulations.gov comments and their attachments")
    parser.add_argument("--key", help="API key (defaults to REGULATIONS_GOV_API_KEY)")
    parser.add_argument(
        "--source",
        choices=("api", "mirrulations"),
        default="api",
        help="Where to read comments: the official API (default), or the Mirrulations archive, "
        "which needs no key and can lag the API",
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--document", help="Public document ID for which to download comments")
    target.add_argument("--docket", help="Public docket ID for which to download comments")
    target.add_argument("--from-csv", type=Path, help="Download files for an existing comment CSV")
    target.add_argument(
        "--from-sqlite", type=Path, help="Download files for an existing comments database"
    )
    parser.add_argument(
        "--attachments-dir", type=Path, help="Save public comment files from Mirrulations"
    )
    args = parser.parse_args(argv)
    existing = args.from_csv or args.from_sqlite
    if existing and args.attachments_dir is None:
        parser.error("--attachments-dir is required with --from-csv or --from-sqlite")
    key = args.key if args.key is not None else os.environ.get("REGULATIONS_GOV_API_KEY")
    downloader: CommentsDownloader | MirrulationsDownloader | None = None
    if not existing:
        if args.source == "mirrulations":
            downloader = MirrulationsDownloader()
        elif not key:
            parser.error("supply --key or set REGULATIONS_GOV_API_KEY")
        else:
            downloader = CommentsDownloader(api_key=key)
    logger = logging.getLogger(__package__)
    handler = logging.StreamHandler(sys.stdout)
    previous_level = logger.level
    previous_propagation = logger.propagate
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        complete = True
        comment_ids = None
        if downloader is not None:
            export = Path(f"{args.docket or args.document}.csv")
            if args.docket is not None:
                summary = downloader.gather_comments_by_docket(args.docket, csv_filename=export)
            else:
                summary = downloader.gather_comments_by_document(args.document, csv_filename=export)
            complete = summary.complete
            comment_ids = set(summary.collected_ids)
        else:
            export = existing
        if args.attachments_dir is not None:
            rows = attachment_rows(export, sqlite=args.from_sqlite is not None, ids=comment_ids)
            counts = download_attachments(rows, args.attachments_dir)
            print(
                "Attachments: " + ", ".join(f"{count} {status}" for status, count in counts.items())
            )
            print(f"Attachment manifest: {args.attachments_dir / 'manifest.sqlite'}")
            complete = complete and not counts["failed"]
        return 0 if complete else 1
    except KeyboardInterrupt as error:
        print("Download interrupted", file=sys.stderr)
        for note in getattr(error, "__notes__", ()):
            print(note, file=sys.stderr)
        return 130
    except (requests.RequestException, RuntimeError, ValueError, OSError, sqlite3.Error) as error:
        print(f"Download failed: {error}", file=sys.stderr)
        for note in getattr(error, "__notes__", ()):
            print(note, file=sys.stderr)
        if (
            isinstance(error, requests.HTTPError)
            and error.response is not None
            and error.response.status_code == 429
        ):
            retry_after = error.response.headers.get("Retry-After")
            if retry_after is not None:
                print(f"Retry-After: {retry_after}", file=sys.stderr)
        return 1
    finally:
        logger.removeHandler(handler)
        handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagation
        if downloader is not None:
            downloader.close()

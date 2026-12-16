"""Command-line interface for the Regulations.gov downloader."""

import os
import sqlite3
import sys
from argparse import ArgumentParser

import requests

from .downloader import CommentsDownloader


def main(argv=None):
    parser = ArgumentParser(description="Download comments on a given document or docket")
    parser.add_argument("--key", help="API key (defaults to REGULATIONS_GOV_API_KEY)")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--document", help="Public document ID for which to download comments")
    target.add_argument("--docket", help="Public docket ID for which to download comments")
    args = parser.parse_args(argv)
    key = args.key if args.key is not None else os.environ.get("REGULATIONS_GOV_API_KEY")
    if not key:
        parser.error("supply --key or set REGULATIONS_GOV_API_KEY")
    downloader = CommentsDownloader(api_key=key)
    try:
        if args.docket is not None:
            summary = downloader.gather_comments_by_docket(
                args.docket, csv_filename=f"{args.docket}.csv"
            )
        else:
            summary = downloader.gather_comments_by_document(
                args.document, csv_filename=f"{args.document}.csv"
            )
        return 0 if summary.complete else 1
    except (requests.RequestException, RuntimeError, ValueError, OSError, sqlite3.Error) as error:
        print(f"Download failed: {error}", file=sys.stderr)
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
        downloader.close()

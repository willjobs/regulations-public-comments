"""Compatibility module for source checkouts after installing the package."""

from regulations_public_comments import CommentsDownloader, DownloadSummary
from regulations_public_comments.cli import main

__all__ = ["CommentsDownloader", "DownloadSummary", "main"]

if __name__ == "__main__":
    raise SystemExit(main())

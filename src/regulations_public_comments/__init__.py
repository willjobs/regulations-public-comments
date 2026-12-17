"""Download public comments, documents, and dockets from Regulations.gov."""

import logging

from ._errors import (
    DownloaderError,
    DownloadFailure,
    IncompleteDownloadError,
    InvalidResponseError,
    PaginationError,
    get_download_failure,
)
from ._models import DownloadSummary, ResourceType
from .downloader import CommentsDownloader

__all__ = [
    "CommentsDownloader",
    "DownloadSummary",
    "DownloadFailure",
    "get_download_failure",
    "DownloaderError",
    "IncompleteDownloadError",
    "InvalidResponseError",
    "PaginationError",
    "ResourceType",
]

logging.getLogger(__name__).addHandler(logging.NullHandler())

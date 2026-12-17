"""Errors raised while retrieving Regulations.gov data."""

from ._models import DownloadSummary


class DownloaderError(RuntimeError):
    """Base class for downloader-specific failures."""


class IncompleteDownloadError(DownloaderError):
    """The download ended before all requested records could be collected."""

    partial_summary: DownloadSummary | None = None


class InvalidResponseError(IncompleteDownloadError):
    """The API returned a response with an unexpected structure."""


class PaginationError(IncompleteDownloadError):
    """The API's pagination or timestamp cursor could not advance."""

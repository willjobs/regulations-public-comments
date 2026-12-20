"""Errors raised while retrieving Regulations.gov data."""

from dataclasses import dataclass

from ._models import DownloadSummary


class DownloaderError(RuntimeError):
    """Base class for downloader-specific failures."""


class IncompleteDownloadError(DownloaderError):
    """The download ended before all requested records could be collected.

    partial_summary contains saved and skipped IDs when write progress is available.
    """

    partial_summary: DownloadSummary | None = None


class InvalidResponseError(IncompleteDownloadError):
    """The API returned a response with an unexpected structure."""


class PaginationError(IncompleteDownloadError):
    """The API's pagination or timestamp cursor could not advance."""


@dataclass(frozen=True, slots=True)
class DownloadFailure:
    """Records persisted before a download stopped and IDs from the failed batch.

    failed_id identifies the resource being retrieved when known. sqlite_only_ids
    lists rows committed to SQLite before the matching CSV write failed. batch_ids
    lists the IDs involved in a failed write.
    """

    summary: DownloadSummary
    failed_id: str | None
    sqlite_only_ids: tuple[str, ...] = ()
    batch_ids: tuple[str, ...] = ()


def get_download_failure(error: BaseException) -> DownloadFailure | None:
    """Recover progress while preserving the original exception type."""
    failure = getattr(error, "download_failure", None)
    return failure if isinstance(failure, DownloadFailure) else None


def record_download_failure(error: BaseException, failure: DownloadFailure) -> None:
    setattr(error, "download_failure", failure)
    if isinstance(error, IncompleteDownloadError):
        error.partial_summary = failure.summary

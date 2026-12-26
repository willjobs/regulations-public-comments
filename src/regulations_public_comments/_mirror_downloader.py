"""Download public comments from the Mirrulations archive, a copy of Regulations.gov."""

import json
import logging
import re
import threading
from collections import deque
from collections.abc import Callable, Generator, Iterable, Iterator, Sequence
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from functools import partial
from itertools import islice
from types import TracebackType
from typing import Self, TypeVar
from urllib.parse import quote

import requests

from . import _exports as exports
from ._config import DETAIL_BATCH_SIZE
from ._errors import DownloaderError, IncompleteDownloadError, InvalidResponseError
from ._mirrulations import (
    IDENTIFIER,
    MIRROR,
    UNREADABLE,
    Entry,
    Mirror,
    agency_folder,
    list_keys,
    sample_order,
    with_retries,
    withdrawn,
)
from ._models import Attachment, DownloadSummary, ExportRow, FilePath, Resource
from ._validation import detail_resource, included_attachments
from .downloader import CommentsDownloader, _discovery_failure, _export_details, _Progress

logger = logging.getLogger(__name__)

THREADS = 32
MAX_ARCHIVE_KEYS = 2_000_000
# A download is rejected when more than this many comments, and this share, cannot be read.
FAILURE_FLOOR = 10
FAILURE_SHARE = 0.05
_DOCUMENT_ID = re.compile(rf"({IDENTIFIER.pattern})-\d+")
_COPY = re.compile(r"(.+?)(?:\(\d+\))?\.json")
# The archive's note that it could not fetch a resource.
_MARKER = re.compile(r"(.+?)(?:\(\d+\))?_UNAVAILABLE(?:\(\d+\))?")

Item = TypeVar("Item")
Result = TypeVar("Result")


@dataclass(frozen=True)
class _Copy:
    resource: Resource
    attachments: list[Attachment] | None


@dataclass(frozen=True)
class _Selection:
    """The comments that the archive lists for one docket, and which of them are wanted."""

    docket_id: str
    document_id: str | None
    object_id: str | None
    # File keys and modification times by comment ID, in reading order. An ID that the
    # archive only marks as unavailable has no files.
    files: dict[str, list[tuple[str, str]]]


def _pause(cancelled: threading.Event, seconds: float) -> None:
    if cancelled.wait(seconds):
        raise CancelledError


def _text_prefix(docket_id: str) -> str:
    return f"raw-data/{agency_folder(docket_id)}/{docket_id}/text-{docket_id}/"


def _by_resource(entries: Iterable[Entry]) -> dict[str, list[tuple[str, str]]]:
    """Group the repeated files of each resource, such as ID.json and ID(1).json."""
    files: dict[str, list[tuple[str, str]]] = {}
    for key, _, _, modified in entries:
        if match := _COPY.fullmatch(key.rsplit("/", 1)[-1]):
            files.setdefault(match[1], []).append((key, modified))
    return files


def _text(resource: Resource, name: str) -> str:
    value = resource["attributes"].get(name)
    return value if isinstance(value, str) else ""


class MirrulationsDownloader:
    """Download public comments from the Mirrulations archive without an API key.

    The archive is a public copy of Regulations.gov. It can lag behind the official API, and a
    later withdrawal or edit may not be reflected. Use CommentsDownloader for the official source.
    Comments are returned in the order of the SHA-256 digests of their IDs, and comments that the
    archive marks as withdrawn are left out.
    """

    def __init__(self, *, threads: int = THREADS) -> None:
        if not isinstance(threads, int) or isinstance(threads, bool) or threads < 1:
            raise ValueError("threads must be a positive integer")
        self._threads = threads
        self._mirror = Mirror()
        self._pool: ThreadPoolExecutor | None = None

    def close(self) -> None:
        """Stop pending reads and release pooled HTTP connections."""
        if self._pool is not None:
            self._pool.shutdown(cancel_futures=True)
            self._pool = None
        self._mirror.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def iter_comments_by_document(
        self, document_id: str, *, skip_missing: bool = True
    ) -> Iterator[ExportRow]:
        """Yield normalized comment records on one document.

        Comments that cannot be read are omitted with a warning. Set skip_missing=False to raise
        IncompleteDownloadError at the first one instead. Without their text they cannot be
        matched to a document, so this covers every unreadable comment in the docket.
        """
        yield from self._iter(self._select_document(document_id), skip_missing)

    def iter_comments_by_docket(
        self, docket_id: str, *, skip_missing: bool = True
    ) -> Iterator[ExportRow]:
        """Yield normalized comment records in a docket, once per ID.

        Comments that cannot be read are omitted with a warning. Set skip_missing=False to raise
        IncompleteDownloadError at the first one instead.
        """
        yield from self._iter(self._select_docket(docket_id), skip_missing)

    def gather_comments_by_document(
        self,
        document_id: str,
        db_filename: FilePath | None = None,
        csv_filename: FilePath | None = None,
        *,
        resume: bool = False,
    ) -> DownloadSummary:
        """Export a document's comments to CSV, SQLite or both.

        Comments that cannot be read are reported in missing_ids. With resume=True, a file-backed
        SQLite destination without CSV reuses the comment rows it already holds.
        """
        CommentsDownloader._require_output(db_filename, csv_filename, resume=resume)
        csv_output = CommentsDownloader._csv_output(csv_filename, "comments_detail")
        return self._gather(
            self._select_document(document_id), db_filename, csv_output, resume=resume
        )

    def gather_comments_by_docket(
        self,
        docket_id: str,
        db_filename: FilePath | None = None,
        csv_filename: FilePath | None = None,
        *,
        resume: bool = False,
    ) -> DownloadSummary:
        """Export a docket's comments to CSV, SQLite or both.

        Comments that cannot be read are reported in missing_ids. With resume=True, a file-backed
        SQLite destination without CSV reuses the comment rows it already holds.
        """
        CommentsDownloader._require_output(db_filename, csv_filename, resume=resume)
        csv_output = CommentsDownloader._csv_output(csv_filename, "comments_detail")
        return self._gather(self._select_docket(docket_id), db_filename, csv_output, resume=resume)

    def _iter(self, selection: _Selection, skip_missing: bool) -> Iterator[ExportRow]:
        missing: list[str] = []
        for comment_id, row in self._rows(selection, selection.files):
            if row is not None:
                yield row
                continue
            if not skip_missing:
                with _discovery_failure(comment_id):
                    raise IncompleteDownloadError(
                        f"Incomplete download: could not read {comment_id} from the archive"
                    )
            missing.append(comment_id)
        if missing:
            logger.warning("Incomplete download. Missing detail IDs: %s", ", ".join(missing))

    def _gather(
        self,
        selection: _Selection,
        db_filename: FilePath | None,
        csv_output: exports.CsvOutput | None,
        *,
        resume: bool,
    ) -> DownloadSummary:
        progress = _Progress()
        relationships = {"docketId": selection.docket_id}
        if selection.document_id is not None:
            relationships["commentOnDocumentId"] = selection.document_id

        with exports.database(db_filename) as conn:

            def wanted() -> Iterator[str]:
                for comment_id in selection.files:
                    if (
                        resume
                        and conn is not None
                        and conn.has_detail("comments", comment_id, dict(relationships))
                    ):
                        progress.resumed.append(comment_id)
                    else:
                        yield comment_id

            def records() -> Generator[tuple[str, ExportRow], None, None]:
                for comment_id, row in self._rows(selection, wanted()):
                    if row is None:
                        progress.missing.append(comment_id)
                    else:
                        yield comment_id, row

            # Closing cancels pending reads when a write fails.
            with closing(records()) as rows:
                return _export_details(
                    "comments",
                    rows,
                    progress,
                    CommentsDownloader._output_data,
                    conn,
                    csv_output,
                    DETAIL_BATCH_SIZE,
                )

    def _select_docket(self, docket_id: str) -> _Selection:
        if not isinstance(docket_id, str) or not IDENTIFIER.fullmatch(docket_id):
            raise ValueError(f"Invalid docket ID: {docket_id!r}")
        return _Selection(docket_id, None, None, self._list_comment_files(docket_id))

    def _select_document(self, document_id: str) -> _Selection:
        match = _DOCUMENT_ID.fullmatch(document_id) if isinstance(document_id, str) else None
        if match is None:
            raise ValueError(f"Invalid document ID: {document_id!r}")
        docket_id = match[1]
        prefix = f"{_text_prefix(docket_id)}documents/{document_id}"
        files = _by_resource(self._list(prefix))
        if document_id not in files:
            raise self._not_found("document", document_id)
        document = self._read(document_id, files[document_id], threading.Event())
        if document is None:
            raise IncompleteDownloadError(
                f"Incomplete download: could not read document {document_id} from the archive"
            )
        object_id = _text(document.resource, "objectId")
        if not object_id:
            raise InvalidResponseError(
                f"Incomplete download: document {document_id} lacks an internal objectId"
            )
        return _Selection(docket_id, document_id, object_id, self._list_comment_files(docket_id))

    def _list_comment_files(self, docket_id: str) -> dict[str, list[tuple[str, str]]]:
        entries = self._list(f"{_text_prefix(docket_id)}comments/")
        files = _by_resource(entries)
        for key, *_ in entries:
            match = _MARKER.fullmatch(key.rsplit("/", 1)[-1])
            if match and IDENTIFIER.fullmatch(match[1]):
                files.setdefault(match[1], [])
        if not files:
            raise self._not_found("comments for docket", docket_id)
        logger.info("%d comment IDs listed for %s in the archive", len(files), docket_id)
        return {key: files[key] for key in sorted(files, key=sample_order)}

    @staticmethod
    def _not_found(kind: str, identifier: str) -> DownloaderError:
        return DownloaderError(
            f"The Mirrulations archive has no {kind} {identifier}. The archive can lag behind "
            "Regulations.gov, so check the ID or use the API source."
        )

    def _list(self, prefix: str) -> list[Entry]:
        """List the objects directly under a prefix."""
        try:
            entries = list_keys(
                self._mirror,
                prefix,
                sleep=partial(_pause, threading.Event()),
                max_keys=MAX_ARCHIVE_KEYS,
            )
        except requests.RequestException as error:
            raise IncompleteDownloadError(
                f"Incomplete download: could not list the archive ({error})"
            ) from error
        except ValueError as error:
            raise InvalidResponseError(f"Incomplete download: {error}") from error
        return [entry for entry in entries if "/" not in entry[0].removeprefix(prefix)]

    def _read(
        self, identifier: str, files: Sequence[tuple[str, str]], cancelled: threading.Event
    ) -> _Copy | None:
        """The newest copy of a resource, or None if any copy cannot be read.

        An unreadable copy might be a withdrawal, so no other copy is published in its place.
        """
        newest: tuple[tuple[str, bool, str, str], _Copy] | None = None
        for key, modified in files:
            url = f"{MIRROR}/{quote(key, safe='/')}"
            try:
                payload = with_retries(
                    lambda url=url: json.loads(self._mirror.get(url)),  # type: ignore[misc]
                    partial(_pause, cancelled),
                )
                resource = detail_resource(payload, url, identifier)
                copy = _Copy(resource, included_attachments(payload, url))
                rank = (
                    _text(resource, "modifyDate"),
                    withdrawn(resource["attributes"]),
                    modified,
                    json.dumps(payload, sort_keys=True),
                )
            except (*UNREADABLE, InvalidResponseError, RecursionError) as error:
                logger.debug("Could not read %s: %s", key, error)
                return None
            if newest is None or rank > newest[0]:
                newest = rank, copy
        return newest[1] if newest else None

    def _window(
        self, function: Callable[[Item], Result], items: Iterable[Item]
    ) -> Iterator[tuple[Item, Result]]:
        """Run function on a few items at a time and yield the results in input order."""
        if self._pool is None:
            self._pool = ThreadPoolExecutor(self._threads, thread_name_prefix="mirrulations")
        pool = self._pool
        remaining = iter(items)
        pending: deque[tuple[Item, Future[Result]]] = deque()
        try:
            for item in islice(remaining, 2 * self._threads):
                pending.append((item, pool.submit(function, item)))
            while pending:
                item, future = pending.popleft()
                result = future.result()
                for following in islice(remaining, 1):
                    pending.append((following, pool.submit(function, following)))
                yield item, result
        finally:
            for _, future in pending:
                future.cancel()

    def _document_objects(self, docket_id: str, cancelled: threading.Event) -> dict[str, str]:
        """Map each document's internal objectId to its ID."""
        files = _by_resource(self._list(f"{_text_prefix(docket_id)}documents/"))
        objects = {}
        for document_id, document in self._window(
            lambda key: self._read(key, files[key], cancelled), files
        ):
            if document is None:
                logger.warning("Could not read document %s from the archive", document_id)
            elif object_id := _text(document.resource, "objectId"):
                objects[object_id] = document_id
        return objects

    def _rows(
        self, selection: _Selection, comment_ids: Iterable[str]
    ) -> Iterator[tuple[str, ExportRow | None]]:
        """Yield wanted comments as rows, and unreadable ones with None."""
        cancelled = threading.Event()
        # Comments marked as unavailable are not read, so they say nothing about failures.
        total = sum(map(bool, selection.files.values()))
        allowed = max(FAILURE_FLOOR, int(total * FAILURE_SHARE))
        failed = 0
        # Each document's ID by its internal objectId, and the reverse, read when first needed.
        parents: tuple[dict[str, str], dict[str, str]] | None = None
        try:
            for comment_id, comment in self._window(
                lambda key: self._read(key, selection.files[key], cancelled), comment_ids
            ):
                if comment is None:
                    attempted = bool(selection.files[comment_id])
                    failed += attempted
                    yield comment_id, None
                    if attempted and (failed > allowed or failed == total):
                        raise IncompleteDownloadError(
                            f"Incomplete download: could not read {failed} of {total} comments "
                            "from the archive"
                        )
                    continue
                resource = comment.resource
                if withdrawn(resource["attributes"]):
                    continue
                parent = resource["attributes"].get("commentOnDocumentId")
                object_id = resource["attributes"].get("commentOn")
                document_id = selection.document_id
                if document_id is not None:
                    if parent != document_id and (
                        parent not in (None, "") or object_id != selection.object_id
                    ):
                        continue
                    relationships = {
                        "commentOnDocumentId": document_id,
                        "commentOn": selection.object_id,
                    }
                else:
                    relationships = {}
                    if parent in (None, "") or object_id in (None, ""):
                        if parents is None:
                            documents = self._document_objects(selection.docket_id, cancelled)
                            parents = documents, {doc: obj for obj, doc in documents.items()}
                        if parent in (None, "") and isinstance(object_id, str):
                            relationships["commentOnDocumentId"] = parents[0].get(object_id)
                        elif isinstance(parent, str):
                            relationships["commentOn"] = parents[1].get(parent)
                relationships["docketId"] = selection.docket_id
                # Only blanks are filled, as the API downloader does.
                blanks = {
                    key: value
                    for key, value in relationships.items()
                    if value and resource["attributes"].get(key) in (None, "")
                }
                resource = CommentsDownloader._with_relationships(resource, blanks)
                yield (
                    comment_id,
                    exports.normalize_resource(resource, "commentId", comment.attachments),
                )
        finally:
            cancelled.set()

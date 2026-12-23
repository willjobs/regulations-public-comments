"""Save advertised public comment files and record their transfer outcomes."""

import csv
import json
import sqlite3
import tempfile
import time
from collections.abc import Iterable, Iterator, Mapping, Set
from contextlib import closing
from pathlib import Path

import requests

from ._exports.csv import next_csv_row, read_csv_rows
from ._http import _retry_delay
from ._mirrulations import mirror_file

_FIELDS = ("commentId", "docketId", "agencyId", "attachments", "attachmentLinks")
_RETRYABLE = {429, 500, 502, 503, 504}


def _latest_rows(
    rows: Iterable[Mapping[str, object]], columns: Iterable[str], ids: Set[str] | None
) -> Iterable[dict[str, str]]:
    available = set(columns)
    if "commentId" not in available or not available & {"attachments", "attachmentLinks"}:
        raise ValueError("Expected a comment detail export with commentId and attachment metadata")
    latest = {}
    for row in rows:
        comment = str(row["commentId"] or "")
        if ids is None or comment in ids:
            latest[comment] = {field: str(row.get(field) or "") for field in _FIELDS}
    return latest.values()


def attachment_rows(
    export: Path, *, sqlite: bool, ids: Set[str] | None = None
) -> Iterable[dict[str, str]]:
    if ids is not None and not ids:
        return ()
    if not sqlite:
        with export.open(encoding="utf-8-sig", newline="") as stream:
            csv_columns = next_csv_row(csv.reader(stream)) or []
        return _latest_rows(read_csv_rows(export), csv_columns, ids)

    with closing(sqlite3.connect(export.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        columns = {row["name"] for row in db.execute("PRAGMA table_info(comments_detail)")}
        fields = [field for field in _FIELDS if field in columns]
        if not fields:
            raise ValueError("SQLite export has no comments_detail table")
        selection = ", ".join(f'"{field}"' for field in fields)
        rows = db.execute(f"SELECT {selection} FROM comments_detail")
        return _latest_rows((dict(row) for row in rows), columns, ids)


def _entries(row: Mapping[str, str]) -> Iterator[tuple[str | None, str, int | None]]:
    attachments = json.loads(row["attachments"] or "null")
    if not attachments:
        for url in row["attachmentLinks"].split("|"):
            if url := url.strip():
                yield None, url, None
        return
    for attachment in attachments:
        identifier = str(attachment["id"]) if attachment.get("id") is not None else None
        attributes = attachment.get("attributes") or {}
        variants = []
        if not attributes.get("restrictReasonType"):
            variants = [
                format
                for format in attributes.get("fileFormats") or ()
                if isinstance(format.get("fileUrl"), str) and format["fileUrl"]
            ]
        if not variants:
            yield identifier, "", None
        for variant in variants:
            size = variant.get("size")
            yield identifier, variant["fileUrl"], size if type(size) is int else None


def _save(session: requests.Session, url: str, destination: Path, expected: int | None) -> int:
    for attempt in range(3):
        delay: float = 2**attempt
        temporary = None
        try:
            with session.get(url, stream=True, timeout=(10, 60), allow_redirects=False) as reply:
                if reply.status_code != 200:
                    wait = _retry_delay(reply.headers.get("Retry-After"))
                    delay = delay if wait is None else wait
                    raise requests.HTTPError(
                        f"Mirror returned HTTP {reply.status_code}", response=reply
                    )
                mime = reply.headers.get("Content-Type", "").split(";", 1)[0].lower()
                if mime == "text/html" and destination.suffix.lower() not in {".html", ".htm"}:
                    raise ValueError("Mirror returned HTML for a non-HTML attachment")
                size = expected
                length = reply.headers.get("Content-Length")
                if size is None and length and not reply.headers.get("Content-Encoding"):
                    size = int(length)
                destination.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as file:
                    temporary = Path(file.name)
                    for chunk in reply.iter_content(256 * 1024):
                        written += file.write(chunk)
                        if size is not None and written > size:
                            raise ValueError(
                                f"Mirror response exceeds expected size of {size} bytes"
                            )
                if size is not None and written != size:
                    raise ValueError(f"Expected {size} bytes, received {written}")
                temporary.replace(destination)
                return written
        except requests.HTTPError as error:
            if error.response is None or error.response.status_code not in _RETRYABLE or delay > 30:
                raise
            if attempt == 2:
                raise
        except (
            requests.Timeout,
            requests.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
        ) as error:
            if isinstance(error, requests.exceptions.SSLError) or attempt == 2:
                raise
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        time.sleep(delay)
    raise AssertionError("Attachment transfer exhausted without a result")


def download_attachments(rows: Iterable[Mapping[str, str]], root: Path) -> dict[str, int]:
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    manifest = root / "manifest.sqlite"
    if manifest.is_symlink():
        raise ValueError("Attachment manifest cannot be a symbolic link")
    counts = dict.fromkeys(("saved", "skipped", "unavailable", "failed"), 0)
    with closing(sqlite3.connect(manifest)) as db, requests.Session() as session:
        session.headers["User-Agent"] = "regulations-public-comments attachment downloader/2.0"
        db.execute("""
            CREATE TABLE IF NOT EXISTS attachments (
                comment_id TEXT NOT NULL, entry TEXT NOT NULL, attachment_id TEXT,
                source_url TEXT, mirror_url TEXT, local_path TEXT,
                status TEXT NOT NULL, byte_count INTEGER, error TEXT,
                PRIMARY KEY (comment_id, entry)
            )
        """)
        for row in rows:
            comment = row["commentId"]
            seen = set()
            for index, (identifier, source, expected) in enumerate(_entries(row)):
                entry = source or f"unavailable:{identifier or index}"
                if entry in seen:
                    continue
                seen.add(entry)
                url = relative = error = None
                size = None
                status = "unavailable"
                if source:
                    try:
                        url, name = mirror_file(
                            comment, source, docket=row["docketId"], agency=row["agencyId"]
                        )
                        relative = (Path(comment) / name).as_posix()
                        destination = root / relative
                        if destination.resolve() != destination:
                            raise ValueError("Attachment destination contains a symbolic link")
                        previous = db.execute(
                            "SELECT mirror_url, status, byte_count FROM attachments "
                            "WHERE comment_id = ? AND entry = ?",
                            (comment, entry),
                        ).fetchone()
                        if (
                            previous
                            and previous[:2] == (url, "saved")
                            and destination.is_file()
                            and destination.stat().st_size == previous[2]
                            and expected in (None, previous[2])
                        ):
                            counts["skipped"] += 1
                            continue
                        size = _save(session, url, destination, expected)
                        status = "saved"
                    except (requests.RequestException, OSError, ValueError) as exc:
                        status, error = "failed", str(exc)
                counts[status] += 1
                with db:
                    db.execute(
                        "INSERT OR REPLACE INTO attachments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            comment,
                            entry,
                            identifier,
                            source or None,
                            url,
                            relative,
                            status,
                            size,
                            error,
                        ),
                    )
    return counts

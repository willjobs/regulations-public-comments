"""Collect Mirrulations files and cache extracted text for scheduled Explorer analytics."""

import json
import re
import subprocess
import tempfile
import time
import zipfile
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

import requests

MIRROR = "https://mirrulations.s3.amazonaws.com"
PUBLIC_ID = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*")
ATTACHMENT_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.[A-Za-z0-9]+")
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TEXT_CHARS = 40_000
RETRY_AFTER = timedelta(hours=12)
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def setup_attachment_cache(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS attachment_text (
            scope TEXT NOT NULL, comment_id TEXT NOT NULL, revision TEXT NOT NULL,
            source TEXT NOT NULL, status TEXT NOT NULL, body TEXT NOT NULL, retry_at TEXT,
            PRIMARY KEY (scope, comment_id, revision, source)
        )
    """)


def _public_row(row):
    return row.get("withdrawn") in (None, False, 0, "false", "0")


def _attachment_groups(row):
    exported = row.get("attachments")
    groups = json.loads(exported) if isinstance(exported, str) and exported else exported
    for group in groups or ():
        attrs = group.get("attributes") or {}
        if not attrs.get("restrictReasonType"):
            variants = [item for item in attrs.get("fileFormats") or () if item.get("fileUrl")]
            if variants:
                yield variants


def _mirror_url(row, source):
    comment = row["commentId"]
    docket = row.get("docketId") or comment.rpartition("-")[0]
    agency = row.get("agencyId") or docket.partition("-")[0]
    parsed = urlsplit(source)
    name = parsed.path.rsplit("/", 1)[-1]
    if (
        parsed.scheme != "https"
        or parsed.netloc != "downloads.regulations.gov"
        or not all(PUBLIC_ID.fullmatch(value) for value in (comment, docket, agency))
        or not ATTACHMENT_NAME.fullmatch(name)
    ):
        raise ValueError("Unsupported attachment location")
    return (
        f"{MIRROR}/raw-data/{agency}/{docket}/binary-{docket}/comments_attachments/{comment}_{name}",
        name,
    )


def _read_docx(path):
    with zipfile.ZipFile(path) as archive:
        document = archive.getinfo("word/document.xml")
        if document.file_size > MAX_FILE_BYTES:
            raise ValueError("Oversized Word document")
        root = ElementTree.fromstring(archive.read(document))
    return "\n".join(
        "".join(node.text or "" for node in paragraph.iter(f"{WORD_NS}t"))
        for paragraph in root.iter(f"{WORD_NS}p")
    )


def _extract_text(path, deadline):
    suffix = path.suffix.lower()
    if suffix == ".docx":
        text = _read_docx(path)
    elif suffix in {".txt", ".csv", ".tsv"}:
        data = path.read_bytes()
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    elif suffix in {".pdf", ".doc", ".rtf"}:
        command = {
            ".pdf": ["pdftotext", "-enc", "UTF-8", "-nopgbrk", str(path), "-"],
            ".doc": ["antiword", "-m", "UTF-8.txt", str(path)],
            ".rtf": ["unrtf", "--text", "--nopict", str(path)],
        }[suffix]
        text = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=max(0.1, min(12, deadline - time.monotonic())),
        ).stdout.decode("utf-8", errors="replace")
    else:
        return ""
    return re.sub(r"[^\S\n]+", " ", text.replace("\x00", "")).strip()[:MAX_TEXT_CHARS]


def _fetch_variant(session, row, variant, deadline):
    url, filename = _mirror_url(row, variant["fileUrl"])
    expected = variant.get("size")
    if isinstance(expected, int) and expected > MAX_FILE_BYTES:
        return "too_large", ""
    timeout = min(8, max(0.1, (deadline - time.monotonic()) / 2))
    with (
        session.get(
            url, stream=True, timeout=(timeout, timeout), allow_redirects=False
        ) as response,
        tempfile.TemporaryDirectory() as scratch,
    ):
        if response.status_code != 200:
            return f"http_{response.status_code}", ""
        path = Path(scratch) / filename
        count = 0
        with path.open("wb") as output:
            for chunk in response.iter_content(128 * 1024):
                if time.monotonic() >= deadline:
                    raise TimeoutError("Attachment collection time exhausted")
                count += len(chunk)
                if count > MAX_FILE_BYTES:
                    return "too_large", ""
                output.write(chunk)
        if isinstance(expected, int) and expected != count:
            return "size_mismatch", ""
        try:
            text = _extract_text(path, deadline)
        except (
            OSError,
            ValueError,
            subprocess.SubprocessError,
            zipfile.BadZipFile,
            KeyError,
            ElementTree.ParseError,
        ):
            return "extract_failed", ""
    return ("saved", text) if text else ("no_text", "")


def refresh_attachment_text(db, scopes, deadline):
    """Backfill cached and newly collected comments under the discovery time budget."""
    with db:
        db.execute("""
            DELETE FROM attachment_text
            WHERE NOT EXISTS (
                SELECT 1 FROM records
                WHERE records.scope = attachment_text.scope
                AND records.id = attachment_text.comment_id
                AND records.revision = attachment_text.revision
            )
        """)

    pending = []
    now = datetime.now(UTC)
    for scope in scopes:
        cache = {
            (key, revision, source): retry_at
            for key, revision, source, retry_at in db.execute(
                "SELECT comment_id, revision, source, retry_at FROM attachment_text WHERE scope = ?",
                (scope,),
            )
        }
        for key, revision, raw in db.execute(
            "SELECT id, revision, row FROM records WHERE scope = ? ORDER BY id", (scope,)
        ):
            row = json.loads(raw)
            if not _public_row(row):
                continue
            files = {item["fileUrl"]: item for group in _attachment_groups(row) for item in group}
            for source, variant in files.items():
                marker = (key, revision, source)
                retry_at = cache.get(marker)
                if marker not in cache or (retry_at and retry_at <= now.isoformat()):
                    pending.append((retry_at or "", scope, key, revision, row, variant))

    counts = defaultdict(int)
    with requests.Session() as session:
        session.headers["User-Agent"] = "regulations-public-comments Explorer/2.0"
        for _, scope, key, revision, row, variant in sorted(pending, key=lambda item: item[0]):
            if time.monotonic() + 2 >= deadline:
                break
            try:
                status, text = _fetch_variant(session, row, variant, deadline)
            except (requests.RequestException, OSError, ValueError):
                status, text = "transfer_failed", ""
            retry_at = None
            if status not in {"saved", "no_text", "too_large"}:
                retry_at = (now + RETRY_AFTER).isoformat()
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO attachment_text VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (scope, key, revision, variant["fileUrl"], status, text, retry_at),
                )
            counts[status] += 1
            if status in {"http_429", "http_503"}:
                break
    if counts or pending:
        print(f"Mirror attachments: {dict(counts)} across {len(pending)} pending file variants.")


def rows_with_attachment_text(db, scope):
    """Adapt the checkpoint rows without overwriting the text as submitted."""
    saved = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'attachment_text'").fetchone():
        saved = {
            (key, revision, url): text
            for key, revision, url, text in db.execute(
                "SELECT comment_id, revision, source, body FROM attachment_text "
                "WHERE scope = ? AND status = 'saved'",
                (scope,),
            )
        }
    for key, revision, raw in db.execute(
        "SELECT id, revision, row FROM records WHERE scope = ? ORDER BY id", (scope,)
    ):
        row = json.loads(raw)
        inline = str(row.get("comment") or "").strip()
        row["hasInlineText"] = bool(inline)
        bodies = []
        for variants in _attachment_groups(row) if _public_row(row) else ():
            body = next(
                (
                    saved[(key, revision, variant["fileUrl"])]
                    for variant in variants
                    if (key, revision, variant["fileUrl"]) in saved
                ),
                None,
            )
            if body:
                bodies.append(body)
        if bodies:
            row["comment"] = "\n\n".join([inline, *bodies] if inline else bodies)
            row["attachmentTextsIncluded"] = len(bodies)
        yield key, revision, row

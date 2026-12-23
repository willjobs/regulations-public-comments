"""Collect Mirrulations files and cache screened text for scheduled Explorer analytics."""

import json
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from heapq import merge
from pathlib import Path
from xml.etree import ElementTree

import requests

from regulations_public_comments._mirrulations import mirror_file

_EMAIL_LOCAL_RUN = re.compile(r"[\w.+-]+")
_EMAIL_DOMAIN = re.compile(r"[\w.-]+\.\w+\b")
_WORD_CHAR = re.compile(r"\w")
_PHONE = re.compile(r"\b\d{3}[ .-]\d{3}[ .-]\d{4}\b")
_ATTACHMENT_PHONE = re.compile(
    r"(?<!\w)(?:\+1[ .-]?)?(?:\(\d{3}\)[ .-]?|\d{3}[ .-])"
    r"\d{3}[ .-]\d{4}\b(?: {0,3}(?:ext\.?|x) {0,3}\d{1,8}\b)?",
    re.IGNORECASE,
)
EMAIL_MASK = "[email]"
PHONE_MASK = "[phone number]"
CONTACT_CACHE_VERSION = 1
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_WORD_XML_BYTES = 8 * 1024 * 1024
MAX_TEXT_CHARS = 40_000
MAX_EXTRACT_BYTES = 4 * MAX_TEXT_CHARS
MAX_CACHE_BYTES = 24 * 1024 * 1024
RETRY_AFTER = timedelta(hours=12)
REVALIDATE_AFTER = timedelta(days=7)
RETAIN_ON_RETRY = {"transfer_failed", "http_429", "http_500", "http_502", "http_503", "http_504"}
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
HIDDEN_PROPERTIES = {f"{WORD_NS}{tag}" for tag in ("vanish", "webHidden", "specVanish")}
HIDDEN_CONTAINERS = {f"{WORD_NS}{tag}" for tag in ("del", "moveFrom", "rPr", "pPr")}


def _email_spans(text):
    if "@" not in text:
        return
    # Scan each maximal local-part run once. Its first word character marks the
    # original word boundary, even when punctuation precedes it.
    for run in _EMAIL_LOCAL_RUN.finditer(text):
        if text.startswith("@", run.end()):
            first_word = _WORD_CHAR.search(text, run.start(), run.end())
            domain = _EMAIL_DOMAIN.match(text, run.end() + 1)
            if first_word and domain:
                yield first_word.start(), domain.end()


def contains_contact(text):
    """Apply the established contact screen to submitted inline text."""
    return bool(_PHONE.search(text) or next(_email_spans(text), None))


def contains_attachment_contact(text):
    return bool(_ATTACHMENT_PHONE.search(text) or next(_email_spans(text), None))


def mask_attachment_contacts(text):
    """Replace email and phone spans while preserving the surrounding body."""
    phones = ((*match.span(), PHONE_MASK) for match in _ATTACHMENT_PHONE.finditer(text))
    emails = ((*span, EMAIL_MASK) for span in _email_spans(text))
    spans = merge(emails, phones)
    first = next(spans, None)
    if first is None:
        return text
    pieces = []
    copied = 0
    start, end, label = first
    for next_start, next_end, next_label in spans:
        if next_start < end:
            end = max(end, next_end)
            # A phone-like sequence inside an email should have one email label.
            if next_label == EMAIL_MASK:
                label = EMAIL_MASK
            continue
        pieces.extend((text[copied:start], label))
        copied = end
        start, end, label = next_start, next_end, next_label
    pieces.extend((text[copied:start], label, text[end:]))
    return "".join(pieces)


def setup_attachment_cache(db):
    db.execute("PRAGMA secure_delete = ON")
    # Earlier checkpoints stored unscreened, per-format extraction. Discard that table,
    # including its bytes in freed SQLite pages, before the checkpoint can be uploaded.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'attachment_text'").fetchone():
        db.execute("DROP TABLE attachment_text")
    db.execute("""
        CREATE TABLE IF NOT EXISTS attachment_bodies (
            scope TEXT NOT NULL, comment_id TEXT NOT NULL, revision TEXT NOT NULL,
            slot INTEGER NOT NULL, source TEXT, status TEXT NOT NULL,
            body TEXT NOT NULL, etag TEXT, retry_at TEXT NOT NULL,
            PRIMARY KEY (scope, comment_id, revision, slot)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS attachment_cursor (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            scope TEXT NOT NULL, comment_id TEXT NOT NULL, slot INTEGER NOT NULL
        )
    """)

    if db.execute("PRAGMA user_version").fetchone()[0] < CONTACT_CACHE_VERSION:
        with db:
            # Previously screened bodies were never stored. Make them eligible for
            # download again and rescreen cached bodies for additional phone formats.
            db.execute("DELETE FROM attachment_bodies WHERE status = 'screened'")
            for rowid, body in db.execute(
                "SELECT rowid, body FROM attachment_bodies WHERE body != ''"
            ):
                masked = mask_attachment_contacts(body)[:MAX_TEXT_CHARS]
                if masked != body:
                    db.execute(
                        "UPDATE attachment_bodies SET body = ? WHERE rowid = ?", (masked, rowid)
                    )
            db.execute(f"PRAGMA user_version = {CONTACT_CACHE_VERSION}")


def _public_row(row):
    return row.get("withdrawn") in (None, False, 0, "false", "0")


def _attachment_groups(row):
    exported = row.get("attachments")
    groups = json.loads(exported) if isinstance(exported, str) and exported else exported
    for group in groups or ():
        attrs = group.get("attributes") or {}
        if not attrs.get("restrictReasonType"):
            variants = [
                (item, attrs.get("modifyDate") or attrs.get("lastModifiedDate"))
                for item in attrs.get("fileFormats") or ()
                if item.get("fileUrl")
            ]
            if variants:
                yield variants


def _mirror_url(row, source):
    return mirror_file(
        row["commentId"], source, docket=row.get("docketId") or "", agency=row.get("agencyId") or ""
    )


def _word_xml(archive, filename):
    entry = archive.getinfo(filename)
    if entry.file_size > MAX_WORD_XML_BYTES:
        raise ValueError("Oversized Word XML")
    return ElementTree.fromstring(archive.read(entry))


def _enables_hidden(element):
    return element.tag in HIDDEN_PROPERTIES and element.get(
        f"{WORD_NS}val", "true"
    ).lower() not in {"0", "false", "off"}


def _word_paragraphs(element):
    if element.tag in HIDDEN_CONTAINERS:
        return
    if element.tag == f"{WORD_NS}r" and any(
        _enables_hidden(prop) for prop in element.findall(f"{WORD_NS}rPr/*")
    ):
        return
    if element.tag == f"{WORD_NS}t" and element.text:
        yield element.text
    for child in element:
        yield from _word_paragraphs(child)
    if element.tag == f"{WORD_NS}p":
        yield "\n"


def _extract_docx(path):
    """Worker entry point. Write visible main-document text to the bounded pipe."""
    with zipfile.ZipFile(path) as archive:
        for filename in ("word/styles.xml", "word/stylesWithEffects.xml"):
            if filename in archive.namelist() and any(
                _enables_hidden(element) for element in _word_xml(archive, filename).iter()
            ):
                # Style inheritance and toggles can hide runs without a direct marker.
                return
        root = _word_xml(archive, "word/document.xml")
        # A paragraph-level marker can affect inherited run properties.
        if any(
            _enables_hidden(prop) for props in root.iter(f"{WORD_NS}pPr") for prop in props.iter()
        ):
            return
    for text in _word_paragraphs(root):
        sys.stdout.buffer.write(text.encode("utf-8"))


def _bounded_output(command, deadline):
    timeout = min(12, deadline - time.monotonic())
    if timeout <= 0:
        raise TimeoutError("Attachment extraction time exhausted")
    started = time.monotonic()
    with (
        subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child,
        ThreadPoolExecutor(max_workers=1) as reader,
    ):
        try:
            output = reader.submit(child.stdout.read, MAX_EXTRACT_BYTES + 1).result(timeout)
            if len(output) > MAX_EXTRACT_BYTES:
                return output[:MAX_EXTRACT_BYTES]
            code = child.wait(timeout=max(0, timeout - (time.monotonic() - started)))
            if code:
                raise subprocess.CalledProcessError(code, command)
            return output
        finally:
            if child.poll() is None:
                child.kill()


def _extract_text(path, deadline):
    suffix = path.suffix.lower()
    if suffix in {".txt", ".csv", ".tsv"}:
        with path.open("rb") as stream:
            data = stream.read(MAX_EXTRACT_BYTES)
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    else:
        command = {
            ".docx": [sys.executable, str(Path(__file__).resolve()), str(path)],
            ".pdf": ["pdftotext", "-enc", "UTF-8", "-nopgbrk", str(path), "-"],
            ".doc": ["antiword", "-m", "UTF-8.txt", str(path)],
            ".rtf": ["unrtf", "--text", "--nopict", str(path)],
        }.get(suffix)
        if command is None:
            return ""
        text = _bounded_output(command, deadline).decode("utf-8", errors="replace")
    return re.sub(r"[^\S\n]+", " ", text.replace("\x00", "")).strip()


def _mirror_is_stale(modified, last_modified):
    if not modified or not last_modified:
        return False
    try:
        source_time = datetime.fromisoformat(modified).astimezone(UTC).replace(microsecond=0)
        mirror_time = parsedate_to_datetime(last_modified).astimezone(UTC)
    except (ValueError, TypeError, OverflowError):
        return False  # A periodic recheck covers missing timestamp evidence.
    return mirror_time < source_time


def _fetch_variant(session, row, variant, modified, deadline, etag=None):
    url, filename = _mirror_url(row, variant["fileUrl"])
    expected = variant.get("size")
    if isinstance(expected, int) and expected > MAX_FILE_BYTES:
        return "too_large", "", None
    timeout = min(8, max(0.1, (deadline - time.monotonic()) / 2))
    headers = {"If-None-Match": etag} if etag else {}
    with (
        session.get(
            url, headers=headers, stream=True, timeout=(timeout, timeout), allow_redirects=False
        ) as response,
        tempfile.TemporaryDirectory() as scratch,
    ):
        if response.status_code == 304 and etag:
            return "not_modified", "", etag
        if response.status_code != 200:
            return f"http_{response.status_code}", "", None
        if _mirror_is_stale(modified, response.headers.get("Last-Modified")):
            return "mirror_stale", "", None
        path = Path(scratch) / filename
        count = 0
        with path.open("wb") as output:
            for chunk in response.iter_content(128 * 1024):
                if time.monotonic() >= deadline:
                    raise TimeoutError("Attachment collection time exhausted")
                count += len(chunk)
                if count > MAX_FILE_BYTES:
                    return "too_large", "", None
                output.write(chunk)
        if isinstance(expected, int) and expected != count:
            return "size_mismatch", "", None
        try:
            text = _extract_text(path, deadline)
        except (OSError, ValueError, LookupError, RuntimeError, subprocess.SubprocessError):
            return "extract_failed", "", None
    return ("saved", text, response.headers.get("ETag")) if text else ("no_text", "", None)


def _collect_slot(session, row, variants, deadline, previous):
    candidates = sorted(
        variants, key=lambda pair: not previous or pair[0]["fileUrl"] != previous[0]
    )
    outcome = ("no_text", None, "", None)
    for variant, modified in candidates:
        if time.monotonic() + 1 >= deadline:
            return "transfer_failed", None, "", None
        source = variant["fileUrl"]
        etag = (
            previous[3] if previous and previous[0] == source and previous[1] == "saved" else None
        )
        try:
            status, text, new_etag = _fetch_variant(session, row, variant, modified, deadline, etag)
        except (requests.RequestException, OSError, ValueError):
            status, text, new_etag = "transfer_failed", "", None
        if status == "not_modified":
            return "saved", source, previous[2], new_etag
        if status == "saved":
            return "saved", source, mask_attachment_contacts(text)[:MAX_TEXT_CHARS], new_etag
        if status in {"http_429", "http_503"}:
            return status, source, "", None
        # A transient error on any variant takes precedence over a definitive empty result.
        if outcome[0] in {"no_text", "too_large"}:
            outcome = status, source, "", None
    return outcome


def _attachment_jobs(db, scopes, now, deadline):
    if not scopes:
        return
    cursor = db.execute("SELECT scope, comment_id, slot FROM attachment_cursor").fetchone()
    if cursor is None:
        cursor = (scopes[0], "", -1)
    placeholders = ",".join("?" for _ in scopes)

    # Walk forward from the last attempt, then wrap once. Splitting at the
    # comment ID keeps each range ordered by the records primary key.
    for wrapped in (False, True):
        operator = "<=" if wrapped else ">="
        rows = db.execute(
            f"SELECT scope, id, revision, row FROM records WHERE scope IN ({placeholders}) "
            f"AND (scope, id) {operator} (?, ?) ORDER BY scope, id",
            (*scopes, *cursor[:2]),
        )
        for scope, key, revision, raw in rows:
            if time.monotonic() + 2 >= deadline:
                return
            row = json.loads(raw)
            if not _public_row(row) or contains_contact(str(row.get("comment") or "")):
                continue
            groups = list(_attachment_groups(row))
            if not groups:
                continue
            cache = {
                slot: (source, status, body, etag, retry_at)
                for slot, source, status, body, etag, retry_at in db.execute(
                    "SELECT slot, source, status, body, etag, retry_at FROM attachment_bodies "
                    "WHERE scope = ? AND comment_id = ? AND revision = ?",
                    (scope, key, revision),
                )
            }
            for slot, variants in enumerate(groups):
                if (scope, key) == cursor[:2] and (slot <= cursor[2]) != wrapped:
                    continue
                previous = cache.get(slot)
                if not previous or previous[4] <= now:
                    yield scope, key, revision, slot, row, variants, previous


def refresh_attachment_text(db, scopes, deadline):
    """Backfill one screened body per attachment under the checkpoint and time budgets."""
    with db:
        db.execute("""
            DELETE FROM attachment_bodies
            WHERE NOT EXISTS (
                SELECT 1 FROM records
                WHERE records.scope = attachment_bodies.scope
                AND records.id = attachment_bodies.comment_id
                AND records.revision = attachment_bodies.revision
            )
        """)

    used = db.execute(
        "SELECT COALESCE(SUM(length(CAST(body AS BLOB))), 0) FROM attachment_bodies"
    ).fetchone()[0]
    counts = Counter()
    now = datetime.now(UTC)
    with requests.Session() as session:
        session.headers["User-Agent"] = "regulations-public-comments Explorer/2.0"
        jobs = _attachment_jobs(db, scopes, now.isoformat(), deadline)
        for scope, key, revision, slot, row, variants, previous in jobs:
            if time.monotonic() + 2 >= deadline:
                break
            prior_size = len(previous[2].encode()) if previous else 0
            if used - prior_size >= MAX_CACHE_BYTES:
                continue
            status, source, body, etag = _collect_slot(session, row, variants, deadline, previous)
            if used - prior_size + len(body.encode()) > MAX_CACHE_BYTES:
                status, body, etag = "cache_full", "", None
            counts[status] += 1
            transient = status not in {"saved", "no_text", "too_large"}
            retry = (now + (RETRY_AFTER if transient else REVALIDATE_AFTER)).isoformat()
            if status in RETAIN_ON_RETRY and previous and previous[1] == "saved":
                source, status, body, etag = previous[:4]
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO attachment_bodies VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (scope, key, revision, slot, source, status, body, etag, retry),
                )
                db.execute(
                    "INSERT OR REPLACE INTO attachment_cursor VALUES (1, ?, ?, ?)",
                    (scope, key, slot),
                )
            used += len(body.encode()) - prior_size
            if counts["http_429"] or counts["http_503"]:
                break
    if counts:
        print(f"Mirror attachment outcomes: {dict(counts)}")


def rows_with_attachment_text(db, scope):
    """Adapt the checkpoint rows without overwriting the text as submitted."""
    saved = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'attachment_bodies'").fetchone():
        for key, revision, text in db.execute(
            "SELECT comment_id, revision, body FROM attachment_bodies "
            "WHERE scope = ? AND status = 'saved' ORDER BY slot",
            (scope,),
        ):
            if not contains_attachment_contact(text):
                saved.setdefault((key, revision), []).append(text)
    for key, revision, raw in db.execute(
        "SELECT id, revision, row FROM records WHERE scope = ? ORDER BY id", (scope,)
    ):
        row = json.loads(raw)
        inline = str(row.get("comment") or "").strip()
        row["hasInlineText"] = bool(inline)
        bodies = saved.get((key, revision))
        if bodies and _public_row(row) and not contains_contact(inline):
            row["comment"] = "\n\n".join([inline, *bodies] if inline else bodies)
            row["attachmentTextsIncluded"] = len(bodies)
        yield key, revision, row


if __name__ == "__main__":
    _extract_docx(Path(sys.argv[1]))

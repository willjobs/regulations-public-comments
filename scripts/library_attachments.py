"""Read the text of comment attachments from the public Mirrulations archive.

Each attachment is read from the text that the archive already extracted, when that is usable,
and otherwise from the file itself. Files are hostile input: they are limited in size, written
to a temporary directory, read by a separate process with time, memory and output limits, and
deleted at once. Images and scans have no text, since nothing runs OCR.

The text returned here is as extracted. `library_text` masks it before it is used.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import requests

from regulations_public_comments._mirrulations import MIRROR

try:
    import resource
except ImportError:  # Windows has no process limits of this kind.
    resource = None

# Cached results are reused until this changes.
EXTRACTION_VERSION = "attachment-text-1"
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TEXT_CHARS = 40_000
MAX_EXTRACT_BYTES = 4 * MAX_TEXT_CHARS
# Attachments of one comment beyond this many are not read.
MAX_SLOTS = 20
EXTRACT_SECONDS = 30
EXTRACT_MEMORY = 1024**3
DOWNLOAD_THREADS = 24
EXTRACT_JOBS = 2
# Downloads of one docket stop, and the docket fails, after this long.
COLLECT_SECONDS = 3600
# The share of attachments that may fail to download before a docket is rejected.
FAILURE_RATE = 0.01
FAILURES_ALLOWED = 3
TOOLS = ("pdftotext", "antiword", "unrtf")
# In the order they are tried: the cheapest and most faithful first.
EXTENSIONS = ("docx", "txt", "rtf", "pdf", "doc")
# The reasons an attachment has no text, the one worth reporting first.
REASONS = (
    "download_failed",
    "extract_failed",
    "too_large",
    "garbled",
    "no_text",
    "unsupported",
    "missing",
)

_RAW_NAME = re.compile(
    r"(?P<comment>[A-Z0-9_-]{1,80}?)_attachment_(?P<slot>\d{1,3})"
    r"(?: ?\((?P<copy>\d{1,3})\))?\.(?P<extension>[A-Za-z0-9]{1,5})"
)
_DERIVED_NAME = re.compile(
    r"(?P<tool>[A-Za-z0-9_.-]{1,30})/(?P<comment>[A-Z0-9_-]{1,80}?)_attachment_(?P<slot>\d{1,3})"
    r"(?: ?\((?P<copy>\d{1,3})\))?_extracted(?: ?\(\d{1,3}\))?\.txt"
)


def missing_tools():
    return [tool for tool in TOOLS if shutil.which(tool) is None]


def prefixes(comment_prefix):
    """The listings that hold the attachments of the docket with this comment prefix."""
    _, folder, docket, *_ = comment_prefix.split("/")
    return (
        f"raw-data/{folder}/{docket}/binary-{docket}/comments_attachments/",
        f"derived-data/{folder}/{docket}/mirrulations/extracted_txt/comments_extracted_text/",
    )


@dataclass(frozen=True)
class Source:
    key: str
    size: int
    etag: str
    derived: bool
    extension: str


def plan(comment_prefix, listing, rows):
    """For each comment and attachment number, the files that could give its text, best first.

    `rows` maps each comment ID to the attachment numbers that its record lists as public,
    or to None when the record does not say.
    """
    raw_prefix, derived_prefix = prefixes(comment_prefix)
    found = {}
    for key, size, etag, _ in listing:
        if key.startswith(raw_prefix):
            match = _RAW_NAME.fullmatch(key.removeprefix(raw_prefix))
            derived = False
        elif key.startswith(derived_prefix):
            match = _DERIVED_NAME.fullmatch(key.removeprefix(derived_prefix))
            derived = True
        else:
            continue
        if not match or match["comment"] not in rows:
            continue
        slot = int(match["slot"])
        allowed = rows[match["comment"]]
        if allowed is not None and slot not in allowed:
            continue
        extension = "txt" if derived else match["extension"].lower()
        order = (
            not derived,
            EXTENSIONS.index(extension) if extension in EXTENSIONS else len(EXTENSIONS),
            int(match["copy"] or 0),
            # pdfminer keeps words apart more reliably than pypdf does.
            derived and match["tool"] != "pdfminer",
            key,
        )
        source = Source(key, int(size) if size.isdigit() else 0, etag, derived, extension)
        found.setdefault((match["comment"], slot), []).append((order, source))
    slots = {
        key: tuple(source for _, source in sorted(found[key], key=lambda pair: pair[0]))
        for key in found
    }
    # An attachment that the record lists and the archive lacks still counts as unreadable.
    for comment, allowed in rows.items():
        for slot in allowed or ():
            slots.setdefault((comment, slot), ())
    counts = Counter()
    kept = {}
    for key in sorted(slots):
        counts[key[0]] += 1
        if counts[key[0]] <= MAX_SLOTS:
            kept[key] = slots[key]
    return kept


_CID = re.compile(r"\(cid:\d{1,6}\)")
# A ligature that some fonts give no character for, which is nearly always "ti".
_LIGATURE = re.compile(r"(?<=[A-Za-z])[\x07\x0e\x1b-\x1f](?=[a-z])")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f\ue000-\uf8ff\ufffd\u200b-\u200f\ufeff]")
_PAGE_NUMBER = re.compile(
    r"(?i)(?:page[ \t]*)?[-–—|]?[ \t]*(?:\d{1,4}|[ivxl]{1,6})[ \t]*[-–—|]?"
    r"(?:[ \t]*(?:of|/)[ \t]*\d{1,4})?|page[ \t]+\d{1,4}[ \t]+of[ \t]+\d{1,4}"
)
_ITEM = re.compile(r"(?:[•▪◦●*-][ \t]|\(?\d{1,3}[.)][ \t]|\(?[A-Za-z][.)][ \t])")
_ENDS = (".", "!", "?", ":", ";", '."', ".”", '?"', "?”")
# Lines at least this long are taken to be wrapped by the page width.
WRAPPED = 55
_LETTERS = re.compile(r"[^\W\d_]{2,}")
_COMMON = frozenset(
    "the of and to a in is for that it be this on are as with or not by we i you have from at "
    "our will would an they their has was el la de que en los las por para con una es".split()
)


def _without_repeats(lines):
    """Drop page numbers, and the later copies of running headers and footers."""
    keys = [re.sub(r"\d+", "#", line.casefold()) for line in lines]
    counts = Counter(keys)
    seen = set()
    for line, key in zip(lines, keys, strict=True):
        if line and _PAGE_NUMBER.fullmatch(line):
            continue
        if counts[key] >= 3 and 12 <= len(line) <= 160 and len(line.split()) >= 3:
            if key in seen:
                continue
            seen.add(key)
        yield line


def _reflow(lines):
    """Join the lines that the page width broke, keeping paragraphs, lists and headings."""
    result = []
    blank = False
    for line in lines:
        if not line:
            blank = True
            continue
        previous = result[-1] if result else ""
        continues = line[0].islower() or line[0] in ",;)"
        if (
            previous
            and not _ITEM.match(line)
            and (
                (continues and not previous.endswith(_ENDS))
                or (not blank and len(previous) >= WRAPPED and not previous.endswith(_ENDS))
                # A sentence that goes on to the next full line.
                or (not blank and len(previous) >= WRAPPED and len(line) >= WRAPPED)
            )
        ):
            if previous.endswith("-") and previous[-2:-1].islower() and line[0].islower():
                result[-1] = previous[:-1] + line
            else:
                result[-1] = f"{previous} {line}"
        else:
            if result and blank:
                result.append("")
            result.append(line)
        blank = False
    return "\n".join(result)


def usable(text):
    """Return "" for readable text, or why it is not."""
    words = _LETTERS.findall(text)
    if len(words) < 5 or sum(map(len, words)) < 20:
        return "no_text"
    visible = len(text) - sum(map(text.count, (" ", "\n")))
    if sum(map(str.isalpha, text)) < 0.6 * visible:
        return "garbled"
    tokens = text.split()
    # Letters set apart one by one, as some PDFs store them.
    if sum(len(token) == 1 and token.isalpha() for token in tokens) > 0.35 * len(tokens):
        return "garbled"
    # A wrong font map gives letters that spell none of the commonest words.
    if len(words) >= 40 and sum(word.casefold() in _COMMON for word in words) < 0.04 * len(words):
        return "garbled"
    # Words run together without spaces.
    if sum(map(len, words)) > 14 * len(words):
        return "garbled"
    return ""


# Letters set apart one by one, as in some letterheads. No screen could read an address so written.
_SPACED = re.compile(r"(?<!\S)(?:\S\s{1,3}){6,}\S(?!\S)")


def _restore_lines(text):
    """Break the lines of text that has none, at the runs of spaces that stood for them.

    The archive's pypdf text is stored this way: two spaces where a line ended and more between
    paragraphs.
    """
    if text.count("\n") > len(text) // 1000:
        return text
    gaps = re.findall(" +", text)
    # Some PDFs set every word apart, and there only the wider runs can be breaks.
    wide = sum(len(gap) > 1 for gap in gaps) > 0.5 * len(gaps)
    line, paragraph = (4, 6) if wide else (2, 4)
    text = re.sub(f" {{{paragraph},}}", "\n\n", text)
    return re.sub(f" {{{line},}}", "\n", text)


def clean_text(raw):
    """Return extracted text in readable form and why it is unusable, one of which is empty.

    Usable text that has lost its lines comes back with the reason "flat".
    """
    text = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n")
    text, unmapped = _CID.subn("", text)
    if unmapped > 20 and unmapped * 8 > 0.2 * len(raw):
        return "", "garbled"
    text = _LIGATURE.sub("ti", text)
    text = _CONTROL.sub(" ", unicodedata.normalize("NFKC", text))
    text = _SPACED.sub("\n", _restore_lines(text[:MAX_EXTRACT_BYTES]))
    flat = len(text) > 1500 and text.count("\n") <= len(text) // 1500
    lines = [" ".join(line.split()) for line in text.split("\n")]
    text = _reflow(_without_repeats(lines)).strip()
    if reason := usable(text):
        return "", reason
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS].rsplit(" ", 1)[0]
    return text, "flat" if flat else ""


def _limit(process):
    """Cap the memory, processor time and file sizes of a running extractor, on Linux."""
    if not hasattr(resource, "prlimit"):
        return
    try:
        for name, value in (
            (resource.RLIMIT_AS, EXTRACT_MEMORY),
            (resource.RLIMIT_CPU, EXTRACT_SECONDS),
            (resource.RLIMIT_FSIZE, 2 * MAX_FILE_BYTES),
            (resource.RLIMIT_CORE, 0),
        ):
            resource.prlimit(process.pid, name, (value, value))
    except (OSError, ValueError):  # It may already have finished.
        pass


def bounded_output(command, directory, seconds=EXTRACT_SECONDS, limit=MAX_EXTRACT_BYTES):
    """Run an extractor, keeping at most `limit` bytes of its output."""
    environment = {
        name: os.environ[name] for name in ("PATH", "SYSTEMROOT") if name in os.environ
    } | {"HOME": str(directory), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=directory,
        env=environment,
    )
    _limit(process)
    expired = threading.Event()

    def stop():
        expired.set()
        process.kill()

    timer = threading.Timer(seconds, stop)
    timer.start()
    try:
        output = process.stdout.read(limit + 1)
        if len(output) > limit:
            process.kill()
            process.wait()
            return output[:limit]
        code = process.wait()
        if expired.is_set() or code:
            raise subprocess.CalledProcessError(code, command[0])
        return output
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
        process.wait()
        process.stdout.close()


def extract_file(path, extension):
    """Return the text of a downloaded file. Plain text is read here, the rest elsewhere."""
    if extension == "txt":
        with path.open("rb") as stream:
            data = stream.read(MAX_EXTRACT_BYTES)
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16", errors="replace")
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("cp1252", errors="replace")
    worker = str(Path(__file__).with_name("library_docx.py"))
    command = {
        "docx": [sys.executable, "-I", worker, str(path)],
        "pdf": ["pdftotext", "-enc", "UTF-8", str(path), "-"],
        "doc": ["antiword", "-m", "UTF-8.txt", str(path)],
        "rtf": ["unrtf", "--text", "--nopict", "--quiet", str(path)],
    }[extension]
    text = bounded_output(command, path.parent).decode("utf-8", errors="replace")
    if extension == "rtf":
        text = re.sub(r"(?m)^(?:###.*|-{10,})$", "", text)
    return text


@dataclass
class Attachments:
    """The text of each comment's attachments, and what happened to every attachment."""

    # Comment ID to the text of each attachment that has some, in attachment order.
    texts: dict[str, list[str]] = field(default_factory=dict)
    found: int = 0
    derived: int = 0
    extracted: int = 0
    unreadable: Counter = field(default_factory=Counter)


class Collector:
    def __init__(self, mirror, *, cache=None, sleep=time.sleep, extract_jobs=EXTRACT_JOBS):
        self.mirror = mirror
        self.cache = cache / "attachments" if cache else None
        self.sleep = sleep
        self.extracting = threading.Semaphore(extract_jobs)
        if self.cache:
            self.cache.mkdir(parents=True, exist_ok=True)

    def _download(self, source, path):
        """Save one object, retrying, and return whether it arrived."""
        url = f"{MIRROR}/{quote(source.key, safe='/')}"
        for attempt in range(4):
            try:
                self.mirror.save(
                    url,
                    path,
                    MAX_EXTRACT_BYTES if source.derived else MAX_FILE_BYTES,
                    # The archive's own extracted text is only read as far as it is used.
                    truncate=source.derived,
                )
                return True
            except (requests.RequestException, OSError, ValueError):
                if attempt < 3:
                    self.sleep(2**attempt)
        return False

    def read(self, source):
        """Return the cleaned text of one file and, if it has none, why."""
        if not source.derived:
            if source.extension not in EXTENSIONS:
                return "", "unsupported"
            if source.size > MAX_FILE_BYTES:
                return "", "too_large"
        cached = None
        if self.cache:
            name = f"{EXTRACTION_VERSION}\n{source.key}\n{source.etag}"
            cached = self.cache / hashlib.sha256(name.encode()).hexdigest()
            try:
                saved = json.loads(cached.read_bytes())
                return saved["text"], saved["reason"]
            except (OSError, ValueError, KeyError, TypeError):
                pass
        with tempfile.TemporaryDirectory(prefix="attachment-") as directory:
            path = Path(directory) / f"file.{source.extension}"
            if not self._download(source, path):
                return "", "download_failed"
            try:
                if source.extension == "txt":
                    raw = extract_file(path, "txt")
                else:
                    with self.extracting:
                        raw = extract_file(path, source.extension)
            except (OSError, ValueError, LookupError, subprocess.SubprocessError):
                return "", "extract_failed"
        text, reason = clean_text(raw)
        if cached:
            # Unique for each thread, so that a partial file is never read.
            temporary = cached.with_suffix(f".{os.getpid()}-{threading.get_ident()}")
            temporary.write_text(json.dumps({"text": text, "reason": reason}), encoding="utf-8")
            temporary.replace(cached)
        return text, reason

    def slot(self, sources):
        """The first usable text among the files of one attachment."""
        reasons = {"missing"}
        fallback = None
        for source in sources:
            text, reason = self.read(source)
            if not text:
                reasons.add(reason)
            elif reason != "flat":
                return text, source.derived
            # Signatures and letterheads are found by their lines, so look for a copy that
            # still has them.
            elif fallback is None:
                fallback = text, source.derived
        return fallback or ("", next(reason for reason in REASONS if reason in reasons))


def collect(mirror, comment_prefix, listing, rows, *, cache=None, sleep=time.sleep, **options):
    """Read every public attachment of `rows`, a mapping of comment ID to attachment numbers."""
    slots = plan(comment_prefix, listing, rows)
    result = Attachments(found=len(slots))
    collector = Collector(mirror, cache=cache, sleep=sleep, **options)
    allowed = max(FAILURES_ALLOWED, int(len(slots) * FAILURE_RATE))
    deadline = time.monotonic() + COLLECT_SECONDS
    failed = []

    def read(item):
        key, sources = item
        if len(failed) > allowed or time.monotonic() >= deadline:
            return key, "", None
        text, outcome = collector.slot(sources)
        if outcome == "download_failed":
            failed.append(key)
        return key, text, outcome

    with ThreadPoolExecutor(DOWNLOAD_THREADS) as pool:
        outcomes = list(pool.map(read, slots.items()))
    if len(failed) > allowed:
        raise ValueError(f"Could not download {len(failed)} or more of {len(slots)} attachments")
    if time.monotonic() >= deadline:
        raise ValueError("Attachment time limit reached")
    for (comment, _), text, outcome in outcomes:
        if text:
            result.texts.setdefault(comment, []).append(text)
            result.derived += outcome
            result.extracted += not outcome
        else:
            result.unreadable[outcome] += 1
    return result

"""Read the public Mirrulations archive and resolve public file URLs to it."""

import hashlib
import re
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TypeVar
from urllib.parse import urlsplit
from xml.etree import ElementTree

import requests

MIRROR = "https://mirrulations.s3.amazonaws.com"
IDENTIFIER = re.compile(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*")
_FILENAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.[A-Za-z0-9]+")

ATTEMPTS = 4
MAX_LIST_BYTES = 2_000_000
MAX_COMMENT_BYTES = 2_000_000
MAX_KEYS = 500_000
UNREADABLE = (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, OSError)
Result = TypeVar("Result")
# Key, size, ETag and modification time.
Entry = tuple[str, str, str, str]


class Mirror:
    """Read the public archive over HTTPS with one session for each thread."""

    def __init__(self) -> None:
        self._local = threading.local()
        self._sessions: list[requests.Session] = []

    def __reduce__(self) -> tuple[type["Mirror"], tuple[()]]:
        # Sessions stay behind when the reader is passed to a worker process.
        return type(self), ()

    def _session(self) -> requests.Session:
        if not hasattr(self._local, "session"):
            self._local.session = requests.Session()
            self._sessions.append(self._local.session)
        session: requests.Session = self._local.session
        return session

    def close(self) -> None:
        """Release the connections of every thread. Later reads open new ones."""
        sessions, self._sessions = self._sessions, []
        self._local = threading.local()
        for session in sessions:
            session.close()

    def save(
        self, url: str, path: Path, limit: int, *, truncate: bool = False, seconds: float = 300
    ) -> None:
        """Stream one archive object to a file, refusing other hosts and redirects."""
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != urlsplit(MIRROR).netloc:
            raise ValueError("Not an archive address")
        deadline = time.monotonic() + seconds
        with self._session().get(
            url, timeout=(10, 30), stream=True, allow_redirects=False
        ) as response:
            if response.status_code != 200:
                raise ValueError(f"The archive answered {response.status_code}")
            left = limit
            with path.open("wb") as output:
                for chunk in response.iter_content(131072):
                    if len(chunk) > left:
                        if not truncate:
                            raise ValueError("Oversized archive response")
                        output.write(chunk[:left])
                        return
                    if time.monotonic() >= deadline:
                        raise ValueError("The download took too long")
                    output.write(chunk)
                    left -= len(chunk)

    def get(
        self, url: str, params: dict[str, str] | None = None, limit: int = MAX_COMMENT_BYTES
    ) -> bytes:
        with self._session().get(url, params=params, timeout=(10, 30), stream=True) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_content(65536):
                body += chunk
                if len(body) > limit:
                    raise ValueError("Oversized archive response")
            return bytes(body)


def with_retries(
    action: Callable[[], Result], sleep: Callable[[float], object] = time.sleep
) -> Result:
    for attempt in range(ATTEMPTS):
        try:
            return action()
        except UNREADABLE:
            if attempt == ATTEMPTS - 1:
                raise
            sleep(2**attempt)
    raise AssertionError("Archive retry loop exhausted")


def parse_listing(raw: bytes) -> tuple[list[Entry], str | None]:
    """Parse one S3 listing page, refusing document type declarations and entities."""
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError("Unexpected declaration in an archive listing")
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as error:
        raise ValueError("Malformed archive listing") from error
    space = root.tag.partition("}")[0] + "}" if root.tag.startswith("{") else ""
    if root.tag != f"{space}ListBucketResult":
        raise ValueError("Unexpected archive listing")
    keys = [
        (
            item.findtext(f"{space}Key", ""),
            item.findtext(f"{space}Size", ""),
            item.findtext(f"{space}ETag", ""),
            item.findtext(f"{space}LastModified", ""),
        )
        for item in root.findall(f"{space}Contents")
    ]
    token = None
    if root.findtext(f"{space}IsTruncated") == "true":
        token = root.findtext(f"{space}NextContinuationToken")
        if not token:
            raise ValueError("Truncated archive listing without a continuation token")
    return keys, token


def list_keys(
    mirror: Mirror,
    prefix: str,
    *,
    sleep: Callable[[float], object] = time.sleep,
    max_keys: int = MAX_KEYS,
) -> list[Entry]:
    keys: list[Entry] = []
    token: str | None = None
    seen: set[str] = set()
    while True:
        params = {"list-type": "2", "prefix": prefix}
        if token:
            params["continuation-token"] = token
        page, token = with_retries(
            lambda params=params: parse_listing(  # type: ignore[misc]
                mirror.get(f"{MIRROR}/", params, limit=MAX_LIST_BYTES)
            ),
            sleep,
        )
        keys += [item for item in page if item[0].startswith(prefix)]
        if len(keys) > max_keys:
            raise ValueError("Archive listing is larger than expected")
        if not token:
            return sorted(keys)
        if token in seen:
            raise ValueError("Archive listing repeats a continuation token")
        seen.add(token)


def list_comments(
    mirror: Mirror,
    prefix: str,
    *,
    sleep: Callable[[float], object] = time.sleep,
    max_keys: int = MAX_KEYS,
) -> list[Entry]:
    """The JSON files directly under a prefix."""
    return [
        item
        for item in list_keys(mirror, prefix, sleep=sleep, max_keys=max_keys)
        if item[0].endswith(".json") and "/" not in item[0].removeprefix(prefix)
    ]


def withdrawn(row: Mapping[str, object]) -> bool:
    return row.get("withdrawn") not in (None, False, 0, "false", "0")


def sample_order(comment_id: str) -> bytes:
    """Any prefix of this order is a random sample. The Explorer uses the same one."""
    return hashlib.sha256(comment_id.encode()).digest()


def agency_folder(docket: str) -> str:
    """The archive's folder for a docket, such as EPA for EPA_FRDOC_0001."""
    return re.split("[-_]", docket, maxsplit=1)[0]


def mirror_file(
    comment: str, source: str, *, docket: str = "", agency: str = ""
) -> tuple[str, str]:
    docket = docket or comment.rpartition("-")[0]
    agency = agency or agency_folder(docket)
    parsed = urlsplit(source)
    name = parsed.path.rsplit("/", 1)[-1]
    if (
        parsed.scheme != "https"
        or parsed.netloc != "downloads.regulations.gov"
        or not all(IDENTIFIER.fullmatch(value) for value in (comment, docket, agency))
        or not _FILENAME.fullmatch(name)
    ):
        raise ValueError("File URL or record IDs do not match the Mirrulations attachment layout")
    url = (
        f"{MIRROR}/raw-data/{agency}/{docket}/binary-{docket}/comments_attachments/{comment}_{name}"
    )
    return url, name

"""Resolve public Regulations.gov file URLs to the Mirrulations archive."""

import re
from urllib.parse import urlsplit

MIRROR = "https://mirrulations.s3.amazonaws.com"
_IDENTIFIER = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
_FILENAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.[A-Za-z0-9]+")


def mirror_file(
    comment: str, source: str, *, docket: str = "", agency: str = ""
) -> tuple[str, str]:
    docket = docket or comment.rpartition("-")[0]
    agency = agency or docket.partition("-")[0]
    parsed = urlsplit(source)
    name = parsed.path.rsplit("/", 1)[-1]
    if (
        parsed.scheme != "https"
        or parsed.netloc != "downloads.regulations.gov"
        or not all(_IDENTIFIER.fullmatch(value) for value in (comment, docket, agency))
        or not _FILENAME.fullmatch(name)
    ):
        raise ValueError("File URL or record IDs do not match the Mirrulations attachment layout")
    url = (
        f"{MIRROR}/raw-data/{agency}/{docket}/binary-{docket}/comments_attachments/{comment}_{name}"
    )
    return url, name

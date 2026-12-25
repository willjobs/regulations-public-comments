"""Write the visible main text of a Word file to standard output.

The file is hostile input, so `library_attachments` runs this as a separate, limited process.
It uses the standard library only, which keeps that process quick to start.
"""

import sys
import zipfile
from xml.etree import ElementTree

MAX_ENTRIES = 2000
MAX_XML_BYTES = 8 * 1024 * 1024
MAX_OUTPUT_BYTES = 160_000
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# A drawing is stored twice, the second time for older programs.
FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
HIDDEN = {f"{WORD_NS}{tag}" for tag in ("vanish", "specVanish")}
SKIPPED = {FALLBACK, *(f"{WORD_NS}{tag}" for tag in ("del", "moveFrom", "rPr", "pPr"))}


def _xml(archive, name):
    entry = archive.getinfo(name)
    if entry.file_size > MAX_XML_BYTES:
        raise ValueError("Oversized Word XML")
    raw = archive.read(entry)
    # Word writes neither, and entities are how XML is made to expand without bound.
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw or raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ValueError("Unexpected declaration in Word XML")
    return ElementTree.fromstring(raw)


def _on(element):
    return element.get(f"{WORD_NS}val", "true").lower() not in {"0", "false", "off"}


def _hidden(properties):
    return any(element.tag in HIDDEN and _on(element) for element in properties)


def _hidden_styles(archive):
    """Names of the styles that hide their text, including those based on such a style."""
    if "word/styles.xml" not in archive.namelist():
        return frozenset()
    styles = {}
    for style in _xml(archive, "word/styles.xml").iter(f"{WORD_NS}style"):
        based = style.find(f"{WORD_NS}basedOn")
        styles[style.get(f"{WORD_NS}styleId")] = (
            _hidden(style.findall(f"{WORD_NS}rPr/*")),
            None if based is None else based.get(f"{WORD_NS}val"),
        )
    hidden = set()
    for name in styles:
        current, seen = name, set()
        while current in styles and current not in seen:
            seen.add(current)
            if styles[current][0]:
                hidden.add(name)
                break
            current = styles[current][1]
    return frozenset(hidden)


def _uses(element, properties, styles):
    found = element.find(f"{WORD_NS}{properties}")
    if found is None:
        return False
    named = found.find(f"{WORD_NS}{properties[0]}Style")
    return _hidden(found) or (named is not None and named.get(f"{WORD_NS}val") in styles)


def _pieces(element, styles):
    """Yield the visible text in order, without recursion that a deep file could exhaust."""
    stack = [element]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            yield item
            continue
        if item.tag in SKIPPED:
            continue
        if item.tag == f"{WORD_NS}r" and _uses(item, "rPr", styles):
            continue
        if item.tag == f"{WORD_NS}p":
            if _uses(item, "pPr", styles):
                continue
            stack.append("\n\n")
        elif item.tag == f"{WORD_NS}t" and item.text:
            yield item.text
        elif item.tag in (f"{WORD_NS}br", f"{WORD_NS}cr"):
            yield "\n"
        elif item.tag == f"{WORD_NS}tab":
            yield " "
        stack.extend(reversed(item))


def extract(path, output):
    with zipfile.ZipFile(path) as archive:
        if len(archive.infolist()) > MAX_ENTRIES:
            raise ValueError("Too many entries")
        styles = _hidden_styles(archive)
        root = _xml(archive, "word/document.xml")
    written = 0
    for piece in _pieces(root, styles):
        data = piece.encode("utf-8", errors="replace")
        output.write(data[: MAX_OUTPUT_BYTES - written])
        written += len(data)
        if written >= MAX_OUTPUT_BYTES:
            break


if __name__ == "__main__":
    extract(sys.argv[1], sys.stdout.buffer)

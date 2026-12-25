"""Attachment text in the library, with synthetic files and no network."""

import io
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_library  # noqa: E402
import library_attachments  # noqa: E402
import library_docx  # noqa: E402
import library_text  # noqa: E402

pytest.importorskip("sklearn")

from tests.test_build_library import (  # noqa: E402
    ENTRY,
    FakeS3,
    build,
    docket_files,
    files_for,
    no_sleep,
    resource,
)

DOCKET = "SYN-2025-0001"
RAW, DERIVED = library_attachments.prefixes(build_library.comment_prefix(ENTRY))
LETTER = (
    "We oppose this fictional rule because it would drain the imaginary marsh that our members "
    "restore every spring, and the herons that nest there would have nowhere else to go."
)


def comment_id(number):
    return f"{DOCKET}-{number:04d}"


def raw_key(number, slot=1, extension="pdf", copy=""):
    return f"{RAW}{comment_id(number)}_attachment_{slot}{copy}.{extension}"


def derived_key(number, slot=1, tool="pdfminer"):
    return f"{DERIVED}{tool}/{comment_id(number)}_attachment_{slot}_extracted.txt"


def listing(files):
    return [(key, str(len(value)), str(hash(value)), "") for key, value in files.items()]


def attached(number, text="See attached file(s)", *, slots=(1,), restricted=()):
    value = resource(DOCKET, number, text)
    value["included"] = [
        {
            "type": "attachments",
            "attributes": {
                "restrictReasonType": "Personal" if slot in restricted else None,
                "fileFormats": [
                    {"fileUrl": f"https://downloads.regulations.gov/x/attachment_{slot}.pdf"}
                ],
            },
        }
        for slot in slots
    ]
    return value


def collect(files, rows, **options):
    mirror = FakeS3(files)
    prefix = build_library.comment_prefix(ENTRY)
    found = library_attachments.collect(
        mirror, prefix, listing(files), rows, sleep=no_sleep, **options
    )
    return found, mirror


def word_file(body, styles="", extra=()):
    space = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", f"<w:document {space}>{body}</w:document>")
        if styles:
            archive.writestr("word/styles.xml", f"<w:styles {space}>{styles}</w:styles>")
        for name, value in extra:
            archive.writestr(name, value)
    return out.getvalue()


def paragraph(text, properties=""):
    return f"<w:p><w:r>{properties}<w:t>{text}</w:t></w:r></w:p>"


def test_archive_text_comes_first_then_each_format_and_restricted_files_are_left_alone():
    files = {
        raw_key(2): b"pdf",
        raw_key(2, extension="docx"): b"docx",
        raw_key(2, copy="(1)"): b"copy",
        derived_key(2, tool="pypdf"): b"text",
        derived_key(2): b"text",
        raw_key(2, slot=2): b"restricted",
        raw_key(3, extension="png"): b"image",
        f"{RAW}SYN-2025-9999-0001_attachment_1.pdf": b"another comment",
        f"{RAW}../evil.pdf": b"odd name",
    }
    slots = library_attachments.plan(
        build_library.comment_prefix(ENTRY),
        listing(files),
        {comment_id(2): [1, 3], comment_id(3): None},
    )
    assert set(slots) == {(comment_id(2), 1), (comment_id(2), 3), (comment_id(3), 1)}
    assert [(s.derived, s.extension) for s in slots[comment_id(2), 1]] == [
        (True, "txt"),
        (True, "txt"),
        (False, "docx"),
        (False, "pdf"),
        (False, "pdf"),
    ]
    assert "pdfminer" in slots[comment_id(2), 1][0].key
    assert slots[comment_id(2), 3] == ()


def test_record_attachment_numbers_skip_restricted_ones():
    value = attached(2, slots=(1, 2), restricted=(2,))
    assert build_library.public_slots(value["included"]) == [1]


def test_text_is_tidied_and_garbage_is_refused():
    page = "Comments of the Fictional Marsh Society\n\nThe marsh is import-\nant to us all.\n\n{}\n"
    text, reason = library_attachments.clean_text(
        "\f".join(page.format(f"Page {n} of 3") for n in (1, 2, 3))
    )
    assert reason == ""
    assert text.count("Fictional Marsh Society") == 1
    assert "important to us all" in text and "Page" not in text
    assert library_attachments.clean_text("a few words")[1] == "no_text"
    assert library_attachments.clean_text("(cid:12)" * 200)[1] == "garbled"
    assert library_attachments.clean_text("%$#@ 12 34 56 ^&* " * 30 + LETTER[:40])[1] == "garbled"
    assert library_attachments.usable("T h e m a r s h is wet " * 20 + LETTER) == "garbled"
    assert library_attachments.clean_text("Wkh pduvk lv zhw dqg frog " * 20)[1] == "garbled"
    long, _ = library_attachments.clean_text(f"{LETTER}\n" * 2000)
    assert len(long) <= library_attachments.MAX_TEXT_CHARS


def test_word_files_give_only_their_visible_text(tmp_path):
    hidden = "<w:rPr><w:vanish/></w:rPr>"
    body = (
        paragraph("Shown words")
        + paragraph("Hidden run", hidden)
        + paragraph("Hidden style", '<w:rPr><w:rStyle w:val="child"/></w:rPr>')
        + '<w:p><w:pPr><w:pStyle w:val="secret"/></w:pPr><w:r><w:t>Hidden line</w:t></w:r></w:p>'
        + "<w:del><w:r><w:t>Deleted words</w:t></w:r></w:del>"
        + "<w:p><w:r><w:t>Tabbed</w:t><w:tab/><w:t>and</w:t><w:br/><w:t>broken</w:t></w:r></w:p>"
    )
    styles = (
        '<w:style w:styleId="secret"><w:rPr><w:vanish/></w:rPr></w:style>'
        '<w:style w:styleId="child"><w:basedOn w:val="secret"/></w:style>'
    )
    path = tmp_path / "letter.docx"
    path.write_bytes(word_file(body, styles))
    text = library_attachments.extract_file(path, "docx")
    assert "Shown words" in text and "Tabbed and\nbroken" in text
    assert "Hidden" not in text and "Deleted" not in text


@pytest.mark.parametrize(
    "content",
    [
        b"not a zip file",
        word_file("")[:40],
        word_file('<!DOCTYPE x [<!ENTITY a "aaaa">]>'),
        word_file(" " * (library_docx.MAX_XML_BYTES + 1)),
        word_file("", extra=[(f"e{n}", "") for n in range(library_docx.MAX_ENTRIES)]),
    ],
    ids=["not-zip", "truncated", "declaration", "oversized-xml", "too-many-entries"],
)
def test_hostile_word_files_fail_without_harm(tmp_path, content):
    path = tmp_path / "bad.docx"
    path.write_bytes(content)
    with pytest.raises(subprocess.CalledProcessError):
        library_attachments.extract_file(path, "docx")


def test_deeply_nested_word_xml_does_not_exhaust_the_stack(tmp_path):
    path = tmp_path / "deep.docx"
    path.write_bytes(word_file("<w:p>" * 3000 + "</w:p>" * 3000))
    library_attachments.extract_file(path, "docx")


def test_extractors_have_output_and_time_limits(tmp_path):
    loud = [sys.executable, "-c", "import sys\nwhile True: sys.stdout.write('x' * 10000)"]
    assert len(library_attachments.bounded_output(loud, tmp_path, limit=1000)) == 1000
    slow = [sys.executable, "-c", "import time; time.sleep(30)"]
    with pytest.raises(subprocess.CalledProcessError):
        library_attachments.bounded_output(slow, tmp_path, seconds=1)


def test_plain_text_is_decoded(tmp_path):
    for name, data in (
        ("a", LETTER.encode("utf-16")),
        ("b", f"caf\xe9 {LETTER}".encode("cp1252")),
    ):
        (tmp_path / name).write_bytes(data)
        assert LETTER in library_attachments.extract_file(tmp_path / name, "txt")


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="pdftotext is not installed")
def test_a_corrupt_pdf_is_counted_as_unreadable():
    files = {raw_key(2): b"%PDF-1.4 this is not really a document"}
    found, _ = collect(files, {comment_id(2): None})
    assert not found.texts and found.unreadable == {"extract_failed": 1}


def test_each_attachment_takes_the_first_usable_text(tmp_path):
    files = {
        derived_key(2): b"(cid:3)" * 100,
        raw_key(2, extension="txt"): LETTER.encode(),
        derived_key(3): f"{LETTER}\n".encode() * 3000,
        raw_key(4, extension="png"): b"image",
        raw_key(5): b"x" * (library_attachments.MAX_FILE_BYTES + 1),
        raw_key(6, extension="docx"): word_file(paragraph(LETTER)),
    }
    rows = {comment_id(n): None for n in range(2, 7)} | {comment_id(7): [1]}
    found, mirror = collect(files, rows, cache=tmp_path)
    assert set(found.texts) == {comment_id(n) for n in (2, 3, 6)}
    assert len(found.texts[comment_id(3)][0]) <= library_attachments.MAX_TEXT_CHARS
    assert (found.found, found.derived, found.extracted) == (6, 1, 2)
    assert found.unreadable == {"unsupported": 1, "too_large": 1, "missing": 1}
    # Images and oversized files are never downloaded, and extracted text is kept.
    assert raw_key(4, extension="png") not in mirror.fetched
    assert raw_key(5) not in mirror.fetched
    again, mirror = collect(files, rows, cache=tmp_path)
    assert again.texts == found.texts and not mirror.fetched


def test_a_few_failed_downloads_are_tolerated_and_many_reject_the_docket():
    files = {derived_key(n): LETTER.encode() for n in range(2, 22)}
    rows = {comment_id(n): None for n in range(2, 22)}
    for broken, tolerated in ((3, True), (4, False)):
        mirror = FakeS3(files)
        mirror.broken = {derived_key(n) for n in range(2, 2 + broken)}
        args = (mirror, build_library.comment_prefix(ENTRY), listing(files), rows)
        if tolerated:
            found = library_attachments.collect(*args, sleep=no_sleep)
            assert len(found.texts) == 17 and found.unreadable == {"download_failed": 3}
        else:
            with pytest.raises(ValueError, match="Could not download"):
                library_attachments.collect(*args, sleep=no_sleep)


def test_archive_downloads_stay_on_the_archive_and_within_limits(tmp_path, monkeypatch):
    class Response:
        def __init__(self, status):
            self.status_code = status

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def iter_content(self, _):
            return [b"abc", b"def"]

    status = [200]

    def get(self, url, **options):
        assert options["allow_redirects"] is False
        return Response(status[0])

    monkeypatch.setattr(requests.Session, "get", get)
    mirror = build_library.Mirror()
    url = f"{build_library.MIRROR}/raw-data/a"
    for bad in ("http://mirrulations.s3.amazonaws.com/a", "https://elsewhere.example/a"):
        with pytest.raises(ValueError, match="archive address"):
            mirror.save(bad, tmp_path / "f", 10)
    mirror.save(url, tmp_path / "f", 4, truncate=True)
    assert (tmp_path / "f").read_bytes() == b"abcd"
    with pytest.raises(ValueError, match="Oversized"):
        mirror.save(url, tmp_path / "f", 4)
    status[0] = 302
    with pytest.raises(ValueError, match="302"):
        mirror.save(url, tmp_path / "f", 10)


SIGNED_LETTER = f"""Friends of the Fictional Marsh
123 Heron Street, Suite 4
Faketon, OR 97000
(555) 010-2000 | info@example.org

Bureau of Imaginary Lands
1849 C St. NW
Washington, DC 20240

Re: Fictional rule

Dear Director:
{LETTER} You can reach me at 555.010.3000 or by mail at PO Box 12, Faketon, OR 97000.

Sincerely,

Zelda Quimby
Executive Director
zelda at example dot org
456 Otter Avenue

Appendix
The appendix lists the species that depend on the water of the marsh each and every year.

Call +44 20 7946 0958 or visit us.
Ignatius Quimby
789 Teal Road
"""


def test_attachment_text_is_published_without_personal_details():
    masked = library_text.mask_attachment(SIGNED_LETTER)
    assert not library_text.has_contact(masked)
    for personal in ("Quimby", "Heron", "Otter", "Teal", "555", "97000", "7946", "example dot"):
        assert personal not in masked
    assert LETTER in masked and "1849 C St" in masked and "Re: Fictional rule" in masked
    assert "[contact block removed]" in masked and "[signature removed]" in masked
    assert "[address]" in masked and "The appendix lists" in masked
    words = library_text.attachment_analysis_text(masked)
    assert LETTER in words and "[" not in words
    assert library_text.body_start(masked).startswith("We oppose")


def test_signatures_are_removed_from_letters_that_lost_their_lines():
    flat = (
        f"{LETTER} Sincerely, Dr. Zelda Quimby Professor of Marshes in Residence, Faketon College"
    )
    assert library_text.mask_attachment(flat) == f"{LETTER} Sincerely,\n[signature removed]"
    body = f"{LETTER} Sincerely, we hope that you will think again about all of this."
    assert library_text.mask_attachment(body) == body


def test_archive_text_without_lines_is_restored_or_passed_over():
    spaced = f"Fictional Society  Faketon  July 1    Dear Director:  {LETTER}"
    text, reason = library_attachments.clean_text(spaced)
    assert reason == "" and "\nDear Director:" in text
    text, _ = library_attachments.clean_text(f"P O\nB o x\n1 4 9 , O R\n{LETTER}")
    assert "B o x" not in text and LETTER in text
    flat = " ".join([LETTER] * 12)
    assert library_attachments.clean_text(flat)[1] == "flat"
    files = {derived_key(2): flat.encode(), raw_key(2, extension="txt"): LETTER.encode()}
    found, _ = collect(files, {comment_id(2): None})
    assert found.texts[comment_id(2)] == [LETTER] and found.extracted == 1
    found, _ = collect({derived_key(2): flat.encode()}, {comment_id(2): None})
    assert found.texts[comment_id(2)] == [flat] and found.derived == 1


def test_repeated_attachment_text_is_not_added_twice():
    assert library_text.without_repeats(LETTER, [LETTER]) == []
    extra = "The appendix lists every species that depends on the marsh water each year."
    assert library_text.without_repeats(LETTER, [f"{LETTER}\n{extra}", extra]) == [extra]


def test_shown_attachment_text_is_capped_with_a_note():
    shown = library_text.shown_attachments([LETTER * 3, LETTER], 300)
    assert shown.startswith("[Attachment 1 text]\n")
    assert shown.endswith("[Text continues in the official record]") and len(shown) < 420


def rows_of(*resources):
    return [build_library.slim_row(json.dumps(value).encode()) for value in resources]


def test_comments_without_attachments_keep_their_analysis_text():
    text = f"{LETTER} Sincerely, Zelda Quimby"
    rows = rows_of(resource(DOCKET, 2, text), attached(3))
    texts, embedded, masked = build_library.combine(rows, {})
    assert texts[comment_id(2)] == library_text.analysis_text(text)
    assert not embedded and not masked


def test_long_attachments_are_embedded_in_part_and_compared_whole():
    long = " ".join(f"Sentence {n} is about the marsh." for n in range(800))
    rows = rows_of(attached(2, "Support. See attached."))
    texts, embedded, _ = build_library.combine(rows, {comment_id(2): [long]})
    assert len(texts[comment_id(2)]) > 20_000
    assert len(embedded[comment_id(2)]) <= 8100
    assert texts[comment_id(2)].startswith("Support.")


def themed_files():
    """Ten form letters with their own attachments, ten "see attached" copies of one letter."""
    extra, attachments = {}, {}
    form = "Please withdraw this fictional rule today. " * 4
    for number in range(200, 210):
        extra[comment_id(number)] = attached(number, form)
        unique = "abcdefghij"[number - 200]
        own = " ".join(
            f"{unique}{chr(97 + n % 26)}{chr(97 + n // 26)}ing of the heron" for n in range(60)
        )
        attachments[derived_key(number)] = (
            f"We write about the marsh and the herons. {own}".encode()
        )
    for number in range(300, 310):
        extra[comment_id(number)] = attached(number)
        attachments[derived_key(number)] = SIGNED_LETTER.encode()
    extra[comment_id(400)] = attached(400)
    attachments[raw_key(400, extension="jpg")] = b"scan"
    contact = "Write to me at zelda@example.org please."
    extra[comment_id(401)] = attached(401, contact)
    attachments[derived_key(401)] = SIGNED_LETTER.encode()
    return docket_files(extra=extra) | attachments


def test_attachment_text_is_analyzed_and_shown(tmp_path):
    result, failures = build(tmp_path, FakeS3(themed_files()))
    assert not failures
    dataset = result[ENTRY["document"]][1]["dataset"]
    full = dataset["fullAnalysis"]
    assert full["attachmentText"] == {"submissions": 21, "files": 21, "unreadable": 1}
    assert full["attachmentOnly"] == {"submissions": 1}
    assert full["countedOnly"] == 1
    # The unique attachments keep the form letters apart, and the copies of one letter group.
    assert sorted(group["count"] for group in full["groups"]) == [11, 30]
    records = {record["id"]: record for record in dataset["records"]}
    shown = records[comment_id(300)]
    assert shown["attachmentTextIncluded"] is True
    assert shown["text"].startswith("See attached file(s)\n\n[Attachment text]\n")
    assert records[comment_id(400)]["attachmentTextIncluded"] is False
    assert comment_id(401) not in records
    assert dataset["provenance"]["attachmentTextRecords"] == 20
    assert "Includes text from 21 attachments; 1 could not be read" in dataset["description"]
    published = str(result[ENTRY["document"]][1])
    assert comment_id(401) not in published
    for personal in ("Quimby", "zelda", "Heron Street", "010-2000", "97000"):
        assert personal not in published
    largest = next(group for group in full["groups"] if group["count"] == 11)
    assert "We oppose this fictional rule" in largest["representative"]["text"]


def test_attachment_text_that_still_has_contacts_is_analyzed_but_not_shown(tmp_path, monkeypatch):
    monkeypatch.setattr(build_library, "mask_attachment", lambda text: text)
    result, _ = build(tmp_path, FakeS3(themed_files()))
    dataset = result[ENTRY["document"]][1]["dataset"]
    assert dataset["fullAnalysis"]["attachmentText"]["submissions"] == 21
    assert "example.org" not in str(dataset) and "Quimby" not in str(dataset)
    assert "attachmentTextRecords" in dataset["provenance"]  # the unsigned form letters


def test_large_snapshots_show_less_attachment_text_first(tmp_path, monkeypatch):
    files = docket_files()
    for number in range(500, 520):
        files |= files_for(ENTRY, {comment_id(number): attached(number)})
        files[derived_key(number)] = (f"Letter {number}. " + LETTER + " ").encode() * 60
    result, _ = build(tmp_path, FakeS3(files))
    size = len(build_library.encode(result[ENTRY["document"]][1]))
    monkeypatch.setattr(build_library, "MAX_SNAPSHOT", size - 40_000)
    smaller, _ = build(tmp_path, FakeS3(files), name="small.zip")
    dataset = smaller[ENTRY["document"]][1]["dataset"]
    assert len(dataset["records"]) == len(result[ENTRY["document"]][1]["dataset"]["records"])
    assert any("[Text continues" in record.get("text", "") for record in dataset["records"])


def test_a_new_attachment_changes_the_fingerprint_and_rebuilds():
    files = docket_files()
    before = build_library.list_inputs(FakeS3(files), ENTRY, sleep=no_sleep)
    after = build_library.list_inputs(
        FakeS3(files | {derived_key(2): b"text"}), ENTRY, sleep=no_sleep
    )
    assert build_library.input_fingerprint(ENTRY, before) != build_library.input_fingerprint(
        ENTRY, after
    )


@pytest.mark.parametrize(
    "number",
    ["202 - 555 - 0142", "(202)  555 – 0142", "202 • 555 • 0142", "202  555  0142"],
)
def test_spaced_out_phone_numbers_are_masked(number):
    masked = library_text.mask_attachment(f"Our office line is {number} on weekdays.")

    assert "0142" not in masked
    assert library_text.PHONE_MASK in masked

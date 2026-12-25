"""Screen comment text for email addresses and phone numbers before it is published."""

import re
from heapq import merge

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

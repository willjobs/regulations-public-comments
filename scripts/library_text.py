"""Prepare comment text for the library analysis without publishing contact details.

The analysis counts every comment. Comments with contact details or addresses are analyzed as
cleaned text but are never quoted, listed or linked.
"""

import html
import re
from collections import Counter

from explorer_attachments import (
    EMAIL_MASK,
    PHONE_MASK,
    contains_attachment_contact,
    contains_contact,
    mask_attachment_contacts,
)

from regulations_public_comments.analytics.duplicates import normalize_text

ADDRESS_MASK = "[address]"
# Every quantifier below is bounded, so each screen is linear in the length of the text.
_DIRECTION = r"(?:(?i:north|south|east|west|[ns]\.?[ \t]?[ew]\b\.?|[nsew]\b\.?)[ \t]{1,3})?"
# Words that follow a number in ordinary prose and in citations, never in a street name.
_NOT_STREET = (
    r"(?!(?i:percent|million|billion|thousand|acres?|miles?|years?|aums?|head|cattle|cows?|of|"
    r"the|and|or|in|to|for|cfr|usc|fr)\b)"
)
_STREET = (
    r"(?<![\w$§.,/-])\d{1,6}[A-Za-z]?,?[ \t]{1,3}"
    + _DIRECTION
    + r"(?:"
    + _NOT_STREET
    + r"(?:[A-Z][A-Za-z'’.-]{0,30}|\d{1,4}(?:st|nd|rd|th))[ \t]{1,3}){1,4}"
    r"(?i:street|st|avenue|ave|av|road|rd|drive|dr|lane|ln|court|ct|boulevard|blvd|way|circle|cir|"
    r"place|pl|trail|trl|terrace|parkway|pkwy|loop|highway|hwy)\b"
    # "2010 South Trail Fire" and the like name an event or a program, not a home.
    r"(?![ \t]{1,3}(?i:fire|act|project|system|program|plan|area|management|allotment)\b)"
)
# Addresses written without capitals need a suffix that is rarely an ordinary word.
_PLAIN_STREET = (
    r"(?<![\w$§.,/-])\d{2,6}[ \t]{1,3}"
    + _DIRECTION
    + _NOT_STREET
    + r"(?:[a-z'-]{2,30}|\d{1,4}(?:st|nd|rd|th))[ \t]{1,3}"
    r"(?:street|avenue|boulevard|drive|lane)(?=[ \t]{0,3}(?:[,.\n]|apt\b|$))"
)
_RURAL = (
    r"(?<![\w$§.,/-])(?!(?:19|20)\d\d\b)\d{3,6}[ \t]{1,3}(?:[NSEW]\.?[ \t]{1,3})?"
    r"(?i:county road|highway|hwy|state route|route)[ \t]{1,3}\d{1,5}\b"
)
_BOX = (
    r"(?i:\b(?:p\.?[ \t]?o\.?[ \t]?|post office[ \t])box[ \t]{1,3}\d"
    r"|\b(?:hc|rr)[ \t]{1,3}\d{1,4},?[ \t]{1,3}box[ \t]{1,3}\d)"
)
_STREET_ADDRESS = re.compile("|".join((_STREET, _PLAIN_STREET, _RURAL, _BOX)))
_STATE_NAMES = (
    "alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|"
    "hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|"
    "michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|"
    "new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|"
    "rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|"
    "west virginia|wisconsin|wyoming|district of columbia"
)
_CODES = (
    "AL|AK|AZ|AR|CA|CO|CT|DE|DC|D\\.C\\.|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|"
    "MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY"
)
# A state followed by a ZIP code. Abbreviations in lower or mixed case also need the comma.
_STATE_ZIP = re.compile(
    rf"(?:\b(?:{_CODES})|\b(?i:{_STATE_NAMES})|,[ \t]{{0,3}}(?i:{_CODES}))(?<!\w\w\w,)"
    r"(?!\w)[.,]?[ \t\n]{0,4}\d{5}(?:-\d{4})?(?![\w-]|,\d)"
)
# The published addresses of rulemaking agencies, which commenters copy into their letters.
_AGENCY_ADDRESS = re.compile(
    r"(?i)\b(?:1849 C St(?:reet|\.)?|1200 New Jersey Ave(?:nue|\.)?|4700 River (?:Road|Rd\.?)|"
    r"1400 Independence Ave(?:nue|\.)?|(?:1200|1300|1600) Pennsylvania Ave(?:nue|\.)?|"
    r"200 Constitution Ave(?:nue|\.)?)"
    r"|\b(?:Washington,?[ \t]{0,3}D\.?C\.?[ \t]{0,3}(?:20240|20250|20460|20500|20510|20515|20590)"
    r"|Riverdale,?[ \t]{0,3}(?:MD|Maryland)[ \t]{0,3}20737)(?:-\d{4})?"
)
# "name at domain dot com" and "name @ domain.com", which the shared screen does not read.
_HIDDEN_EMAIL = re.compile(
    r"(?i)(?<![\w.+-])[\w.+-]{1,64}(?:[ \t]{0,2}(?:\(at\)|\[at\])[ \t]{0,2}|[ \t]{1,2}at[ \t]{1,2})"
    r"[\w-]{1,63}(?:[ \t]{0,2}(?:\(dot\)|\[dot\])[ \t]{0,2}|[ \t]{1,2}dot[ \t]{1,2})"
    r"(?:com|net|org|edu|gov|us)\b"
    r"|(?<![\w.+-])[\w.+-]{1,64}(?:[ \t]{1,2}@[ \t]{0,2}|@[ \t]{1,2})[\w-]{1,63}\.(?:com|net|org|edu)\b"
)
_HIDDEN_EMAIL_HINT = re.compile(r"@|[Dd][Oo][Tt](?![A-Za-z])")
_DIGIT = re.compile(r"\d")
_FIVE_DIGITS = re.compile(r"\d{5}")
# Ten digits run together, shaped like a North American number.
_BARE_PHONE = re.compile(r"(?<![\w.,/#$-])1?[2-9]\d{2}[2-9]\d{6}(?![\w-]|[.,]\d)")
# A signature is only looked for this close to the end, which also keeps the rule linear.
SIGNATURE_WINDOW = 400
SIGNATURE_WORDS = 40
# Unmistakable prose. A candidate signature containing any of these words is body text.
_PROSE = frozenset(
    "a about all also am an and any are as at be because been but by can could do don't "
    "for from had has have he her his how i if in into is it its may me more must my no "
    "not of on or our out please protect save she should so stop than that the their them "
    "then there these they this those to too up us vote was we were what when which who "
    "why will with would you your".split()
)
# Several postal abbreviations are also ordinary words.
_STATES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV "
    "NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
_BREAK = re.compile(r"<\s*(?:br|/p|/div|/li|p|div|li)\b[^<>]{0,200}>", re.IGNORECASE)
_TAG = re.compile(r"</?[A-Za-z][^<>]{0,500}>")
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
_CLOSING = re.compile(
    r"(?<![^\s.!?,;:\"”)\]])"
    r"(?:(?i:sincerely(?: yours)?|respectfully(?: submitted| yours)?)(?=\s*[,.!\n]|\s+[A-Z])"
    r"|(?i:(?:best|kind|warm) regards|regards|thank you|thanks|cheers)(?=\s*(?:[,.!\n]|$)))"
)
_SIGN_OFF = re.compile(r"(?i:sincerely|respectfully)")
_MASKS = re.compile("|".join(map(re.escape, (EMAIL_MASK, PHONE_MASK, ADDRESS_MASK))))
# A mask, or a state name or abbreviation followed by a ZIP code.
_ANCHOR = re.compile(
    rf"{_MASKS.pattern}|(?:,\s*|\b)[A-Z][A-Za-z]{{1,20}}\.?[ \t]{{1,3}}\d{{5}}(?:-\d{{4}})?(?!\w)"
)
_ABBREVIATION = re.compile(
    r"(?:\b(?:[A-Z]|Mr|Mrs|Ms|Dr|St|Ave|Av|Rd|Ln|Ct|Blvd|Apt|Ste|Jr|Sr|Mt|Ft|Hwy|Pl|Cir|No)\.)$"
)
_BOUNDARY = re.compile(r"[.!?]+[\"”')\]]*|\n")
_TRAILING_ZIP = re.compile(r"\d{5}(?:-\d{4})?\s*\Z")
_DASH_NAME = re.compile(
    r"[.!?][ \t]{0,3}[-–—~]{1,2}[ \t]{0,3}[A-Z][a-z]{1,20}(?: [A-Z][A-Za-z.]{0,20}){0,3}\Z"
)
_STUB_WORD = re.compile(r"(?:attach|enclos)\w*", re.IGNORECASE)
_STANCE = frozenset(
    "against ban oppose opposed opposes opposing no not never protect reject stop support "
    "supports withdraw keep save".split()
)
PLACEHOLDER_WORDS = 25
# Shared wording needs this many members of a group, and at least this share of them.
SHARED_MEMBERS = 5
SHARED_SHARE = 0.5
SHARED_CHARACTERS = 40
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|(?<=[a-z][.!?])(?=[A-Z])|\n+")


def clean_markup(text):
    """Turn HTML remnants into plain text, keeping line breaks."""
    text = _TAG.sub(" ", _BREAK.sub("\n", text))
    text = html.unescape(text)
    text = _TAG.sub(" ", _BREAK.sub("\n", text))
    return text.replace("\xa0", " ")


def has_address(text):
    """Whether text holds a street address, post office box or state and ZIP code."""
    # Every form holds a number. Most comments do not, which spares the slower searches.
    if not _DIGIT.search(text):
        return False
    text = _AGENCY_ADDRESS.sub(" ; ", text.replace("\xa0", " "))
    if _STREET_ADDRESS.search(text):
        return True
    return bool(_FIVE_DIGITS.search(text) and _STATE_ZIP.search(text))


def has_contact(text):
    """Screen the submitted text and its readable form for contact details and addresses."""
    return any(
        contains_contact(value)
        or contains_attachment_contact(value)
        or (_HIDDEN_EMAIL_HINT.search(value) and _HIDDEN_EMAIL.search(value))
        or _BARE_PHONE.search(value)
        or has_address(value)
        for value in {text, clean_markup(text)}
    )


def has_signature(text):
    """Whether a comment appears to end with its writer's name or signature."""
    readable = mask_attachment_contacts(clean_markup(text)).rstrip()
    if strip_signature(readable) != readable:
        return True
    lines = [line.strip() for line in readable.split("\n") if line.strip()]
    if len(lines) > 1:
        words = _WORD.findall(lines[-1])
        if 0 < len(words) <= 5 and all(word[0].isupper() for word in words):
            return not lines[-1].endswith((".", "!", "?"))
    return bool(_DASH_NAME.search(readable[-80:]))


def _signature_like(segment, *, capitalized=False):
    words = _WORD.findall(_MASKS.sub(" ", segment))
    if len(words) > SIGNATURE_WORDS:
        return False
    run = 0
    for word in words:
        # A lone capital is an initial or a street direction, and a state code is a place.
        if (
            word.casefold() in _PROSE
            and not (len(word) == 1 and word.isupper())
            and word not in _STATES
        ):
            # "No. 4" and a closing salutation are not prose.
            return False
        lower = word[0].islower()
        if capitalized and lower:
            return False
        run = run + 1 if lower else 0
        if run >= 4:
            return False
    return True


def _address_block(tail):
    """A short tail with a contact detail that ends in a ZIP code cannot be followed by body."""
    return bool(
        _MASKS.search(tail)
        and _TRAILING_ZIP.search(tail)
        and len(_WORD.findall(_MASKS.sub(" ", tail))) <= SIGNATURE_WORDS
    )


def _closing_start(window):
    for match in _CLOSING.finditer(window):
        rest = window[match.end() :]
        explicit = _SIGN_OFF.search(window, match.start())
        # "Thank you." may precede "Sincerely," inside one signature.
        if _signature_like(_CLOSING.sub(" ", rest)) or (explicit and _address_block(rest)):
            return match.start()
    return None


def _anchor_start(window):
    anchor = _ANCHOR.search(window)
    while anchor:
        ends = [
            match.end()
            for match in _BOUNDARY.finditer(window, 0, anchor.start())
            if match[0] == "\n" or not _ABBREVIATION.search(window[: match.end()][-8:])
        ]
        if ends and (
            _signature_like(window[ends[-1] :])
            or (
                _address_block(window[ends[-1] :])
                and _MASKS.match(anchor[0])
                and _signature_like(window[ends[-1] : anchor.start()])
            )
        ):
            start = ends[-1]
            # Earlier lines of a block, such as a name or street, are capitalized.
            for previous in reversed(ends[:-1]):
                line = window[previous:start]
                if window[start - 1] != "\n" or not _signature_like(line, capitalized=True):
                    break
                start = previous
            return start
        anchor = _ANCHOR.search(window, anchor.end())
    return None


def strip_signature(text):
    """Remove a short trailing signature block from text whose contacts are masked.

    A signature starts at a closing such as "Sincerely," or at the sentence or line that
    holds a contact detail or a state and ZIP code. It must lie in the last
    SIGNATURE_WINDOW characters and contain no ordinary prose. Text that would be left
    empty is returned unchanged.
    """
    text = text.rstrip()
    offset = max(0, len(text) - SIGNATURE_WINDOW)
    window = text[offset:]
    starts = [
        start + offset
        for start in (_closing_start(window), _anchor_start(window))
        if start is not None
    ]
    if not starts:
        return text
    kept = text[: min(starts)].rstrip()
    return kept if _WORD.search(kept) else text


def _mask_addresses(text):
    """Mask street addresses and boxes, keeping those of the agencies."""
    agency = [match.span() for match in _AGENCY_ADDRESS.finditer(text)]

    def mask(match):
        kept = any(start <= match.start() < end for start, end in agency)
        return match[0] if kept else ADDRESS_MASK

    return _STREET_ADDRESS.sub(mask, text)


def analysis_text(text):
    """Return submitted text with markup, contacts, addresses and the signature removed."""
    masked = mask_attachment_contacts(clean_markup(text))
    masked = _mask_addresses(masked)
    body = _MASKS.sub(" ", strip_signature(masked))
    return "\n".join(line for part in body.split("\n") if (line := " ".join(part.split())))


def is_placeholder(text):
    """Whether a short comment only points to an attached file."""
    words = [word.casefold() for word in _WORD.findall(text)]
    return (
        len(words) <= PLACEHOLDER_WORDS
        and any(_STUB_WORD.fullmatch(word) for word in words)
        and not _STANCE.intersection(words)
    )


def shared_wording(texts):
    """Return the longest run of whole sentences that enough of the analysis texts contain.

    A run must appear in at least SHARED_MEMBERS texts and SHARED_SHARE of them, so it cannot
    identify one writer. Candidate runs come from the first three different texts. Returns
    None when no run of SHARED_CHARACTERS or more qualifies.
    """
    needed = max(SHARED_MEMBERS, -int(-len(texts) * SHARED_SHARE // 1))
    if len(texts) < needed:
        return None
    numbers, members, originals = {}, Counter(), {}
    for text in texts:
        sentences = [part.strip() for part in _SENTENCE_END.split(text) if part.strip()]
        key = tuple(numbers.setdefault(normalize_text(part), len(numbers)) for part in sentences)
        members[key] += 1
        originals.setdefault(key, sentences)

    def common(candidate, length):
        runs = {candidate[i : i + length] for i in range(len(candidate) - length + 1)}
        found = Counter()
        for key, count in members.items():
            for run in runs.intersection(key[i : i + length] for i in range(len(key) - length + 1)):
                found[run] += count
        return [
            i
            for i in range(len(candidate) - length + 1)
            if found[candidate[i : i + length]] >= needed
        ]

    best = ""
    for candidate in list(members)[:3]:
        # A shorter part of a common run is also common, so the longest length can be bisected.
        low, high, starts = 0, len(candidate), []
        while low < high:
            middle = (low + high + 1) // 2
            if found := common(candidate, middle):
                low, starts = middle, found
            else:
                high = middle - 1
        for start in starts:
            run = " ".join(originals[candidate][start : start + low])
            if len(run) > len(best):
                best = run
    if len(best) < SHARED_CHARACTERS or has_contact(best):
        return None
    return best

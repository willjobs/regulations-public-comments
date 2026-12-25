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


# What the library shows in place of a signature. The analysis never sees it.
SIGNATURE_MASK = "[signature removed]"
# Longer than the analysis rule's sign-offs, since titles and organizations follow names.
_DISPLAY_CLOSING = re.compile(
    r"(?i)(?<![\w'’])(?:sincerely(?: yours)?|respectfully(?: submitted| yours)?|"
    r"yours (?:truly|sincerely|faithfully)|(?:(?:best|kind|kindest|warm|warmest) )?regards|"
    r"best wishes|all the best|with (?:gratitude|respect|appreciation)|best(?=[ \t]*[,\n])|cheers|"
    r"(?:thank you|thanks)(?: (?:very|so) much)?(?: for [a-z ,'’]{1,80})?)"
    r"(?![\w'’])"
)
_FORMAL = re.compile(r"(?i)sincerely|respectfully|yours|regards")
_CONNECTORS = frozenset("of and for the at de del van von der den la le da di du y".split())
# Words of slogans, appeals and salutations, which are written in capitals but are not names.
_NOT_NAME = frozenset(
    "act again amen america bless dear defend end enough forever free god help honor land lands "
    "leave let listen listening madam maga make matter matters now oppose period please preserve "
    "president proposal protect public reading rule save secretary administrator commissioner "
    "shame sir stop support think time consideration water wild wildlife withdraw yes keep no "
    "vote reject ban do".split()
)
_ENTITY = re.compile(r"&(?:#\d{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});")
_STATE_END = re.compile(
    rf"(?P<comma>,)?[ \t\n]+(?:(?:{_CODES})|(?i:{_STATE_NAMES}))"
    r"(?P<zip>[ \t]+\d{5}(?:-\d{4})?)?(?P<stop>\.)?\Z"
)
_SHORT = re.compile(
    r"(?:\b(?:[A-Za-z]|Mr|Mrs|Ms|Dr|Prof|Rev|St|Mt|Ft|Jr|Sr|Ph\.D|M\.D|Inc|Co))\.\Z"
)
_SENTENCE = re.compile(r"[.!?…][\"”')\]]*[ \t]+")
_RECORD_ID = re.compile(r"\b[A-Z]{2,10}[-_]\S{0,40}\d{4}")
_STOPPED = (".", "!", "?", "…", '"', "”", ")")


def _replace_mapped(pattern, replacement, text, offsets):
    """Substitute in text, keeping the position in the original of every character."""
    parts, kept, end = [], [], 0
    for match in pattern.finditer(text):
        value = replacement(match)
        parts += (text[end : match.start()], value)
        kept += offsets[end : match.start()]
        kept += [offsets[match.start()]] * len(value)
        end = match.end()
    parts.append(text[end:])
    kept += offsets[end:]
    return "".join(parts), kept


def _readable(text):
    """The text as `clean_markup` reads it, with where each character came from."""
    offsets = list(range(len(text)))
    for pattern, replacement in (
        (_BREAK, lambda _: "\n"),
        (_TAG, lambda _: " "),
        (_ENTITY, lambda match: html.unescape(match[0])),
        (_BREAK, lambda _: "\n"),
        (_TAG, lambda _: " "),
    ):
        text, offsets = _replace_mapped(pattern, replacement, text, offsets)
    return text.replace("\xa0", " ").replace("\r", "\n"), offsets


def _name_like(text, *, lower=False):
    """Whether text could be only names, titles, organizations and places."""
    words = _WORD.findall(text)
    if not 0 < len(words) <= SIGNATURE_WORDS or "?" in text:
        return False
    if lower and len(words) <= 4 and all(word.islower() for word in words):
        return not any(word in _PROSE or word in _NOT_NAME for word in words)
    for index, word in enumerate(words):
        folded = word.casefold()
        if word in _STATES or word[0].isdigit() or (len(word) == 1 and word.isupper()):
            continue
        if folded in _CONNECTORS and 0 < index < len(words) - 1:
            continue
        if not word[0].isupper() or folded in _PROSE or folded in _NOT_NAME:
            return False
    return True


def _after_closing(window):
    """Where the name starts after the last closing that only a signature follows."""
    for match in reversed(list(_DISPLAY_CLOSING.finditer(window))):
        before = window[: match.start()].rstrip(" \t")
        formal = bool(_FORMAL.search(match[0]))
        # A closing starts a sentence or line, except that a formal one may follow a comma.
        if before and not before.endswith((*_STOPPED, "\n", ",", ";", ":", "-", "–", "—")):
            continue
        rest = window[match.end() :]
        tail = rest.lstrip(" \t\n,.!:;-–—~*_")
        separator = rest[: len(rest) - len(tail)]
        if not tail or not (separator.strip(" \t") or "\n" in separator):
            continue
        name = tail.rstrip(" \t\n,*_")
        own_line = "\n" in separator
        if not formal:
            # "Thank you, Secretary" and "Thank you. Wolves Matter." are not signatures.
            if not own_line and name.endswith((".", "!")) and not _SHORT.search(name):
                continue
            if len(name) <= 5 and name.isupper():
                continue
        # Closing words alone name nobody.
        if not _WORD.search(_DISPLAY_CLOSING.sub(" ", name)):
            continue
        if _name_like(name.rstrip("."), lower=formal):
            return len(window) - len(tail)
    return None


def _unsigned_start(window, whole):
    """Where an unannounced signature starts: a name and place, or a name on its own line."""
    end = len(window.rstrip(" \t\n,"))
    window = window[:end]
    if not window or window.isupper():
        return None
    breaks = [match.start() + 1 for match in re.finditer("\n", window)]
    start = breaks[-1] if breaks else 0
    for match in _SENTENCE.finditer(window, start):
        if not _SHORT.search(window[: match.start() + 1][-8:]):
            start = match.end()
    if not _name_like(window[start:].rstrip(".")):
        return None
    # Earlier lines of the block, such as a name or title, have no closing punctuation.
    if not window[:start].rstrip(" \t").endswith(_STOPPED):
        for previous in reversed([0, *breaks]):
            if previous >= start:
                continue
            line = window[previous:start].strip()
            if line and (
                line.endswith((".", "!", "?", ":")) or not _name_like(line) or line[0] in "-•*"
            ):
                break
            start = previous
    while start < end and window[start] in " \t\n":
        start += 1
    block, before = window[start:], window[:start].rstrip()
    if before and not before.endswith(_STOPPED):
        return None
    if not before and not whole:
        return None
    words = [word for word in _WORD.findall(block) if word.casefold() not in _CONNECTORS]
    lines = [line for line in block.split("\n") if line.strip()]
    if (place := _STATE_END.search(block)) and _WORD.search(block[: place.start()]):
        named = len(_WORD.findall(block[: place.start()]))
        if not place["comma"] and not place["zip"] and named < 3:
            return None
        # "Bend, Oregon." on its own may end a thought rather than sign a letter.
        if place["stop"] and len(lines) < 2 and named < 3:
            return None
        return start
    own_line = before and "\n" in window[len(before) : start]
    if (
        own_line
        and 2 <= len(words) <= 4
        and not block.endswith((".", "!"))
        and not _RECORD_ID.search(block)
    ):
        # A word that the comment also writes in lower case is unlikely to be a name.
        common = {word for word in _WORD.findall(before) if word.islower()}
        if not any(word.casefold() in common for word in words):
            return start
    return None


def hide_signature(text):
    """Return text as the library shows it, with a trailing signature replaced.

    Only the signature is cut, so the text before it is exactly as submitted. A closing such
    as "Sincerely," stays. Text in which no signature is recognized is returned unchanged.
    This works on one text at a time, such as inline text or the text of an attachment.
    """
    readable, offsets = _readable(text)
    readable = readable.rstrip()
    offset = max(0, len(readable) - SIGNATURE_WINDOW)
    window = readable[offset:]
    start = _after_closing(window)
    if start is None and (dash := _DASH_NAME.search(window.rstrip())):
        found = dash[0].lstrip(".!? \t-–—~")
        if _name_like(found.rstrip(".")):
            start = len(window.rstrip()) - len(found)
    if start is None:
        start = _unsigned_start(window, offset == 0)
    if start is None:
        return text
    end = offsets[offset + start]
    # Drop the tags and spaces that led up to the signature.
    while end:
        if text[end - 1].isspace():
            end -= 1
        elif text[end - 1] == ">" and _TAG.fullmatch(text, max(0, text.rfind("<", 0, end)), end):
            end = text.rfind("<", 0, end)
        elif text.endswith("&nbsp;", 0, end):
            end -= 6
        else:
            break
    return f"{text[:end]}\n{SIGNATURE_MASK}" if end else SIGNATURE_MASK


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


# What the library shows around the text of attachments. The web app knows these too.
LETTERHEAD_MASK = "[contact block removed]"
ID_MASK = "[ID number]"
ATTACHMENT_HEADING = "[Attachment text]"
CONTINUES_MASK = "[Text continues in the official record]"
_ATTACHMENT_MARKS = re.compile(
    "|".join(map(re.escape, (LETTERHEAD_MASK, SIGNATURE_MASK, ID_MASK, CONTINUES_MASK)))
)
_DASHES = re.compile(r"(?<=\d)[\u2010-\u2015\u2212](?=\d)")
_INTERNATIONAL_PHONE = re.compile(
    r"(?<![\w.])\+\d{1,3}[ .-]{0,2}(?:\(\d{1,4}\)|\d{1,4})(?:[ .-]{1,2}\d{2,8}){1,4}(?!\w)"
)
# PDF layouts often space out a phone number's separators, or use a dash or a bullet.
_SPACED_PHONE = re.compile(
    r"(?<![\w.,/$-])(?:\(\d{3}\)|\d{3})[ \t]{0,3}[-.\u2010-\u2015\u2022\u00b7 ][ \t]{0,3}"
    r"\d{3}[ \t]{0,3}[-.\u2010-\u2015\u2022\u00b7 ][ \t]{0,3}\d{4}(?![\w-]|[.,]\d)"
)
_LABELLED_PHONE = re.compile(
    r"(?i)(\b(?:phone|tel|telephone|fax|cell|mobile|direct|voice)\b[.:]?[ \t]{0,3})"
    r"\+?\(?\d[\d() .-]{5,18}\d(?!\w)"
)
_ID_NUMBER = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
# A state and ZIP code, with up to three words of the city before them.
_CITY_STATE_ZIP = re.compile(
    r"(?:(?<![\w.])(?:[A-Z][A-Za-z.'’-]{0,24}[ \t]){0,2}[A-Z][A-Za-z.'’-]{0,24},?[ \t\n]{1,3})?"
    rf"(?P<state_zip>{_STATE_ZIP.pattern})"
)
_UNIT = re.compile(
    r"(\[address\])(?:,?[ \t]{0,3}(?i:suite|ste\.?|apt\.?|unit|floor|room|#)"
    r"[ \t]{0,2}[\w-]{1,8}(?!\w))+"
)
_ADDRESS_RUN = re.compile(r"\[address\](?:[ \t,.;|•·–-]{0,8}\n?[ \t]{0,8}\[address\])+")
_WEBSITE = re.compile(r"(?i)\b(?:https?://|www\.)[^\s]{1,200}")
_HEADING_LINE = re.compile(r"(?i)\s*(?:re|subject|docket|rin|dear|to whom|attn|attention)\b")
_DATE_LINE = re.compile(
    r"(?im)^[ \t]*(?:(?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December)[ \t]{1,3}\d{1,2},?[ \t]{1,3}\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|"
    r"\d{1,2}[ \t](?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December)[ \t]\d{4})[ \t]*$"
)
_CLOSING_LINE = re.compile(
    r"(?i)(?:^|.{0,120}?[.!,][ \t]{0,3})(?:sincerely(?: yours)?|respectfully(?: submitted| yours)?|"
    r"yours (?:truly|sincerely|faithfully)|(?:(?:best|kind|warm) )?regards|with (?:gratitude|"
    r"respect|appreciation)|thank you|thanks)[ \t]{0,3}[,.!]?$"
)
_PRONOUNS = re.compile(r"(?i)\(?\b(?:she|he|they)(?:/(?:her|him|them|hers|his|theirs))+\b\)?")
_LAST_CLOSING = re.compile(
    r"(?i)\b(?:sincerely(?: yours)?|respectfully(?: submitted| yours)?|(?:best|kind|warm) regards|"
    r"regards),(?=\s)"
)
_TYPED_SIGNATURE = re.compile(r"(?m)^[ \t]{0,4}/s/.{0,80}$")
SIGNATURE_LINES = 12
# The words one line of a signature may hold, when several signers share it.
SIGNATURE_LINE_WORDS = 18
HEAD_LINES = 30


def _mask_places(text):
    """Mask city, state and ZIP code, keeping the addresses of the agencies."""
    agency = [match.span() for match in _AGENCY_ADDRESS.finditer(text)]

    def mask(match):
        # The words before the state may belong to an agency address that is not itself one.
        first, last = match.span("state_zip")
        kept = any(first < end and start < last for start, end in agency)
        return match[0] if kept else ADDRESS_MASK

    return _CITY_STATE_ZIP.sub(mask, text)


def _mask_details(text):
    text = _DASHES.sub("-", text)
    text = mask_attachment_contacts(text)
    text = _HIDDEN_EMAIL.sub(EMAIL_MASK, text)
    text = _BARE_PHONE.sub(PHONE_MASK, text)
    text = _SPACED_PHONE.sub(PHONE_MASK, text)
    text = _INTERNATIONAL_PHONE.sub(PHONE_MASK, text)
    text = _LABELLED_PHONE.sub(lambda match: match[1] + PHONE_MASK, text)
    text = _ID_NUMBER.sub(ID_MASK, text)
    text = _mask_places(_mask_addresses(text))
    return _ADDRESS_RUN.sub(ADDRESS_MASK, _UNIT.sub(r"\1", text))


def _is_prose(line):
    words = _WORD.findall(line)
    return len(words) >= 8 and sum(word.casefold() in _PROSE for word in words) >= 2


def _block_line(line, words=10):
    """Whether a line could belong to a letterhead or signature block."""
    bare = _ATTACHMENT_MARKS.sub(" ", _MASKS.sub(" ", _WEBSITE.sub(" ", line)))
    bare = _PRONOUNS.sub(" ", bare)
    found = _WORD.findall(bare)
    if len(found) > words or "?" in line or _HEADING_LINE.match(line):
        return False
    lower = sum(word[0].islower() and word.casefold() not in _CONNECTORS for word in found)
    return lower <= 2 and not any(
        word.casefold() in _PROSE and word.casefold() not in _CONNECTORS and word not in _STATES
        for word in found
    )


def _mask_letterhead(lines):
    """Replace the contact block that heads a letter, keeping its subject and salutation."""
    end = next(
        (
            index
            for index, line in enumerate(lines[:HEAD_LINES])
            if _is_prose(line) or line.lower().startswith("dear ")
        ),
        min(len(lines), HEAD_LINES),
    )
    contacts = [
        index
        for index in range(end)
        if _MASKS.search(lines[index]) and not _HEADING_LINE.match(lines[index])
    ]
    if not contacts:
        return lines
    first, last = contacts[0], contacts[-1]
    # The name and title above an address are part of the block.
    while first and lines[first - 1] and _block_line(lines[first - 1], 8):
        first -= 1
    while last + 1 < end and (_MASKS.search(lines[last + 1]) or _WEBSITE.search(lines[last + 1])):
        last += 1
    block = lines[first : last + 1]
    kept = [line for line in block if line and (_HEADING_LINE.match(line) or _is_prose(line))]
    return [*lines[:first], LETTERHEAD_MASK, *kept, *lines[last + 1 :]]


def _mask_signature_blocks(lines):
    """Replace the names that follow a closing anywhere, and a contact block at the end."""
    result, index = [], 0
    while index < len(lines):
        line = lines[index]
        result.append(line)
        index += 1
        if len(line) > 160 or not _CLOSING_LINE.match(line):
            continue
        end, named = index, 0
        while end < len(lines) and named < SIGNATURE_LINES:
            following = lines[end]
            if following:
                if not _block_line(following, SIGNATURE_LINE_WORDS) or (
                    following.endswith((".", "!")) and not _SHORT.search(following)
                ):
                    break
                named += 1
            end += 1
        if named:
            result.append(SIGNATURE_MASK)
            index = end
    # A block at the very end that holds a contact detail needs no closing.
    start, contact = len(result), False
    while start:
        line = result[start - 1]
        if line and not (_block_line(line) and not line.endswith(".")) and not _MASKS.search(line):
            break
        if _is_prose(line):
            break
        contact = contact or bool(_MASKS.search(line))
        start -= 1
    if contact and any(result[:start]):
        result[start:] = [SIGNATURE_MASK]
    return result


def _cut_last_signature(text):
    """Remove what follows the closing that ends a letter, when it is mostly names and titles.

    This catches letters whose lines were lost, where a signature cannot be told by its lines.
    """
    closings = list(_LAST_CLOSING.finditer(text, max(0, len(text) - SIGNATURE_WINDOW)))
    if not closings:
        return text
    end = closings[-1].end()
    bare = _ATTACHMENT_MARKS.sub(" ", _MASKS.sub(" ", _WEBSITE.sub(" ", text[end:])))
    words = _WORD.findall(_PRONOUNS.sub(" ", bare))
    capitals = sum(not word[0].islower() for word in words)
    if not words or len(words) > SIGNATURE_WORDS or "?" in bare or capitals < 0.7 * len(words):
        return text
    return f"{text[:end]}\n{SIGNATURE_MASK}"


def mask_attachment(text):
    """Return attachment text as the library may show it.

    Email addresses, phone and identity numbers, street addresses, post office boxes and city,
    state and ZIP code are masked, and the contact block of a letterhead and recognized
    signatures are removed. The rules miss some forms, and names elsewhere in the text stay.
    """
    lines = _mask_details(text).split("\n")
    lines = _mask_signature_blocks(_mask_letterhead(lines))
    masked = _TYPED_SIGNATURE.sub(SIGNATURE_MASK, "\n".join(lines)).strip()
    masked = _cut_last_signature(hide_signature(masked))
    return re.sub(r"\n{3,}", "\n\n", masked)


def attachment_analysis_text(masked):
    """The words of a masked attachment that are compared, grouped and modeled."""
    return analysis_text(_DATE_LINE.sub("", _ATTACHMENT_MARKS.sub(" ", masked)))


_SHINGLE = 5


def _shingles(text):
    words = [word.casefold() for word in _WORD.findall(text)]
    return {tuple(words[i : i + _SHINGLE]) for i in range(len(words) - _SHINGLE + 1)}


def without_repeats(inline, attachments):
    """Drop what an attachment repeats from the submitted text or an earlier attachment."""
    seen = _shingles(clean_markup(inline))
    kept = []
    for text in attachments:
        found = _shingles(text)
        if found and len(found & seen) >= 0.8 * len(found):
            continue
        if found & seen:
            lines = []
            for line in text.split("\n"):
                part = _shingles(line)
                if len(part) < 4 or len(part & seen) < 0.9 * len(part):
                    lines.append(line)
            text = "\n".join(lines).strip()
        if text:
            kept.append(text)
            seen |= found
    return kept


def shown_attachments(attachments, limit):
    """Join masked attachment texts for display within `limit` characters of them."""
    parts, left = [], limit
    for number, text in enumerate(attachments, 1):
        heading = ATTACHMENT_HEADING
        if len(attachments) > 1:
            heading = f"[Attachment {number} text]"
        if len(text) > left:
            cut = text[:left].rsplit(" ", 1)[0].rstrip() if left >= 200 else ""
            # A mask that was cut in two is left out.
            cut = re.sub(r"\[[^\]\n]{0,30}\Z", "", cut).rstrip()
            parts.append(f"{heading}\n{cut}\n{CONTINUES_MASK}" if cut else CONTINUES_MASK)
            break
        parts.append(f"{heading}\n{text}")
        left -= len(text)
    return "\n\n".join(parts)


def body_start(masked):
    """Attachment text without the headings of a letter, for quoting its substance."""
    lines = masked.split("\n")
    for index, line in enumerate(lines[:60]):
        if line.lower().startswith(("dear ", "to whom")) and index + 1 < len(lines):
            return "\n".join(lines[index + 1 :]).strip() or masked
    for index, line in enumerate(lines[:60]):
        if _is_prose(line) and not _HEADING_LINE.match(line):
            return "\n".join(lines[index:]).strip()
    return masked

"""Words that stand out in one collection against how often other dockets use them.

The idea is that of TF-IDF, with whole dockets as the background. The package includes the
typical share of comments that use each term, so one collection can be scored by itself.
"""

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from math import log

WORDS_VERSION = "standout-words-1"
WORD_LIMIT = 3
MIN_COMMENTS = 20
MIN_USES = 5
# A rarer term says little about the collection, and a more common one only names its subject.
MIN_SHARE, MAX_SHARE = 0.08, 0.6
MIN_LIFT = 2.5
SMOOTHING = 0.01
# Shorter words are mostly acronyms, and a text search for one matches parts of other words.
MIN_LETTERS = 4
# A phrase replaces a word when it accounts for at least this much of the word's use.
PHRASE_SHARE = 0.55
BASELINE_FLOOR = 0.005

_BREAK = re.compile(r"[^\w\s'’-]+|\s-+\s|--+")
_TOKEN = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")
_FILLER = frozenset(
    """a ability about above access across act action add address after again against ago agree all allow
    allowed almost already also although always am america american among an and another any anyone
    anything apply approve are area around as ask assistance at attached available away back bad based be
    because become been before being believe below best better between beyond big both bring but
    buy by call came can cannot can't case cause center certain chairman change clear come comment
    commenter commission common complete concerned condition consider continue could country create
    critical current currently cut date day dear decision department did didn't different director
    do docket document does doesn't doing done don't down due during each easy effect either
    else end enough ensure entire especially essential etc even ever every everyone everything
    example existing expand facility fact fail far federal feel few finalize find first follow following for
    force form found from full further future gave general get give given go going good government
    great group had happen hard has have having he help her here hers high him his hold hope how
    however i i'd i'll i'm i've idea if impact implement important in include including increase
    instead into is isn't issue it it's its itself just keep kind know known lack large last
    law least leave less let letter level life like likely limit line little live living long look
    lose lot made mail main major make making management many matter may maybe me mean meet member might
    more most mr mrs ms much must my myself name nation national nbsp near necessary need needed
    never new next no non none nor not nothing notice now number of off offer office often old on
    once one only open oppose option or order other others our out over own page part past people
    per person place plan please point position possible potential present prevent problem process
    program proposal propose proposed protect protection provide provided public put question quick
    quickly quite rather read real really reason receive recent regard regarding regulation
    regulations.gov regulatory related remain require required requirement respectfully result
    right rule same save say secretary section see seem serious set several shall she should show
    significant simple simply since sincerely situation small so some someone something specific
    stand start start state states status still stop strong strongly subject submit submitted such support
    supporter sure system take taken tell than thank that that's the their them themselves then
    there therefore these they they're thing think this those though thought through throughout
    time to today together too toward towards true try trying two under understand united unless
    until up upon urge us use used useful using usa various very via want was way we week well
    went were what when where whether which while who whole whom whose why will wish with within
    without won't work working world worse would write writing wrong year yes yet you your
    sir madam administrator commissioner http https www com org gov html amp quot apos hellip
    ndash mdash span email phone fax street avenue suite""".split()
)


@dataclass(frozen=True)
class StandoutWord:
    """A term, the text to search for to find it, and the number of comments that use it."""

    term: str
    query: str
    count: int


def _fold(word: str) -> str:
    """Join a plural that only adds an "s" to its singular."""
    if len(word) > 4 and word.endswith(("'s", "’s")):
        word = word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _surfaces(text: str) -> dict[str, str]:
    """Return each folded word and two-word phrase of one comment, as it was first written."""
    found: dict[str, str] = {}
    for part in _BREAK.split(text.lower()):
        words = _TOKEN.findall(part)
        folded = [_fold(word) for word in words]
        for term, word in zip(folded, words, strict=True):
            found.setdefault(term, word)
        for i in range(len(words) - 1):
            if folded[i] not in _FOLDED_FILLER and folded[i + 1] not in _FOLDED_FILLER:
                found.setdefault(f"{folded[i]} {folded[i + 1]}", f"{words[i]} {words[i + 1]}")
    return found


_FOLDED_FILLER = _FILLER | {_fold(word) for word in _FILLER}


def _related(word: str, other: str) -> bool:
    """Match forms of one word, such as "nurse" and "nursing", and parts of a compound."""
    shorter, longer = sorted((_joined(word), _joined(other)), key=len)
    if len(shorter) < MIN_LETTERS:
        return shorter == longer
    root = re.sub(r"(?:ing|ies|ive|ion|ed|er|or|e|y)$", "", shorter)
    prefix = min(max(MIN_LETTERS, len(root)), 6)
    return shorter[:prefix] == longer[:prefix] or (len(shorter) > 5 and shorter in longer)


def _joined(term: str) -> str:
    return re.sub(r"[\s'’-]", "", term)


@cache
def _baseline() -> Mapping[str, float]:
    path = files(__package__).joinpath("word_baseline.json")
    result: dict[str, float] = json.loads(path.read_text(encoding="utf-8"))["shares"]
    return result


def standout_words(
    distinct: Sequence[str],
    texts: Iterable[str],
    *,
    context: str = "",
    limit: int = WORD_LIMIT,
) -> tuple[StandoutWord, ...]:
    """Choose terms from the distinct messages, then count the comments that use each.

    Choosing from distinct messages keeps the wording of one repeated letter from filling the
    list. Words of `context`, such as the title, are skipped because a reader already sees them.
    """
    if len(distinct) < MIN_COMMENTS:
        return ()
    uses: Counter[str] = Counter()
    written: defaultdict[str, Counter[str]] = defaultdict(Counter)
    needed = max(MIN_USES, MIN_SHARE * len(distinct))
    documents = [_surfaces(text) for text in distinct]
    for document in documents:
        uses.update(document.keys())
    frequent = {term for term, count in uses.items() if count >= needed}
    for document in documents:
        for term in document.keys() & frequent:
            written[term][document[term]] += 1
    known = {_fold(word) for word in _TOKEN.findall(context.lower())} - _FOLDED_FILLER
    typical = _baseline()
    scores: dict[str, float] = {}
    for term in frequent:
        words = term.split()
        share = uses[term] / len(distinct)
        usual = typical.get(term, 0.0)
        if (
            share <= MAX_SHARE
            and share >= MIN_LIFT * usual
            and all(len(word) >= MIN_LETTERS for word in words)
            and not any(word in _FOLDED_FILLER for word in words)
            and not any(_related(word, other) for word in (*words, term) for other in known)
        ):
            scores[term] = share * log(share / (usual + SMOOTHING))
    for phrase in [term for term in scores if " " in term]:
        for word in phrase.split():
            if word in scores and uses[phrase] >= PHRASE_SHARE * uses[word]:
                scores[phrase] = max(scores[phrase], scores.pop(word))
    chosen: list[str] = []
    taken: list[str] = []
    for term in sorted(scores, key=lambda term: (-scores[term], term)):
        parts = term.split()
        if any(_related(word, other) for word in parts for other in taken):
            continue
        taken += parts
        chosen.append(term)
        if len(chosen) == limit:
            break
    if not chosen:
        return ()
    usual_forms = {
        term: min(written[term], key=lambda form: (-written[term][form], form)) for term in chosen
    }
    # The singular is part of both spellings, so searching for it finds either.
    queries = {
        term: term if written[term][term] >= 0.05 * uses[term] else usual_forms[term]
        for term in chosen
    }
    counts: Counter[str] = Counter()
    for text in texts:
        lowered = text.lower()
        if any(query.split()[0] in lowered for query in queries.values()):
            found = _surfaces(text)
            counts.update(term for term in chosen if term in found)
    result = [
        StandoutWord(
            usual_forms[term],
            queries[term],
            counts[term],
        )
        for term in chosen
    ]
    return tuple(sorted(result, key=lambda word: (-word.count, word.term)))


def word_shares(texts: Iterable[str]) -> dict[str, float]:
    """Return the share of differently opening comments that use each term."""
    uses: Counter[str] = Counter()
    seen: set[str] = set()
    for text in texts:
        opening = " ".join(text.lower().split())[:160]
        if opening and opening not in seen:
            seen.add(opening)
            uses.update(_surfaces(text).keys())
    return {term: count / len(seen) for term, count in uses.items() if count >= MIN_USES}


def combine_shares(dockets: Mapping[str, Sequence[Mapping[str, float]]]) -> dict[str, float]:
    """Average each term over dockets, leaving out the docket that uses it most.

    A docket's own subject then never counts as typical, even when it is in the background.
    """
    highest: defaultdict[str, list[float]] = defaultdict(list)
    for documents in dockets.values():
        for term in {term for shares in documents for term in shares}:
            highest[term].append(max(shares.get(term, 0.0) for shares in documents))
    result = {}
    for term, shares in highest.items():
        average = (sum(shares) - max(shares)) / max(1, len(dockets) - 1)
        if average >= BASELINE_FLOOR:
            result[term] = round(average, 4)
    return dict(sorted(result.items()))

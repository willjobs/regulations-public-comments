"""Name topics with phrases that their own comments use.

A few separate keywords rarely read as a subject, so a name is one or two phrases copied from the
comments, such as "duration of status". Where a topic is a form letter in many versions, no short
phrase sets it apart, and a sentence from the letter names it instead. Nothing here is written for
one docket, and no language model is involved.
"""

import html
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from functools import lru_cache
from importlib import import_module
from math import log

from .duplicates import normalize_text

TOPIC_NAMES_VERSION = "topic-names-1"
# A phrase is used by this many distinct messages, so that no name or town can become a label.
MIN_MESSAGES = 5
MIN_SHARE = 0.12
# A sentence names a form letter, so far more of the topic has to share it.
MIN_SENTENCE_SHARE = 0.3
MAX_WORDS = 5
NAME_PHRASES = 2
MIN_SENTENCE = 6
MAX_SENTENCE_CHARS = 96
# A second phrase must be worth at least this much of the first.
SECOND_PHRASE = 0.4
CUT_WEIGHT = 0.8
# Two or three words say more than one, while longer phrases are often fragments.
_LENGTH_WEIGHTS = {1: 0.55, 2: 1.1, 3: 1.25}
_LONG_WEIGHT = 1.2
FRAGMENT_SHARE = 0.6
FRAGMENT_WEIGHT = 0.25
NESTED_WEIGHT = 0.4
# One or two words that are always capitalised are often a person.
PROPER_WEIGHT = 0.5
# Sentences worth nearly as much as the best are chosen between by their subject.
CLOSE_SENTENCE = 0.85
_SMOOTHING = 0.02
_LINK = frozenset("a an and for in of on or the to with".split())
_EDGE = frozenset(
    """able according act actually additional additionally administration agencies agency ago allow allowed allows
    already amp appreciate ask asking asks attached based believe believes better bring bullet care
    case cause chance change changes citizen citizens come comes commenter comment comments commenting concern concerned
    concerning concerns consider consideration continue could create current currently day days dear
    department didn different directly do docket document does doesn doing don done effect ensure
    ensures especially essential even existing fact far federal feel file final finally following follow gets
    getting give given gives go goes going furthermore good government great happen happens hard having help helps
    high hold idea im impact impacts implement important include included includes including instead
    issue issues just keep know known lack large lead let letter like likely long look lot low made maintain
    make makes making mandate matter matters mean means million moreover move much nbsp need needed needs new
    number offer old one opportunity oppose opposed opposition order part past people percent person
    place play please point possible potential prevent provide provided provides proposal proposals
    propose proposed proposing protect protected protecting protections protection put question
    reasons read really reason receive recent recently reduce regard regarding regulation regulations
    regulatory related require required requirement requirements requires respectfully result results
    right role rule rulemaking rules said say saying says section secretary see seen sent set share
    should show similar simply sincerely small something state states stop strong strongly submit
    submitted submitting subject suggest support supporter supporting supports sure take taken takes
    taking tell thank thanks thing things think time times today true try trying two united unless
    urge urges use used uses using various view voter voters want wants way ways went work works working world would
    write writing written wrong year years yes""".split()
)
# scikit-learn's stop words include these, but they name subjects such as puppy mills.
_SUBJECTS = frozenset("bill computer cry fire interest mill system".split())
# A sentence that opens this way leans on the one before it, or says nothing about the subject.
_LEANING = re.compile(
    r"(?:they|them|it|its|this|that|these|those|he|she|his|her|and|but|or|so|if so|also|such|however|therefore|"
    r"additionally|furthermore|moreover|finally|thank|dear|sincerely|please|as an?|my name|"
    r"(?:i|we)(?: strongly| am| are)? (?:writing|write|oppose|support|urge|ask|request))(?![\w])",
    re.IGNORECASE,
)
LEANING_WEIGHT = 0.3
_NOUNS = frozenset("bed breed feed need seed shed speed watershed weed".split())
_BREAK = re.compile(r"[^\w\s'’&-]+|\s-+\s|--+|\n+|_+")
_PROPER = re.compile(r"[A-Z][a-z][^\s]*(?: [A-Z][a-z][^\s]*)*")
_TOKEN = re.compile(r"[^\W_]+(?:[-'’][^\W_]+)*")
_TAG = re.compile(r"<[^<>]{0,200}>")
_SENTENCE = re.compile(r"(?<=[.!?])[\s\"”’)]+|\n+")


def _clean(text: str) -> str:
    return _TAG.sub("\n", html.unescape(html.unescape(text)))


def _fold(word: str) -> str:
    word = re.sub(r"['’]s?$", "", word)
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    return word[:-1] if len(word) > 3 and re.search(r"[^su]s$", word) else word


@lru_cache(maxsize=65_536)
def _forms(word: str) -> tuple[str, str]:
    """Return a word in lower case and folded. Comments repeat a small vocabulary."""
    lower = normalize_text(word)
    return lower, _fold(lower)


def _words(part: str, stops: frozenset[str]) -> tuple[list[str], list[str], list[bool], list[bool]]:
    """Return the written and folded words, which may open or close a phrase, and which link one."""
    words = _TOKEN.findall(part)
    pairs = [_forms(word) for word in words]
    lower = [pair[0] for pair in pairs]
    folded = [pair[1] for pair in pairs]
    edge = [
        word not in stops
        and fold not in stops
        and len(fold) > 2
        and not word.endswith("ly")
        and not word[0].isdigit()
        # A docket number, such as FNA-2026-0661.
        and not re.search(r"\d{3}", word)
        for word, fold in zip(lower, folded, strict=True)
    ]
    return words, folded, edge, [word in _LINK for word in lower]


def _phrases(text: str, stops: frozenset[str], known: frozenset[str]) -> dict[str, tuple[str, str]]:
    """Map each folded phrase of one text to how it is written there and the words around it."""
    found: dict[str, tuple[str, str]] = {}
    for part in _BREAK.split(text):
        words, folded, edge, link = _words(part, stops)
        for start in range(len(words)):
            if not edge[start]:
                continue
            for end in range(start + 1, min(start + MAX_WORDS, len(words)) + 1):
                if not edge[end - 1]:
                    if link[end - 1]:
                        continue
                    break
                # "water to satisfy" and "dogs in licensed" stop before their noun.
                last = folded[end - 1]
                if end - start > 1 and (
                    folded[end - 2] == "to" or (last.endswith("ed") and last not in _NOUNS)
                ):
                    continue
                phrase = " ".join(folded[start:end])
                if phrase in found or all(
                    fold in known
                    for fold, joins in zip(folded[start:end], link[start:end])
                    if not joins
                ):
                    continue
                before = folded[start - 1] if start else ""
                after = folded[end] if end < len(folded) else ""
                found[phrase] = " ".join(words[start:end]), f"{before}|{after}"
    return found


def _sentences(text: str) -> dict[str, str]:
    """Map each folded sentence of one text to how it is written there."""
    found: dict[str, str] = {}
    for part in _SENTENCE.split(text):
        sentence = " ".join(part.split()).strip(' "“”*•-')
        words = _TOKEN.findall(sentence)
        # A line that stops without punctuation may be half of a wrapped sentence.
        if len(words) >= MIN_SENTENCE and sentence[0].isupper() and sentence[-1] in ".!":
            found.setdefault(" ".join(_forms(word)[0] for word in words[:60]), sentence)
    return found


def _clip(sentence: str) -> str:
    # The name is put in double quotation marks, so any inside it become single.
    sentence = re.sub(r"[“\"](?=\w)", "‘", sentence.rstrip(".!? "))
    sentence = re.sub(r"[”“\"]", "’", sentence)
    if len(sentence) <= MAX_SENTENCE_CHARS:
        return sentence
    return sentence[:MAX_SENTENCE_CHARS].rsplit(" ", 1)[0].rstrip(" ,;:-–—") + "…"


def _written(forms: Counter[str]) -> str:
    """Choose the usual spelling, leaving out capitals that only shouting or a heading gave it."""
    lower = [form for form in forms if form == form.lower()]
    if lower and sum(forms[form] for form in lower) >= 0.2 * forms.total():
        forms = Counter({form: forms[form] for form in lower})
    return min(forms, key=lambda form: (-forms[form], form))


class _Cluster:
    """The phrases and sentences that enough messages of one topic share."""

    def __init__(
        self,
        texts: Sequence[str],
        members: Sequence[int],
        stops: frozenset[str],
        known: frozenset[str],
    ) -> None:
        self.size = len(members)
        phrases: Counter[str] = Counter()
        sentences: Counter[str] = Counter()
        for index in members:
            phrases.update(_phrases(texts[index], stops, known).keys())
            sentences.update(_sentences(texts[index]).keys())
        least = max(MIN_MESSAGES, MIN_SHARE * self.size)
        self.phrases = {key: count for key, count in phrases.items() if count >= least}
        least = max(MIN_MESSAGES, MIN_SENTENCE_SHARE * self.size)
        self.sentences = {key: count for key, count in sentences.items() if count >= least}
        self.forms: dict[str, Counter[str]] = defaultdict(Counter)
        self.around: dict[str, Counter[str]] = defaultdict(Counter)

    def add(self, phrases: dict[str, tuple[str, str]], sentences: dict[str, str]) -> None:
        """Record how one of the topic's messages writes what it shares."""
        for key in phrases.keys() & self.phrases.keys():
            form, around = phrases[key]
            self.forms[key][form] += 1
            self.around[key][around] += 1
        for key in sentences.keys() & self.sentences.keys():
            self.forms[f"“{key}”"][_clip(sentences[key])] += 1

    def score(self, count: int, total: int, messages: int) -> float:
        here = count / self.size
        elsewhere = (total - count) / max(1, messages - self.size)
        return here * log((here + _SMOOTHING) / (elsewhere + _SMOOTHING))

    def rank_phrases(self, totals: Counter[str], messages: int) -> list[tuple[float, str]]:
        scores = {}
        for key, count in self.phrases.items():
            score = self.score(count, totals[key], messages)
            content = sum(word not in _LINK for word in key.split())
            score *= _LENGTH_WEIGHTS.get(content, _LONG_WEIGHT)
            around, same = self.around[key].most_common(1)[0]
            # The same words on both sides nearly every time mean a longer passage was cut.
            if same >= FRAGMENT_SHARE * count and around != "|":
                score *= FRAGMENT_WEIGHT
            if content < 3 and all(_PROPER.fullmatch(form) for form in self.forms[key]):
                score *= PROPER_WEIGHT
            if score > 0:
                scores[key] = score
        best = sorted(scores, key=lambda key: (-scores[key], key))[:300]
        for key in best:
            # "exchange visitors" says more than "exchange" when most uses are of the phrase.
            if any(
                key != other
                and f" {key} " in f" {other} "
                and self.phrases[other] >= FRAGMENT_SHARE * self.phrases[key]
                for other in best
            ):
                scores[key] *= NESTED_WEIGHT
        return sorted(((scores[key], key) for key in best), key=lambda item: (-item[0], item[1]))

    def rank_sentences(
        self, totals: Counter[str], messages: int, known: frozenset[str]
    ) -> list[tuple[float, str]]:
        """Order the shared sentences, with those on the docket's own subject first among equals."""
        scores = {}
        for key, count in self.sentences.items():
            score = self.score(count, totals[key], messages)
            form = _written(self.forms[f"“{key}”"])
            score *= CUT_WEIGHT if form.endswith("…") else 1
            score *= LEANING_WEIGHT if _LEANING.match(form) else 1
            scores[key] = score
        best = max(scores.values(), default=0)

        def order(key: str) -> tuple[bool, int, int, str]:
            subject = len({_fold(word) for word in key.split()} & known)
            return scores[key] < CLOSE_SENTENCE * best, -subject, len(key), key

        return [(scores[key], key) for key in sorted(scores, key=order)]


def name_topics(
    texts: Iterable[str], clusters: Sequence[Sequence[int]], *, context: str = ""
) -> list[str]:
    """Name each cluster of distinct messages, or give "" when no phrase sets it apart.

    `context` is the title of the docket. A phrase made only of its words says nothing new.
    """
    cleaned = [_clean(text) for text in texts]
    stops = (
        frozenset(import_module("sklearn.feature_extraction.text").ENGLISH_STOP_WORDS) - _SUBJECTS
    ) | _EDGE
    known = frozenset(_fold(normalize_text(word)) for word in _TOKEN.findall(context))
    groups = [_Cluster(cleaned, members, stops, known) for members in clusters]
    # Counting only what a cluster may use keeps the memory of a large docket small.
    phrases = frozenset(key for group in groups for key in group.phrases)
    sentences = frozenset(key for group in groups for key in group.sentences)
    phrase_totals: Counter[str] = Counter()
    sentence_totals: Counter[str] = Counter()
    owners = {index: group for group, members in zip(groups, clusters) for index in members}
    for index, text in enumerate(cleaned):
        found, said = _phrases(text, stops, known), _sentences(text)
        phrase_totals.update(found.keys() & phrases)
        sentence_totals.update(said.keys() & sentences)
        if index in owners:
            owners[index].add(found, said)
    names = []
    taken: set[str] = set()
    for group in groups:
        ranked = [
            item for item in group.rank_phrases(phrase_totals, len(cleaned)) if item[1] not in taken
        ]
        quotes = [
            item
            for item in group.rank_sentences(sentence_totals, len(cleaned), known)
            if item[1] not in taken
        ]
        if quotes and quotes[0][0] > 0 and (not ranked or quotes[0][0] >= ranked[0][0]):
            key = quotes[0][1]
            taken.add(key)
            names.append(f"“{_written(group.forms[f'“{key}”'])}”")
            continue
        chosen: list[str] = []
        used: set[str] = set()
        for score, key in ranked:
            content = {word for word in key.split() if word not in _LINK}
            if score < SECOND_PHRASE * ranked[0][0] or len(chosen) == NAME_PHRASES:
                break
            # A single word after a phrase adds little to it.
            if not content & used and (len(content) > 1 or not chosen):
                chosen.append(key)
                used |= content
        # One word alone may be a surname or a state, and says less than the topic's keywords.
        if len(chosen) == 1 and " " not in chosen[0]:
            chosen = []
        taken.update(chosen)
        forms = [_written(group.forms[key]) for key in chosen]
        names.append(" · ".join(form[0].upper() + form[1:] for form in forms))
    return names

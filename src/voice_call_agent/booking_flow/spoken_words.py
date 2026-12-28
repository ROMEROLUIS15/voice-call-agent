"""A transcript as words the code can read: lowercase without accents, the numbers said in it
in digits, a clock time as one word, and where punctuation parted two words."""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from voice_call_agent.conversation_content.content_loader import ConversationContent

_PIECE = re.compile(r"\d{1,2}:\d{2}|\d+|[^\W\d_]+(?:'[^\W\d_]+)?|[,.;:!?¿¡…]")
_MERIDIEM = re.compile(r"\b([ap])\.\s?m\b\.?")
_CLOCK = re.compile(r"(?<!\d)(\d{1,2})[.h](\d{2})(?!\d)")


@dataclass(frozen=True)
class Word:
    text: str
    value: int | None = None
    """The number it says, in digits or words."""
    after_break: bool = False
    """Punctuation parts it from the word before."""
    ordinal: bool = False


def plain(text: str) -> list[str]:
    """The words and punctuation of `text`, lowercase and without accents."""
    letters = text.casefold().replace("\u2019", "'")
    if not letters.isascii():
        unaccented = unicodedata.normalize("NFD", letters)
        letters = "".join(char for char in unaccented if not unicodedata.combining(char))
    letters = re.sub(r"'s\b", "", _MERIDIEM.sub(r"\1m", letters))  # "Next week's" is next week.
    return _PIECE.findall(_CLOCK.sub(r"\1:\2", letters))


def words_of(text: str, spoken: Sequence[ConversationContent]) -> list[Word]:
    """`text` word by word, a number said in words ("treinta y uno", "twenty-first") as one."""
    numbers, ordinals, suffixes, longest, starts = _vocabulary(tuple(map(_number_words, spoken)))
    pieces, words, parted, at = plain(text), list[Word](), False, 0
    while at < len(pieces):
        if not pieces[at][0].isalnum():
            parted, at = True, at + 1
            continue
        size, value = 1, int(pieces[at]) if pieces[at].isdigit() else None
        tried = min(longest, len(pieces) - at) if pieces[at] in starts else 0
        for length in range(tried, 0, -1):
            found = numbers.get(tuple(pieces[at : at + length]))
            if found is not None:
                size, value = length, found
                break
        said = " ".join(pieces[at : at + size])
        ordinal = tuple(pieces[at : at + size]) in ordinals
        if value is not None and at + size < len(pieces) and pieces[at + size] in suffixes:
            size, ordinal = size + 1, True
        words.append(Word(said, value, parted, ordinal))
        parted, at = False, at + size
    return words


_NumberWords = tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], str]
"""One locale's cardinals, days of the month, ordinal suffixes and first of the month."""


def _number_words(content: ConversationContent) -> _NumberWords:
    moments, briefing = content.spoken_moments, content.booking_briefing
    return (
        tuple(moments.numbers),
        tuple(moments.day_numbers),
        tuple(moments.ordinal_suffixes),
        briefing.first_of_month,
    )


@lru_cache  # Content only, never the caller's words: built once per set of locales.
def _vocabulary(
    spoken: tuple[_NumberWords, ...],
) -> tuple[
    dict[tuple[str, ...], int], frozenset[tuple[str, ...]], frozenset[str], int, frozenset[str]
]:
    """Each number's words, those that are ordinals, the suffixes, the longest number and the
    words a number starts with."""
    numbers: dict[tuple[str, ...], int] = {}
    cardinals: set[tuple[str, ...]] = set()
    ordinals: set[tuple[str, ...]] = set()
    suffixes: set[str] = set()
    for said_numbers, day_numbers, ordinal_suffixes, first_of_month in spoken:
        suffixes |= set(ordinal_suffixes)
        for value, name in enumerate(said_numbers):
            cardinals.add(tuple(plain(name)))
            numbers[tuple(plain(name))] = value
        for value, name in [*enumerate(day_numbers), (1, first_of_month)]:
            if name:
                ordinals.add(tuple(plain(name)))
                numbers[tuple(plain(name))] = value
    longest = max(map(len, numbers), default=1)
    starts = frozenset(words[0] for words in numbers)
    return numbers, frozenset(ordinals - cardinals), frozenset(suffixes), longest, starts


@lru_cache(maxsize=512)  # Phrases of the content and service names, never the caller's words.
def _by_first_word(phrases: tuple[str, ...]) -> dict[str, list[list[str]]]:
    """The phrases as words, under their first one, the longest first."""
    found: dict[str, list[list[str]]] = {}
    for phrase in phrases:
        words = [word.text for word in words_of(phrase, ())]
        if words:
            found.setdefault(words[0], []).append(words)
    for listed in found.values():
        listed.sort(key=len, reverse=True)
    return found


def spans(words: Sequence[Word], phrases: Iterable[str]) -> list[tuple[int, int]]:
    """Where any of the phrases is said, as `(start, end)`, the longest first at each word."""
    texts = [word.text for word in words]
    wanted = _by_first_word(tuple(phrases))
    found: list[tuple[int, int]] = []
    at = 0
    while at < len(texts):
        candidates = wanted.get(texts[at], ())
        size = next((len(p) for p in candidates if texts[at : at + len(p)] == p), 0)
        if size:
            found.append((at, at + size))
        at += size or 1
    return found

"""Which of the offered times the caller's words choose without saying it in full: a yes to the
only one, its place, the part of the day or the hour alone (ADR 0019). Only when exactly one
offered time fits."""

from collections.abc import Sequence
from datetime import time

from voice_call_agent.booking_flow.day_mentions import Vocabulary
from voice_call_agent.booking_flow.said_time import times_said
from voice_call_agent.booking_flow.spoken_words import Word, spans, words_of
from voice_call_agent.conversation_content.booking_briefing_content import TimeWords

_PLACES = (("earliest", 0), ("second", 1), ("third", 2), ("latest", -1), ("middle", 1))
_NOON = time(12)


def picked_time(text: str, vocabulary: Vocabulary, starts: Sequence[time]) -> time | None:
    """The offered time chosen by words that say no time."""
    words = words_of(text, vocabulary.spoken)
    said = [content.booking_briefing.time_words for content in vocabulary.spoken]
    if spans(words, vocabulary.words["negation"]):
        return None
    if len(starts) == 1 and _agrees(words, said):
        return starts[0]
    fits = set(starts)
    chosen = False
    for name, place in _PLACES:
        if _says(words, said, name):
            chosen = True
            reachable = -1 <= place < len(starts) and (name != "middle" or len(starts) == 3)
            if name == "latest" and len(starts) == 1:  # "Yes, but later": not the only one.
                reachable = False
            fits &= {starts[place]} if reachable else set()
    for name, afternoon in (("part_am", False), ("part_pm", True)):
        if _says(words, said, name):
            chosen = True
            fits &= {start for start in starts if (start >= _NOON) is afternoon}
    if len(starts) == 1 and _says(words, said, "that_one"):
        chosen = True
    return fits.pop() if chosen and len(fits) == 1 else None


def hour_alone(text: str, vocabulary: Vocabulary, starts: Sequence[time]) -> time | None:
    """The one offered time of the hour said without minutes ("la de las tres", at 15:30)."""
    said = [one for one in times_said(text, vocabulary) if one.times and not one.negated]
    if not said:
        return _the_number(words_of(text, vocabulary.spoken), vocabulary, starts)
    if len(said) != 1 or any(moment.minute for moment in said[0].times):
        return None
    hours = {moment.hour for moment in said[0].times}
    fits = [start for start in starts if start.hour in hours]
    return fits[0] if len(fits) == 1 else None


def _the_number(
    words: Sequence[Word], vocabulary: Vocabulary, starts: Sequence[time]
) -> time | None:
    """ "The three": at the choice, a number after "the" that ends what is said is an hour."""
    dates = vocabulary.single["date_words"]
    hours = [
        word.value
        for at, word in enumerate(words)
        if at and words[at - 1].text in dates and word.value and 1 < word.value < 24
        if not word.ordinal and (at + 1 == len(words) or words[at + 1].after_break)
    ]
    fits = [s for s in starts if len(hours) == 1 and s.hour % 12 == hours[0] % 12]
    return fits[0] if len(fits) == 1 else None


def _says(words: Sequence[Word], said: Sequence[TimeWords], name: str) -> bool:
    return bool(spans(words, [phrase for one in said for phrase in getattr(one, name)]))


def _agrees(words: Sequence[Word], said: Sequence[TimeWords]) -> bool:
    """Whether the turn is a yes and nothing else: every word is one of agreement or courtesy,
    apart from a clause that gives the caller's name."""
    named = {start for one in said for start, _ in spans(words, one.name_leads)}
    left: list[Word] = []
    naming = False
    for at, word in enumerate(words):
        naming = at in named or (naming and not word.after_break)
        if not naming:
            left.append(word)
    agreeing = [p for one in said for p in (*one.yes, *one.that_one)]
    courtesy = [p for one in said for p in one.courtesy]
    covered = {at for start, end in spans(left, (*agreeing, *courtesy)) for at in range(start, end)}
    return bool(spans(left, agreeing)) and len(covered) == len(left)

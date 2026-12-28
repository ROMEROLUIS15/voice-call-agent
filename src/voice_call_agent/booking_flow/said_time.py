"""The times one turn of the caller says, in any loaded language (ADR 0019). A number is an
hour unless the words make it a date, a length of time or a count of people."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import time

from voice_call_agent.booking_flow.day_mentions import (
    Vocabulary,
    negated_before,
    ruled_out_after,
)
from voice_call_agent.booking_flow.spoken_words import Word, spans, words_of

_BARE_MINUTES = (15, 30, 45)
"""Minutes said right after the hour with nothing else around ("ten thirty")."""


@dataclass(frozen=True)
class SaidTime:
    start: int
    end: int
    times: frozenset[time]
    """One time, both halves of the day when the words name neither, or none for a limit or an
    alternative: said about the time, choosing none."""
    negated: bool = False
    corrects: bool = False


class _Turn:
    """One turn's words and where its phrases are."""

    def __init__(self, words: list[Word], vocabulary: Vocabulary) -> None:
        self.words = words
        self.vocabulary = vocabulary
        briefings = [content.booking_briefing for content in vocabulary.spoken]
        self.fractions = {k: v for b in briefings for k, v in b.time_words.fractions.items()}
        self._said = {
            name: spans(self.words, [p for b in briefings for p in getattr(b.time_words, name)])
            for name in type(briefings[0].time_words).model_fields
            if name != "fractions"
        }
        dates = spans(self.words, vocabulary.words["date_words"])
        self.date_ends = {end for _, end in dates}
        months = spans(self.words, vocabulary.months)
        self.month_starts = {start for start, _ in months}
        self.month_ends = {end for _, end in months}
        self.weekday_ends = {end for _, end in spans(self.words, vocabulary.weekdays)}

    def starts(self, name: str) -> set[int]:
        return {start for start, _ in self._said[name]}

    def ends(self, name: str) -> set[int]:
        return {end for _, end in self._said[name]}

    def said(self, name: str) -> list[tuple[int, int]]:
        return self._said[name]

    def before(self, name: str, at: int) -> int | None:
        """Where the phrase of `name` that ends right before `at` starts."""
        return next((start for start, end in self._said[name] if end == at), None)

    def after(self, name: str, at: int) -> int | None:
        """Where the phrase of `name` that starts at `at` ends."""
        return next((end for start, end in self._said[name] if start == at), None)

    def amount(self, at: int) -> int | None:
        """The minutes a word says: a number under sixty, "media", "quarter"."""
        if not 0 <= at < len(self.words):
            return None
        word = self.words[at]
        if word.text in self.fractions:
            return self.fractions[word.text]
        return word.value if word.value is not None and 0 < word.value < 60 else None


def times_said(text: str, vocabulary: Vocabulary) -> list[SaidTime]:
    """Every time `text` says, in order, marked as negated or corrected."""
    words = words_of(text, vocabulary.spoken)
    if not any(_may_be_a_time(words, at, vocabulary) for at in range(len(words))):
        return []  # Most turns: nothing to read further.
    turn = _Turn(words, vocabulary)
    am, pm = bool(turn.said("am")), bool(turn.said("pm"))
    half = None if am == pm else am
    found: list[tuple[int, int, int, int]] = [
        (start, end, 12, 0)
        for start, end in turn.said("noon")
        if not start or turn.words[start - 1].text != "del"  # "Doce del mediodía" is the twelve.
    ]
    used = 0
    for at, word in enumerate(turn.words):
        if at < used:
            continue
        if ":" in word.text:
            hour, minute = (int(part) for part in word.text.split(":"))
            said = (at, at + 1, hour, minute) if hour < 24 and minute < 60 else None
        else:
            said = _hour_at(turn, at)
        if said is not None:
            found.append(said)
            used = said[1]
    return _marked(turn, sorted(found), half)


def _may_be_a_time(words: list[Word], at: int, vocabulary: Vocabulary) -> bool:
    word = words[at]
    if word.value is not None or ":" in word.text or word.text in vocabulary.noon_words:
        return True
    if word.text not in vocabulary.one_words:
        return False
    led = bool(at) and words[at - 1].text in vocabulary.lead_ends
    return led or (at + 1 < len(words) and words[at + 1].text in vocabulary.minute_links)


def _hour_at(turn: _Turn, at: int) -> tuple[int, int, int, int] | None:
    """The time whose hour is the word at `at`, as `(start, end, hour, minute)`."""
    word = turn.words[at]
    one = at in turn.starts("one")
    hour = 1 if one else word.value
    if hour is None or hour > 23:
        return None
    start, end, minute = at, at + 1, 0
    for name, sign in (("past_before", 1), ("to_before", -1), ("of_before", -1)):
        link = turn.before(name, at)
        if name == "of_before" and (
            link is None or turn.words[link - 1].text not in turn.fractions
        ):
            continue  # "A quarter of three", not "one of three".
        if link is not None and (amount := turn.amount(link - 1)) is not None:
            start, hour, minute = link - 1, (hour - (sign < 0)) % 24, (sign * amount) % 60
    if minute == 0:
        end, hour, minute = _minutes_after(turn, at, hour)
    built = end > at + 1 or start < at
    led = turn.before("leads", at) is not None
    followed = turn.after("follows", end) is not None
    alone = not (built or led or followed)
    if alone and _is_a_count(turn, at):
        return None
    if not built and not _is_an_hour(turn, at, led=led, followed=followed, one=one or hour == 1):
        return None
    return start, end, hour, minute


def _minutes_after(turn: _Turn, at: int, hour: int) -> tuple[int, int, int]:
    """`(end, hour, minute)` with the minutes said after the hour at `at`, if any."""
    for name, sign in (("past", 1), ("to", -1)):
        link = turn.after(name, at + 1)
        if link is not None and (amount := turn.amount(link)) is not None:
            return link + 1, (hour - (sign < 0)) % 24, (sign * amount) % 60
    if at + 1 < len(turn.words) and not turn.words[at + 1].after_break:
        following = turn.words[at + 1]
        if following.text == "oh" and (amount := turn.amount(at + 2)) is not None:
            return at + 3, hour, amount
        marked = turn.before("leads", at) is not None or turn.after("follows", at + 2) is not None
        amount = following.value
        dated = following.ordinal or at + 1 in turn.month_starts
        plainly = marked or at not in turn.date_ends  # "El 4 14" is not fourteen past four.
        counted = turn.after("units", at + 2) is not None
        fits = amount in _BARE_MINUTES or (plainly and not counted and 10 <= (amount or 0) < 60)
        if amount is not None and fits and not dated:
            return at + 2, hour, amount
    return at + 1, hour, 0


def _is_a_count(turn: _Turn, at: int) -> bool:
    """Whether a number with nothing that makes it a time counts something: digits read one
    after another, a spelled letter ("two n's"), a plural after "my" or "para"."""
    words = turn.words
    beside = [j for j in (at - 1, at + 1) if 0 <= j < len(words)]
    if any(words[j].value is not None and not words[max(at, j)].after_break for j in beside):
        return True
    if at + 1 >= len(words) or words[at + 1].after_break:
        return False
    following = words[at + 1].text
    if len(following) == 1 and following not in "aeouy":
        return True
    counted = turn.before("counters", at) is not None and following.endswith("s")
    return counted and at + 1 not in turn.starts("not_counted")


def _is_an_hour(turn: _Turn, at: int, *, led: bool, followed: bool, one: bool) -> bool:
    """Whether a number standing alone is a time."""
    if turn.after("units", at + 1) is not None or turn.before("people", at) is not None:
        return False
    if turn.after("hours", at + 1) is not None and not led and (turn.words[at].value or 0) <= 12:
        return False  # "Two hours"; "17 horas" is a time.
    if led or followed:
        return True
    of = 1 if at >= 1 and turn.words[at - 1].text in ("de", "of") else 0
    dated = at in turn.date_ends or at in turn.weekday_ends or turn.words[at].ordinal
    month = at - of in turn.month_ends or at + 1 in turn.month_starts
    month = month or (at + 2 in turn.month_starts and turn.words[at + 1].text in ("de", "of"))
    return not (dated or month or one)  # "Una cita", "one person": one needs its mark.


def _marked(
    turn: _Turn, found: Sequence[tuple[int, int, int, int]], half: bool | None
) -> list[SaidTime]:
    corrections = [s for s, _ in spans(turn.words, turn.vocabulary.words["correction"])]
    said: list[SaidTime] = []
    for index, (start, end, hour, minute) in enumerate(found):
        lead = turn.before("leads", start)
        since = found[index - 1][1] if index else 0
        after = found[index + 1][0] if index + 1 < len(found) else len(turn.words)
        corrects = any(since <= at < start or end <= at < after for at in corrections)
        negated = negated_before(turn.words, start if lead is None else lead, turn.vocabulary)
        negated = negated or ruled_out_after(turn.words, end, turn.vocabulary)
        said.append(
            SaidTime(
                start, end, _halves(hour, minute, _half_of(turn, hour, half)), negated, corrects
            )
        )
    return _unchosen(turn, said)


def _unchosen(turn: _Turn, said: list[SaidTime]) -> list[SaidTime]:
    """`said` with the limits and the alternatives left without a time."""
    bounded = {at for at, one in enumerate(said) if _after_a_bound(turn, one.start)}
    either = turn.starts("either")
    joining = turn.vocabulary.lead_words
    for at in range(1, len(said)):
        gap = range(said[at - 1].end, said[at].start)
        words = {turn.words[i].text for i in gap if turn.words[i].text not in joining}
        alternative = len(words) == 1 and any(i in either for i in gap)
        closing = at - 1 in bounded and words <= {"y", "and"}  # "Between three and four".
        if alternative or closing:
            bounded |= {at - 1, at}
    return [replace(one, times=frozenset()) if i in bounded else one for i, one in enumerate(said)]


def _after_a_bound(turn: _Turn, start: int) -> bool:
    lead = turn.before("leads", start)
    return turn.before("bounds", start if lead is None else lead) is not None


def _half_of(turn: _Turn, hour: int, am: bool | None) -> bool | None:
    """Night is the evening, except at twelve."""
    return hour == 12 or hour < 6 if turn.said("night") else am


def _halves(hour: int, minute: int, am: bool | None) -> frozenset[time]:
    """The times an hour can mean: a twelve-hour one with no part of the day means two."""
    if hour == 0 or hour > 12:
        return frozenset({time(hour, minute)})
    morning, evening = time(hour % 12, minute), time(hour % 12 + 12, minute)
    if am is None:
        return frozenset({morning, evening})
    return frozenset({morning if am else evening})

"""Whether the time the model passes is one the caller's words leave (ADR 0019). When they do
not, it is not used and the code offers the free times; a choice among the times offered ("the
first one") is resolved from them."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import time
from functools import cached_property

from voice_call_agent.booking_flow.booking_state import TimeChoice
from voice_call_agent.booking_flow.day_mentions import Vocabulary, set_apart
from voice_call_agent.booking_flow.offered_time import hour_alone, picked_time
from voice_call_agent.booking_flow.said_time import SaidTime, times_said
from voice_call_agent.booking_flow.spoken_words import Word, spans, words_of
from voice_call_agent.conversation_content.content_loader import ConversationContent
from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode
from voice_call_agent.scheduling_backend.scheduling_models import OpeningHours


@dataclass(frozen=True)
class _Heard:
    turn: int
    said: SaidTime
    aside: bool
    """The turn asks for something besides, or when the business opens."""
    others: tuple[int, ...]
    """Where the turn names another service."""
    words: list[Word]


class HeardTimes:
    """What one call's times are checked against."""

    def __init__(
        self,
        caller_words: Callable[[], str],
        turns: Callable[[], Sequence[str]],
        spoken: Sequence[ConversationContent],
    ) -> None:
        self._caller_words = caller_words
        self._turns = turns
        self._spoken = spoken

    @cached_property
    def _vocabulary(self) -> Vocabulary:
        return Vocabulary(self._spoken)  # Content only: the same for the whole call.

    def requested(
        self,
        start: time | None,
        hours: OpeningHours | None,
        own: Sequence[str],
        others: Sequence[str],
    ) -> time | None:
        """The time asked for with a day, or `None` when the words do not leave it: then no
        time was asked. `own` and `others` are words that name this service and the others."""
        if start is None:
            return None
        verdict = self._verdict(start, self._said_so_far(), own, others)
        if verdict is None or (verdict and _open_both_ways(start, hours)):
            report_error(ErrorCode.TIME_NOT_SAID, fields="request")
            return None
        if verdict and _open_only_the_other_half(start, hours):
            return _other_half(start)  # "A las tres" is not three in the morning.
        return start

    def chosen(
        self, start: time, choice: TimeChoice, own: Sequence[str], others: Sequence[str]
    ) -> time | None:
        """The time the caller chose among those offered, or `None` to keep them choosing."""
        since = self._said_so_far()[choice.offered_at_turn if self._turns() else 0 :]
        verdict = self._verdict(start, since, own, others)
        vocabulary = self._vocabulary
        latest = since[-1] if since else ""
        if start not in choice.starts and (fits := hour_alone(latest, vocabulary, choice.starts)):
            return fits
        if verdict is not None:
            other = _other_half(start)
            if not (verdict and other in choice.starts):
                return start
            if start not in choice.starts:
                return other
        # "The first one" is the first of the times last said; a time said counts among all.
        listed = choice.again.said if choice.again else choice.starts
        picked = picked_time(latest, vocabulary, listed)
        if picked is not None and not times_said(latest, vocabulary):
            return picked
        if picked := hour_alone(latest, vocabulary, choice.starts):
            return picked
        report_error(ErrorCode.TIME_NOT_SAID, fields="choice")
        return None

    def _times_of_this_service(
        self, turns: Sequence[str], own: Sequence[str], others: Sequence[str]
    ) -> list[_Heard]:
        """Each time said that can be this service's."""
        vocabulary = self._vocabulary
        said: list[_Heard] = []
        elsewhere: list[_Heard] = []
        """Times said of another service, or of several: these count for this one only when it
        has none of its own ("a haircut and a shave at eleven")."""
        owned = False
        for index, text in enumerate(turns):
            if not (times := times_said(text, vocabulary)):
                continue
            words = words_of(text, self._spoken)
            aside_words = (*vocabulary.words["another"], *vocabulary.words["opening_question"])
            aside = bool(spans(words, aside_words))
            mine, theirs = spans(words, own), spans(words, others)
            named = tuple(start for start, _ in theirs)
            for one in times:
                if (theirs and not mine) or _nearer(one, theirs, mine):
                    elsewhere.append(_Heard(index, one, aside, named, words))
                else:
                    owned = owned or bool(mine)
                    said.append(_Heard(index, one, aside, named, words))
        if not owned:  # None said for this one: a change of service keeps the time said.
            said = sorted(said + elsewhere, key=lambda heard: (heard.turn, heard.said.start))
        return said

    def _said_so_far(self) -> Sequence[str]:
        return self._turns() or (self._caller_words(),)

    def _verdict(
        self, start: time, turns: Sequence[str], own: Sequence[str], others: Sequence[str]
    ) -> bool | None:
        """`None` when the words do not leave `start`; else whether they left the half of the
        day open."""
        said = self._times_of_this_service(turns, own, others)
        support = [
            at
            for at, heard in enumerate(said)
            if start in heard.said.times and not heard.said.negated
        ]
        if not support or _replaced(start, said, support[-1], self._vocabulary):
            return None
        return all(len(said[at].said.times) == 2 for at in support)


def _replaced(start: time, said: Sequence[_Heard], last: int, vocabulary: Vocabulary) -> bool:
    """Whether a time said after the last mention of `start` took its place: ruled out, or
    another one that nothing says is about something else."""
    kept = said[last]
    for heard in said[last + 1 :]:
        one, same_turn = heard.said, heard.turn == kept.turn
        if start in one.times:
            if one.negated:
                return True
            continue
        taken_back = same_turn and not set_apart(heard.words, kept.said.end, vocabulary)
        if (one.negated and not taken_back) or (same_turn and not one.times and not one.corrects):
            continue
        since = kept.said.end if same_turn else 0
        elsewhere = heard.aside or any(at >= since for at in heard.others)
        if one.corrects or not elsewhere:
            return True
    return False


def _nearer(one: SaidTime, theirs: list[tuple[int, int]], mine: list[tuple[int, int]]) -> bool:
    """Whether the time stands nearer another service's name than this one's."""

    def distance(names: list[tuple[int, int]]) -> int:
        return min(max(start - one.end, one.start - end) for start, end in names)

    return bool(theirs and mine) and distance(theirs) < distance(mine)


def _open_only_the_other_half(start: time, hours: OpeningHours | None) -> bool:
    if hours is None or hours.opens <= start < hours.closes:
        return False
    return hours.opens <= _other_half(start) < hours.closes


def _other_half(start: time) -> time:
    return start.replace(hour=(start.hour + 12) % 24)


def _open_both_ways(start: time, hours: OpeningHours | None) -> bool:
    """Whether the business is open at that hour of the morning and of the afternoon."""
    return hours is not None and all(
        hours.opens <= one < hours.closes for one in (start, _other_half(start))
    )

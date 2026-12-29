"""The answer to a caller who asks for the free times again, for others or for a part of the
day: which of the offered starts the code says next. The model rewording the ranges gave one the
wrong part of the day in a practice call, so it never says them (ADR 0019).

The starts are those already offered, with no request to the backend, and every one of them
stays choosable.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, time
from itertools import groupby
from typing import Any

from voice_call_agent.booking_flow.booking_state import AskedAgain, TimeChoice
from voice_call_agent.booking_flow.flow_arguments import SayFreeTimesArguments
from voice_call_agent.booking_flow.free_ranges import FreeRange, free_ranges
from voice_call_agent.booking_flow.spoken_free_times import (
    MAX_SAID_RANGES,
    first_said,
    free_times_said,
    offer_said,
)
from voice_call_agent.booking_flow.step_outcomes import (
    Step,
    StepOutcome,
    validated_arguments,
)
from voice_call_agent.conversation_content.content_loader import ConversationContent
from voice_call_agent.conversation_content.parts_of_day import PartOfDay
from voice_call_agent.conversation_content.spoken_moments import day_part


@dataclass(frozen=True)
class _Page:
    ranges: list[FreeRange]
    more: bool
    """Others of the ones asked about are not in this page."""
    empty_part: bool


def times_asked(
    arguments: Mapping[str, Any],
    choice: TimeChoice | None,
    content: ConversationContent,
    languages: Sequence[ConversationContent],
    turn: int,
) -> tuple[StepOutcome, TimeChoice | None]:
    """The `say_free_times` step: its outcome, and the choice as it is from now on. A time is
    chosen only after another turn of the caller than `turn`, as after the offer."""
    names = _part_names(languages)
    call = validated_arguments(SayFreeTimesArguments, arguments, context=names)
    if isinstance(call, StepOutcome):
        return call, choice
    part = None if call.part_of_day is None else PartOfDay(call.part_of_day)
    if choice is None:
        return StepOutcome({"status": "not_offered"}, None), None
    asked = replace(choice, offered_at_turn=turn, again=_asked_again(content, choice, part))
    return StepOutcome({"status": "times_said"}, Step.CHOOSE_TIME), asked


def choice_said(content: ConversationContent, choice: TimeChoice, today: date) -> str:
    """What the code says on entering the choose_time step: the offer, or the last answer to
    the caller who asked, in `content`'s language."""
    again = choice.again
    if again is None:
        return free_times_said(content, choice, today)
    page = _page(content, choice.starts, again.part, again.skipped)
    reason = ""
    if again.part is not None and page.empty_part:
        reason = content.booking_flow.choices.parts_of_day[again.part].none_free
    return offer_said(content, choice.day, today, page.ranges, reason=reason, more=page.more)


def _part_names(languages: Sequence[ConversationContent]) -> dict[str, str]:
    """Each name a loaded locale gives a part of the day, with the part it names."""
    return {
        name: part.value
        for content in languages
        for part, texts in content.booking_flow.choices.parts_of_day.items()
        for name in texts.names
    }


def _asked_again(
    content: ConversationContent, choice: TimeChoice, part: PartOfDay | None
) -> AskedAgain:
    """What to answer now. Without a part, a long list goes on with what was never said; a
    part is said from its beginning, and goes on when the same one is asked about again."""
    before = choice.again
    heard = before.heard if before else frozenset(_starts_of(choice.starts, first_said(choice)))
    candidates, empty_part = _candidates(content, choice.starts, part)
    skipped = heard
    if part is not None and not empty_part:
        same = before is not None and before.part == part
        skipped = before.skipped | frozenset(before.said) if before and same else frozenset()
    every = frozenset(_starts_of(choice.starts, candidates))
    if every <= skipped:  # All were said: start over.
        skipped, heard = skipped - every, heard - every
    said = _starts_of(choice.starts, _page(content, choice.starts, part, skipped).ranges)
    return AskedAgain(part, skipped, heard | frozenset(said), tuple(said))


def _page(
    content: ConversationContent,
    starts: Sequence[time],
    part: PartOfDay | None,
    skipped: frozenset[time],
) -> _Page:
    """The ranges to say: a short list whole; of a long one, those not skipped."""
    candidates, empty_part = _candidates(content, starts, part)
    ranges = candidates
    if len(candidates) > MAX_SAID_RANGES:
        unheard = [free for free in candidates if not set(_starts_of(starts, [free])) <= skipped]
        ranges = (unheard or candidates)[:MAX_SAID_RANGES]
    return _Page(ranges, len(ranges) < len(candidates), empty_part)


def _candidates(
    content: ConversationContent, starts: Sequence[time], part: PartOfDay | None
) -> tuple[list[FreeRange], bool]:
    """The ranges asked about, cut at the part's boundaries; every range when the part has none,
    and then `True`."""
    every = free_ranges(starts)
    if part is None:
        return every, False
    labels = content.booking_flow.choices.parts_of_day[part].day_parts
    within: list[FreeRange] = []
    for free in every:
        runs = groupby(_starts_of(starts, [free]), lambda start: day_part(content, start) in labels)
        for in_part, run in runs:
            if in_part:
                its_starts = list(run)
                within.append(FreeRange(its_starts[0], its_starts[-1]))
    return (within, False) if within else (every, True)


def _starts_of(starts: Sequence[time], ranges: Sequence[FreeRange]) -> list[time]:
    return [start for start in starts if any(r.first <= start <= r.last for r in ranges)]

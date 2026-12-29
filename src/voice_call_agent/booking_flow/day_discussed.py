"""Which date a weekday said alone means once a day was talked about: the one in that day's
week, never a guess when the caller may be going back to the coming one (ADR 0019)."""

from collections.abc import Sequence
from datetime import date

from voice_call_agent.booking_flow.day_correction import next_week_said
from voice_call_agent.booking_flow.day_mentions import Turn, Vocabulary, negated_before
from voice_call_agent.booking_flow.flow_arguments import CheckAvailabilityArguments
from voice_call_agent.booking_flow.named_day import DayQuestion, coming_day, day_near
from voice_call_agent.booking_flow.spoken_words import spans
from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode


def week_named(turn: Turn, vocabulary: Vocabulary) -> bool:
    """Whether the turn says which week itself: next week, negated or not, or this week, as a
    phrase ("esta semana") or as a word right before the weekday ("este martes")."""
    words, this_week = turn.words, vocabulary.words["this_week"]
    if spans(words, vocabulary.next_week):
        return True
    said = spans(words, [phrase for phrase in this_week if " " in phrase])
    weekdays = {start for start, _ in spans(words, vocabulary.weekdays)}
    single = spans(words, [word for word in this_week if " " not in word])
    said += [
        (start, end) for start, end in single if end in weekdays and not words[end].after_break
    ]
    return any(not negated_before(words, start, vocabulary) for start, _ in said)


def meant_near(
    call: CheckAvailabilityArguments,
    day: date,
    talked: Sequence[date],
    turns: Sequence[Turn],
    today: date,
) -> tuple[CheckAvailabilityArguments, date | DayQuestion]:
    """The day a weekday said alone means, `day` being the one counted from today and `talked`
    the days of this service so far, the last one being talked about; with the question instead
    when the coming weekday is another of them. The arguments lose a `next_week` the caller did
    not say once the week talked about answers it."""
    if call.weekday is None or call.day_number is not None or call.relative_day is not None:
        return call, day
    if call.next_week and next_week_said(turns, day, today):
        return call, day
    coming, near = coming_day(day.weekday(), today), day_near(day.weekday(), talked[-1], today)
    if near is None or near == coming:
        return call, day
    if day.weekday() != talked[-1].weekday() and coming in talked:
        report_error(ErrorCode.WEEK_UNCLEAR, flag_passed=bool(call.next_week))
        return call, DayQuestion(coming, near, "week_unclear")
    return call.model_copy(update={"next_week": None}), near

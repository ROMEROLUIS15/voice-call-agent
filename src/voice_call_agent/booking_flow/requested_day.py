"""The day a caller asked for, worked out by the code from their words, never the model's date
(ADR 0019): a weekday, a day number and a month, or today, tomorrow and the day after, as long
as the caller said them, in whichever loaded language."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date

from voice_call_agent.booking_flow.flow_arguments import CheckAvailabilityArguments
from voice_call_agent.booking_flow.named_day import (
    DayQuestion,
    NamedDay,
    UnknownNamedDayError,
    day_question,
    day_said,
)
from voice_call_agent.booking_flow.said_day import (
    name_in_call_language,
    relative_day_key,
    relative_day_phrases,
    said_day,
)
from voice_call_agent.booking_flow.step_outcomes import StepOutcome
from voice_call_agent.conversation_content.content_loader import ConversationContent
from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode


@dataclass
class HeardDays:
    """What one call's days are checked against."""

    caller_words: Callable[[], str]
    """What the caller said so far."""
    also_in: Sequence[ConversationContent] = ()
    """Every loaded language: a day may be named in any, whatever the call's."""
    settled: set[date] = field(default_factory=set)
    """Days worked out from the caller's words earlier in the call and said by the code."""


def requested_day(
    call: CheckAvailabilityArguments,
    content: ConversationContent,
    today: date,
    heard_days: HeardDays,
) -> date | DayQuestion | StepOutcome:
    """The day asked for; the question to ask when the weekday named does not match the date
    named; or the outcome to report when the words name no day, or none the caller said.

    A day said by the code earlier counts as said: "el mismo día" passed as the day the code
    said is that day."""
    day = _asked_day(_in_the_calls_language(call, content, heard_days), content, today, heard_days)
    if isinstance(day, DayQuestion):
        heard_days.settled |= {day.said_date, day.weekday_date}
    elif isinstance(day, date):
        heard_days.settled.add(day)
    return day


def _in_the_calls_language(
    call: CheckAvailabilityArguments, content: ConversationContent, heard_days: HeardDays
) -> CheckAvailabilityArguments:
    """The day's words as the call's language names them, whatever language they are in."""
    also_in = heard_days.also_in
    named: dict[str, str] = {}
    if call.weekday is not None:
        named["weekday"] = name_in_call_language(call.weekday, "weekday", content, also_in)
    if call.month is not None:
        named["month"] = name_in_call_language(call.month, "month", content, also_in)
    if call.relative_day is not None:  # The caller's own words ("hoy") name the same day.
        key = relative_day_key(call.relative_day, relative_day_phrases((content, *also_in)))
        named["relative_day"] = key or call.relative_day
    return call.model_copy(update=named)


def _asked_day(
    call: CheckAvailabilityArguments,
    content: ConversationContent,
    today: date,
    heard_days: HeardDays,
) -> date | DayQuestion | StepOutcome:
    day = _worked_out(call, content, today)
    if isinstance(day, StepOutcome):  # Words that name no day are answered first.
        return day
    if isinstance(day, date) and day in heard_days.settled:
        return day
    heard = said_day(call, heard_days.caller_words(), content, heard_days.also_in)
    if isinstance(heard, StepOutcome):  # The caller said none of it: the code asks the day.
        return heard
    return day if heard is call else _worked_out(heard, content, today)


def _worked_out(
    call: CheckAvailabilityArguments, content: ConversationContent, today: date
) -> date | DayQuestion | StepOutcome:
    briefing = content.booking_briefing
    named = NamedDay(call.weekday, call.day_number, call.month)
    weekdays, months = briefing.weekdays, briefing.months
    try:
        day = day_said(
            named,
            call.relative_day,
            call.next_week,
            weekdays=weekdays,
            months=months,
            today=today,
        )
        question = day_question(day, named, weekdays=weekdays, months=months, today=today)
    except UnknownNamedDayError as error:
        report_error(ErrorCode.TOOL_ARGUMENTS_INVALID, fields=",".join(error.fields))
        return StepOutcome({"status": "invalid_arguments", "fields": error.fields}, None)
    return day if question is None else question

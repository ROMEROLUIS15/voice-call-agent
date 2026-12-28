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
    plain_words,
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
    turns: Callable[[], Sequence[str]] = lambda: ()
    """What the caller said, one transcript at a time, the latest last."""
    settled: set[date] = field(default_factory=set)
    """Days worked out from the caller's words earlier in the call and said by the code."""
    open_question: DayQuestion | None = None
    """The question the code asked last and no day has answered: either of its days is taken."""


def requested_day(
    call: CheckAvailabilityArguments,
    content: ConversationContent,
    today: date,
    heard_days: HeardDays,
) -> date | DayQuestion | StepOutcome:
    """The day asked for; the question to ask when the words leave two days (a weekday and a
    date that do not match, or an unclear week); or the outcome to report when the words name no
    day, or none the caller said.

    A day said by the code earlier counts as said: "el mismo día" passed as the day the code
    said is that day."""
    day = _asked_day(_in_the_calls_language(call, content, heard_days), content, today, heard_days)
    heard_days.open_question = day if isinstance(day, DayQuestion) else None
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
    if isinstance(day, date):
        asked = heard_days.open_question
        if asked and asked.weeks and day in (asked.said_date, asked.weekday_date):
            return day  # The answer to which week.
        # Ahead of the days already said: a later "next week" must not get this week's.
        settled = day in heard_days.settled
        if not call.next_week and (
            question := _week_left_out(call, content, today, heard_days, settled)
        ):
            return question
        if settled:
            return day
    heard = said_day(call, heard_days.caller_words(), content, heard_days.also_in)
    if isinstance(heard, StepOutcome):  # The caller said none of it: the code asks the day.
        return heard
    day = day if heard is call else _worked_out(heard, content, today)
    if isinstance(day, date) and heard.next_week:
        return _week_not_said(heard, content, today, heard_days) or day
    return day


def _week_left_out(
    call: CheckAvailabilityArguments,
    content: ConversationContent,
    today: date,
    heard_days: HeardDays,
    settled: bool,
) -> DayQuestion | None:
    """The caller said next week and the weekday together, and the model did not. In the latest
    words for any day; in earlier ones only for a day the code has not said yet."""
    turns = heard_days.turns()
    for turn in turns[-1:] if settled else turns:
        if not _says_next_week(turn, content, heard_days):  # The cheap test first.
            continue
        named = {
            name_in_call_language(word, "weekday", content, heard_days.also_in)
            for word in plain_words(turn).split()
        }
        if call.weekday in named:
            return _either_week(call, content, today, passed=False)
    return None


def _week_not_said(
    call: CheckAvailabilityArguments,
    content: ConversationContent,
    today: date,
    heard_days: HeardDays,
) -> DayQuestion | None:
    """The model passed next week and the caller never said it."""
    if _says_next_week(heard_days.caller_words(), content, heard_days):
        return None
    return _either_week(call, content, today, passed=True)


def _says_next_week(words: str, content: ConversationContent, heard_days: HeardDays) -> bool:
    spoken = (content, *heard_days.also_in)
    said = f" {plain_words(words)} "
    phrases = (phrase for one in spoken for phrase in one.booking_briefing.next_week)
    return any(f" {plain_words(phrase)} " in said for phrase in phrases)


def _either_week(
    call: CheckAvailabilityArguments, content: ConversationContent, today: date, *, passed: bool
) -> DayQuestion | None:
    """The question between the two weeks' dates; `None` when the week changes nothing: a day
    number or a day from today names the date, or both weeks give the same one."""
    if call.weekday is None or call.day_number is not None or call.relative_day is not None:
        return None
    coming, following = (
        _worked_out(call.model_copy(update={"next_week": flag}), content, today)
        for flag in (False, True)
    )
    if not isinstance(coming, date) or not isinstance(following, date) or coming == following:
        return None
    report_error(ErrorCode.WEEK_UNCLEAR, flag_passed=passed)
    return DayQuestion(coming, following, weeks=True)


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

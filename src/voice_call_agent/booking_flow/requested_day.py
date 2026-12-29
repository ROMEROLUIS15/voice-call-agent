"""The day a caller asked for, worked out by the code from their words, never the model's date
(ADR 0019): a weekday, a day number and a month, or today, tomorrow and the day after, as long
as the caller said them, in whichever loaded language."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from voice_call_agent.booking_flow.day_correction import (
    AnotherDay,
    Retracted,
    answered,
    next_week_said,
    replaced_by,
    turns_read,
)
from voice_call_agent.booking_flow.day_discussed import meant_near, week_named
from voice_call_agent.booking_flow.day_mentions import Turn, Vocabulary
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
from voice_call_agent.booking_flow.step_outcomes import Step, StepOutcome
from voice_call_agent.conversation_content.content_loader import ConversationContent
from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode
from voice_call_agent.scheduling_backend.scheduling_models import ServiceOffering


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
    talked: dict[str, list[date]] = field(default_factory=dict)
    """By service id, the single dates settled, the last one being the day talked about."""
    open_question: DayQuestion | None = None
    """The question the code asked last and no day has answered."""
    asked_at: int = 0
    """How many turns the caller had said when it was asked: the answer comes after."""
    asked_for: str = ""
    """The id of the service whose day was asked."""


def requested_day(
    call: CheckAvailabilityArguments,
    content: ConversationContent,
    today: date,
    heard_days: HeardDays,
    others: Sequence[str] = (),
) -> date | DayQuestion | StepOutcome:
    """The day asked for; the question to ask when the words leave two days (a weekday and a
    date that do not match, a day corrected or an unclear week); or the outcome to report when
    the words name no day, or none the caller said.

    A day said by the code earlier counts as said: "el mismo día" passed as the day the code
    said is that day. `others` are the names of the other services."""
    named = _in_the_calls_language(call, content, heard_days)
    day = _asked_day(named, content, today, heard_days, others)
    if isinstance(day, DayQuestion) and day != heard_days.open_question:
        heard_days.asked_at, heard_days.asked_for = len(heard_days.turns()), call.service_id
    # A day of the same response (another service's) leaves the question waiting.
    if isinstance(day, DayQuestion) or len(heard_days.turns()) != heard_days.asked_at:
        heard_days.open_question = day if isinstance(day, DayQuestion) else None
    if isinstance(day, DayQuestion):
        heard_days.settled |= {day.said_date, day.weekday_date}
    elif isinstance(day, date):
        heard_days.settled.add(day)
        heard_days.talked.setdefault(call.service_id, []).append(day)
    return day


def question_outcome(question: DayQuestion) -> StepOutcome:
    """What the model is told when the code asks between two days."""
    dates = {
        "date": question.said_date.isoformat(),
        "weekday_date": question.weekday_date.isoformat(),
    }
    return StepOutcome({"status": question.reason, **dates}, Step.WHICH_DAY)


def service_words(
    catalog: Sequence[ServiceOffering], service_id: str
) -> tuple[list[str], list[str]]:
    """The words that name this service, shared with another or not, and those that name another
    and not this one: a turn with only those is about that service."""
    own, others = set[str](), set[str]()
    for service in catalog:
        named = own if service.id == service_id else others
        for name in (service.name, service.name_en or ""):
            named |= {word for word in plain_words(name).split() if len(word) > 3}
    return sorted(own), sorted(others - own)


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
    others: Sequence[str],
) -> date | DayQuestion | StepOutcome:
    vocabulary = Vocabulary((content, *(c for c in heard_days.also_in if c is not content)))
    asked, said_turns = heard_days.open_question, heard_days.turns()
    new = said_turns[heard_days.asked_at :]
    if asked and said_turns and (new or call.service_id == heard_days.asked_for):
        answer = answered(asked, new, today, vocabulary)  # The words answer, not the model.
        if not isinstance(answer, AnotherDay):
            return asked if answer is None else answer
    turns = turns_read(said_turns or (heard_days.caller_words(),), vocabulary, others)
    talked = heard_days.talked.get(call.service_id, [])
    if week_named(turns[-1], vocabulary):  # The caller says which week: nothing to carry over.
        talked = []
    call, day = _meant(call, content, today, talked, turns)
    if isinstance(day, StepOutcome):  # Words that name no day are answered first.
        return day
    settled = isinstance(day, date) and day in heard_days.settled
    if not settled:
        heard = said_day(call, heard_days.caller_words(), content, heard_days.also_in)
        if isinstance(heard, StepOutcome):  # The caller said none of it: the code asks.
            return heard
        if heard is not call:
            call, day = _meant(heard, content, today, talked, turns)
    if not isinstance(day, date):
        return day
    anchor = talked[-1] if talked else None
    other = replaced_by(day, turns, today, vocabulary, said=settled, talked=anchor)
    return _left_by_the_words(call, content, today, day, other, turns, settled=settled)


def _meant(
    call: CheckAvailabilityArguments,
    content: ConversationContent,
    today: date,
    talked: Sequence[date],
    turns: Sequence[Turn],
) -> tuple[CheckAvailabilityArguments, date | DayQuestion | StepOutcome]:
    """The day worked out from the arguments, near the day talked about if there is one."""
    day = _worked_out(call, content, today)
    if not (talked and isinstance(day, date)):
        return call, day
    return meant_near(call, day, talked, turns, today)


def _left_by_the_words(
    call: CheckAvailabilityArguments,
    content: ConversationContent,
    today: date,
    day: date,
    other: date | Retracted | None,
    turns: Sequence[Turn],
    *,
    settled: bool,
) -> date | DayQuestion | StepOutcome:
    """The day itself, or what the caller's later words make of it: `other`."""
    if isinstance(other, date):
        return _corrected(day, other, today)
    if isinstance(other, Retracted):
        report_error(ErrorCode.DAY_CORRECTED, fields="ruled_out")
        return StepOutcome({"status": "day_not_said"}, Step.REQUEST, content.day_not_said)
    if call.next_week and not settled and not next_week_said(turns, day, today):
        return _either_week(call, content, today) or day
    return day


def _corrected(day: date, other: date, today: date) -> DayQuestion:
    """Between the day replaced and the one the caller's words put in its place."""
    coming, following = sorted((day, other))
    next_monday = today + timedelta(days=7 - today.weekday())
    if (following - coming).days == 7 and following >= next_monday > coming:
        report_error(ErrorCode.WEEK_UNCLEAR, flag_passed=day == following)
        return DayQuestion(coming, following, "week_unclear")
    report_error(ErrorCode.DAY_CORRECTED, fields="replaced")
    return DayQuestion(day, other, "day_corrected")


def _either_week(
    call: CheckAvailabilityArguments, content: ConversationContent, today: date
) -> DayQuestion | None:
    """The question between the two weeks' dates, when the model passed next week and the
    caller did not say it of that day; `None` when the week changes nothing: a day number or a
    day from today names the date, or both weeks give the same one."""
    if call.weekday is None or call.day_number is not None or call.relative_day is not None:
        return None
    coming, following = (
        _worked_out(call.model_copy(update={"next_week": flag}), content, today)
        for flag in (False, True)
    )
    if not isinstance(coming, date) or not isinstance(following, date) or coming == following:
        return None
    report_error(ErrorCode.WEEK_UNCLEAR, flag_passed=True)
    return DayQuestion(coming, following, "week_unclear")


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

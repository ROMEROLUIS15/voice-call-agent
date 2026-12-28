"""Next week's weekday counts only when the caller said so: what the model passes and what the
words say must agree, or the code asks which of the two dates, never choosing one (ADR 0019).
The phrases and weekdays come from each locale's content."""

from datetime import date, timedelta
from itertools import product

from tests.browser_peer import reported_error_codes
from tests.unit.booking_flow.test_booking_steps import _steps
from tests.write_guard_fixtures import guarded_call
from voice_call_agent.booking_flow.flow_arguments import CheckAvailabilityArguments
from voice_call_agent.booking_flow.named_day import DayQuestion
from voice_call_agent.booking_flow.requested_day import HeardDays, requested_day
from voice_call_agent.booking_flow.step_outcomes import Step
from voice_call_agent.conversation_content.content_loader import load_supported_contents
from voice_call_agent.conversation_content.spoken_moments import which_of_two_question

CONTENTS = load_supported_contents()
ALL = tuple(CONTENTS.values())
ES, EN = CONTENTS["es"], CONTENTS["en"]
TODAY = date(2026, 10, 26)  # A Monday.
COMING, FOLLOWING = date(2026, 10, 27), date(2026, 11, 3)  # Tuesdays.
PHRASES = [(c, phrase) for c in ALL for phrase in c.booking_briefing.next_week]


def _listening(said: list[str]) -> HeardDays:
    """Hears whatever is in `said`, turns added later included."""
    return HeardDays(lambda: " ".join(said), ALL, lambda: said)


def _heard(*turns: str) -> HeardDays:
    return _listening(list(turns))


def _asked(heard: HeardDays, locale: str = "es", **day: object) -> object:
    call = CheckAvailabilityArguments.model_validate({"service_id": "haircut", **day})
    return requested_day(call, CONTENTS[locale], TODAY, heard)


def _tuesday(content: object) -> str:
    return (EN if content is EN else ES).booking_briefing.weekdays[1]


def test_the_flag_counts_with_a_next_week_phrase_of_any_language() -> None:
    wrong = []
    for (said, phrase), call_in in product(PHRASES, CONTENTS):
        got = _asked(
            _heard(f"{_tuesday(said)} {phrase}"),
            call_in,
            weekday=_tuesday(said),
            next_week=True,
        )
        if got != FOLLOWING:
            wrong.append((phrase, call_in, got))
    assert wrong == []


def test_the_flag_without_such_a_phrase_is_asked_never_dropped() -> None:
    for said, call_in in product(ALL, CONTENTS):
        with reported_error_codes() as codes:
            got = _asked(_heard(_tuesday(said)), call_in, weekday=_tuesday(said), next_week=True)
        assert got == DayQuestion(COMING, FOLLOWING, reason="week_unclear"), (said.locale, call_in)
        assert codes == ["WEEK_UNCLEAR"]


def test_the_flag_left_out_of_a_next_week_turn_is_asked() -> None:
    wrong = []
    for (said, phrase), call_in, flag in product(PHRASES, CONTENTS, [None, False]):
        heard = _heard("Hola", f"{_tuesday(said)} {phrase}")
        got = _asked(heard, call_in, weekday=_tuesday(said), next_week=flag)
        if got != DayQuestion(COMING, FOLLOWING, reason="week_unclear"):
            wrong.append((phrase, call_in, flag, got))
    assert wrong == []


def test_the_flag_left_out_is_asked_although_the_code_already_said_that_day() -> None:
    turns = ["on Tuesday"]
    heard = _listening(turns)
    assert _asked(heard, weekday="Tuesday") == COMING
    turns.append("better Tuesday next week")
    assert _asked(heard, weekday="Tuesday") == DayQuestion(COMING, FOLLOWING, reason="week_unclear")


def test_either_answer_to_the_question_is_taken_and_not_asked_again() -> None:
    for answer, flag, expected in [
        ("this Tuesday, not next week", None, COMING),
        ("this Tuesday, not next week", False, COMING),
        ("the Tuesday of next week", True, FOLLOWING),
        ("el de la semana que viene, el martes", True, FOLLOWING),
    ]:
        turns = ["Tuesday"]
        heard = _listening(turns)
        assert isinstance(_asked(heard, weekday="Tuesday", next_week=True), DayQuestion)
        turns.append(answer)
        assert _asked(heard, weekday="Tuesday", next_week=flag) == expected, answer


def test_an_earlier_next_week_does_not_ask_about_a_later_turn_without_it() -> None:
    heard = _heard("Is next week busy?", "On Tuesday then")
    assert _asked(heard, weekday="Tuesday") == COMING


def test_next_week_said_with_the_day_before_the_service_is_not_lost() -> None:
    heard = _heard("Tuesday of next week, please", "a haircut")
    assert _asked(heard, weekday="Tuesday") == DayQuestion(COMING, FOLLOWING, reason="week_unclear")


def test_one_date_for_both_weeks_is_no_question() -> None:
    monday = TODAY + timedelta(days=7)
    assert _asked(_heard("on Monday"), weekday="Monday", next_week=True) == monday
    assert _asked(_heard("Monday next week"), weekday="Monday") == monday


def test_a_day_with_a_number_is_that_day_whatever_week_was_said() -> None:
    heard = _heard("Tuesday the 27th, not next week")
    assert _asked(heard, weekday="Tuesday", day_number=27) == COMING


def test_the_question_names_both_days_in_the_calls_language() -> None:
    assert which_of_two_question(EN, COMING, FOLLOWING, TODAY) == (
        "Is the appointment for Tuesday, October twenty-seventh or for Tuesday, November third?"
    )
    assert which_of_two_question(ES, COMING, FOLLOWING, TODAY).startswith(
        "¿La cita es para el martes veintisiete de octubre o para el martes tres"
    )


async def test_an_unclear_week_offers_nothing_and_goes_to_the_which_day_step() -> None:
    steps = _steps(await guarded_call(), caller_words="el miércoles")
    outcome = await steps.check_availability(
        {"service_id": "haircut", "weekday": "miércoles", "next_week": True}
    )
    assert (outcome.next_step, outcome.result["status"]) == (Step.WHICH_DAY, "week_unclear")
    assert steps.choice is None and steps.slot is None
    assert steps.day_question is not None and steps.day_question.reason == "week_unclear"

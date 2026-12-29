"""A weekday said alone, once a day was talked about, is the one in that day's week; the code
asks when the caller may be going back to the coming one (ADR 0019). Dates are invented."""

from datetime import date, timedelta
from itertools import product

import pytest

from tests.unit.booking_flow.test_booking_steps import _steps
from tests.write_guard_fixtures import guarded_call
from voice_call_agent.booking_flow.flow_arguments import CheckAvailabilityArguments
from voice_call_agent.booking_flow.named_day import DayQuestion
from voice_call_agent.booking_flow.requested_day import HeardDays, requested_day
from voice_call_agent.booking_flow.step_outcomes import Step, StepOutcome
from voice_call_agent.conversation_content.content_loader import load_supported_contents

CONTENTS = load_supported_contents()
ALL = tuple(CONTENTS.values())
TODAY = date(2026, 10, 26)  # A Monday.
TUESDAY, NEXT_MONDAY, NEXT_TUESDAY = date(2026, 10, 27), date(2026, 11, 2), date(2026, 11, 3)
LOCALES = ["es", "en"]


class _Call:
    """One call, its turns said so far and the days the model asks for."""

    def __init__(self, locale: str = "es", today: date = TODAY) -> None:
        self.turns: list[str] = []
        self.content, self.today = CONTENTS[locale], today
        self.heard = HeardDays(lambda: " ".join(self.turns), ALL, turns=lambda: self.turns)

    def says(self, turn: str, **day: object) -> date | DayQuestion | StepOutcome:
        self.turns.append(turn)
        return self.asks(**day)

    def asks(self, **day: object) -> date | DayQuestion | StepOutcome:
        call = CheckAvailabilityArguments.model_validate({"service_id": "haircut"} | day)
        return requested_day(call, self.content, self.today, self.heard, ("shave",))

    def weekday(self, index: int) -> str:
        return self.content.booking_briefing.weekdays[index]

    def month(self, day: date) -> str:
        return self.content.booking_briefing.months[day.month - 1]

    def about(self, day: date) -> "_Call":
        """The caller names that date and the code settles it."""
        said = f"{day.day} {self.month(day)}"
        words = f"on the {said}" if self.content.locale == "en" else f"el {said}"
        assert self.says(words, day_number=day.day, month=self.month(day)) == day
        return self

    def then(self, index: int, words: str = "{}", **day: object) -> object:
        """A later turn with that weekday, the model passing it."""
        name = self.weekday(index)
        return self.says(words.format(name), weekday=name, **day)


def _coming(index: int, today: date) -> date:
    return today + timedelta(days=(index - today.weekday() - 1) % 7 + 1)


def _near(index: int, talked: date, today: date) -> date:
    day = talked - timedelta(days=talked.weekday()) + timedelta(days=index)
    return day if day > today else _coming(index, today)


CASES = list(product(LOCALES, range(7)))


@pytest.mark.parametrize(("locale", "index"), CASES)
@pytest.mark.parametrize(
    ("today", "talked"),
    [
        (TODAY, date(2026, 11, 4)),
        (TODAY, date(2026, 11, 7)),  # A Saturday.
        (TODAY, date(2026, 11, 8)),  # A Sunday.
        (date(2026, 10, 29), date(2026, 10, 31)),  # Part of that week is already past.
        (date(2026, 11, 24), date(2026, 12, 3)),  # The week starts in the month before.
        (date(2026, 12, 21), date(2027, 1, 1)),  # And in the year before.
    ],
)
def test_the_weekday_is_the_one_of_the_week_talked_about(
    locale: str, index: int, today: date, talked: date
) -> None:
    call = _Call(locale, today).about(talked)
    assert call.then(index) == _near(index, talked, today)


@pytest.mark.parametrize(("locale", "index"), CASES)
def test_with_no_day_talked_about_it_is_the_coming_one(locale: str, index: int) -> None:
    assert _Call(locale).then(index) == _coming(index, TODAY)


@pytest.mark.parametrize(
    ("locale", "words"),
    [
        ("es", "el {} de esta semana"),
        ("es", "esta semana, el {}"),
        ("es", "mejor este {}"),
        ("en", "{} this week"),
        ("en", "this {}"),
        ("en", "this coming {}"),
    ],
)
def test_this_week_said_is_the_coming_one(locale: str, words: str) -> None:
    assert _Call(locale).about(NEXT_MONDAY).then(1, words) == TUESDAY


@pytest.mark.parametrize(
    ("locale", "words"),
    [("es", "este, mejor el {}"), ("es", "no esta semana, el {}"), ("en", "like this, {}")],
)
def test_a_word_that_only_looks_like_this_week_keeps_the_week(locale: str, words: str) -> None:
    assert _Call(locale).about(NEXT_MONDAY).then(1, words) == NEXT_TUESDAY


@pytest.mark.parametrize(
    ("locale", "words"),
    [("es", "el {} de la próxima semana"), ("en", "{} of next week")],
)
def test_next_week_said_is_counted_from_today(locale: str, words: str) -> None:
    call = _Call(locale).about(date(2026, 11, 16))
    assert call.then(1, words, next_week=True) == NEXT_TUESDAY


@pytest.mark.parametrize("locale", LOCALES)
def test_the_flag_the_caller_never_said_takes_the_week_talked_about(locale: str) -> None:
    for talked in [NEXT_MONDAY, date(2026, 11, 16)]:
        call = _Call(locale).about(talked)
        assert call.then(1, next_week=True) == talked + timedelta(days=1)


@pytest.mark.parametrize("locale", LOCALES)
def test_the_flag_never_said_about_this_week_is_still_asked(locale: str) -> None:
    got = _Call(locale).about(date(2026, 10, 28)).then(1, next_week=True)
    assert got == DayQuestion(TUESDAY, NEXT_TUESDAY, "week_unclear")


def _going_back(locale: str, talked: date = NEXT_MONDAY) -> _Call:
    call = _Call(locale).about(TUESDAY).about(talked)
    got = call.then(1)
    assert got == DayQuestion(TUESDAY, talked + timedelta(days=1), "week_unclear")
    return call


ANSWERS = [
    ("es", "el primero", 0),
    ("es", "la segunda", 1),
    ("es", "el de esta semana", 0),
    ("es", "el 27", 0),
    ("en", "the first one", 0),
    ("en", "the second one", 1),
    ("en", "this week's", 0),
    ("en", "the twenty-seventh", 0),
]


@pytest.mark.parametrize(("locale", "answer", "pick"), ANSWERS)
def test_each_answer_to_going_back_is_taken_once(locale: str, answer: str, pick: int) -> None:
    call = _going_back(locale)
    expected = (TUESDAY, NEXT_TUESDAY)[pick]
    assert call.says(answer, weekday=call.weekday(1)) == expected
    assert call.says("ok", weekday=call.weekday(1)) == expected


@pytest.mark.parametrize(
    ("locale", "answer"), [("es", "el de la semana que viene"), ("en", "next week's")]
)
def test_next_weeks_answer_is_the_date_in_next_week(locale: str, answer: str) -> None:
    call = _going_back(locale)
    assert call.says(answer, weekday=call.weekday(1)) == NEXT_TUESDAY


@pytest.mark.parametrize(
    ("locale", "answer"), [("es", "el de la semana que viene"), ("en", "next week's")]
)
def test_next_weeks_answer_when_neither_date_is_next_week(locale: str, answer: str) -> None:
    call = _going_back(locale, date(2026, 11, 16))
    assert call.says(answer, weekday=call.weekday(1), next_week=True) == NEXT_TUESDAY


@pytest.mark.parametrize(("locale", "answer"), [("es", "el diecisiete"), ("en", "the seventeenth")])
def test_the_later_date_is_answered_by_its_number(locale: str, answer: str) -> None:
    call = _going_back(locale, date(2026, 11, 16))
    assert call.says(answer, weekday=call.weekday(1), day_number=17) == date(2026, 11, 17)


@pytest.mark.parametrize(("locale", "words"), [("es", "mejor el {}"), ("en", "actually {}")])
def test_the_model_passing_the_old_date_is_asked_with_the_near_day(locale: str, words: str) -> None:
    call = _Call(locale).about(NEXT_MONDAY)
    old = {"day_number": 2, "month": call.month(NEXT_MONDAY), "weekday": call.weekday(0)}
    got = call.says(words.format(call.weekday(1)), **old)
    assert got == DayQuestion(NEXT_MONDAY, NEXT_TUESDAY, "day_corrected")


@pytest.mark.parametrize("locale", LOCALES)
def test_a_change_of_time_only_keeps_the_date(locale: str) -> None:
    call = _Call(locale).about(TUESDAY).about(NEXT_TUESDAY)
    later = "a las tres" if locale == "es" else "at three"
    assert call.says(later, weekday=call.weekday(1)) == NEXT_TUESDAY


@pytest.mark.parametrize("locale", LOCALES)
def test_a_date_or_a_day_from_today_still_wins(locale: str) -> None:
    call = _Call(locale).about(NEXT_MONDAY)
    words = "mejor mañana" if locale == "es" else "tomorrow instead"
    assert call.says(words, relative_day="tomorrow") == TUESDAY
    call.about(date(2026, 11, 12))


@pytest.mark.parametrize("locale", LOCALES)
def test_another_service_is_not_moved(locale: str) -> None:
    call = _Call(locale).about(NEXT_MONDAY)
    assert call.then(1, service_id="shave") == TUESDAY


async def test_the_same_time_the_day_after_next_weeks_proposal_is_proposed_that_week() -> None:
    words = ["el lunes dos de noviembre a las once de la mañana"]
    call = await guarded_call()
    steps = _steps(call, caller_words=" ".join(words))
    steps._heard_days.caller_words = lambda: " ".join(words)
    named = {"service_id": "haircut", "start": "11:00", "client_name": "Ana Ejemplo"}
    first = await steps.check_availability(
        {**named, "weekday": "lunes", "day_number": 2, "month": "noviembre"}
    )
    assert first.result["day"] == NEXT_MONDAY.isoformat()
    call.caller_speaks()
    words.append("No, mejor el martes, a la misma hora.")
    await steps.change_request({})
    second = await steps.check_availability({**named, "weekday": "martes"})
    assert (second.next_step, second.result["day"]) == (Step.CONFIRM, NEXT_TUESDAY.isoformat())
    assert second.result["start"] == "11:00"
    assert [decision.outcome for decision in call.decisions] == ["proposed", "proposed"]


@pytest.mark.parametrize(("day", "status"), [(date(2026, 11, 1), "closed_day"), (NEXT_MONDAY, "")])
async def test_a_closed_day_still_sets_the_week(day: date, status: str) -> None:
    steps = _steps(await guarded_call())
    first = await steps.check_availability({"service_id": "haircut", "day_number": day.day})
    assert not status or first.result["status"] == status
    second = await steps.check_availability({"service_id": "haircut", "weekday": "viernes"})
    assert second.result["day"] == _near(4, day, TODAY).isoformat()


@pytest.mark.parametrize(
    ("locale", "said", "later"),
    [("es", "el {} de la semana que viene", "a las tres"), ("en", "{} next week", "at three")],
)
def test_next_week_said_in_an_earlier_turn_still_holds(locale: str, said: str, later: str) -> None:
    call = _Call(locale).about(date(2026, 11, 16))
    assert call.then(1, said, next_week=True) == NEXT_TUESDAY
    assert call.says(later, weekday=call.weekday(1), next_week=True) == NEXT_TUESDAY


@pytest.mark.parametrize(
    ("locale", "answer"), [("es", "no la próxima semana"), ("en", "not next week")]
)
def test_not_next_week_is_the_coming_one(locale: str, answer: str) -> None:
    for talked in [NEXT_MONDAY, date(2026, 11, 16)]:
        call = _going_back(locale, talked)
        assert call.says(answer, weekday=call.weekday(1)) == TUESDAY

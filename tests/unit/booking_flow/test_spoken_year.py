"""A day that is not in the current year is said with its year, and "today" is the day it is
asked, not the day the call started."""

from datetime import date, time

import pytest

from tests.practice_catalogs import TWO_BUSINESSES
from tests.unit.booking_flow.test_booking_graph import _functions, _run, _said
from tests.write_guard_fixtures import CALL_ID, EVERY_DAY_WORD, GuardedCall, guarded_call
from voice_call_agent.booking_flow.booking_graph import BookingGraph
from voice_call_agent.booking_flow.booking_steps import BookingSteps
from voice_call_agent.booking_flow.farewell import ANSWER_WAIT_SECS, Farewell
from voice_call_agent.booking_flow.step_outcomes import Step
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.conversation_content.spoken_moments import spoken_day

ES, EN = load_conversation_content("es"), load_conversation_content("en")
LATE_DECEMBER = date(2026, 12, 26)  # A Saturday: the next December 14 is in 2027.


def test_a_day_of_the_current_year_is_said_without_its_year() -> None:
    day = date(2026, 12, 28)
    assert spoken_day(ES, day, LATE_DECEMBER) == "lunes veintiocho de diciembre"
    assert spoken_day(EN, day, LATE_DECEMBER) == "Monday, December twenty-eighth"


def test_a_day_of_another_year_is_said_with_it_in_words() -> None:
    day = date(2027, 3, 5)
    assert spoken_day(ES, day, LATE_DECEMBER) == "viernes cinco de marzo de dos mil veintisiete"
    assert spoken_day(EN, day, LATE_DECEMBER) == "Friday, March fifth, twenty twenty-seven"


def _graph(call: GuardedCall, today: list[date]) -> BookingGraph:
    business = TWO_BUSINESSES.business("barbershop")
    steps = BookingSteps(
        call_id=CALL_ID,
        catalog=business.services,
        backend=call.backend,
        guard=call.guard,
        content=ES,
        weekly_hours=business.weekly_hours,
        today=lambda: today[0],
        caller_words=lambda: EVERY_DAY_WORD,
    )
    farewell = Farewell(
        content=ES,
        business_name=business.name,
        call_id=CALL_ID,
        watch=lambda _end: None,
        answer_wait_secs=ANSWER_WAIT_SECS,
    )
    return BookingGraph(steps=steps, content=ES, role="rol", greeting="Hola.", farewell=farewell)


@pytest.mark.parametrize(
    ("today", "day_number", "month", "said"),
    [
        (LATE_DECEMBER, 14, "diciembre", "de diciembre de dos mil veintisiete"),
        (LATE_DECEMBER, 4, "enero", "lunes cuatro de enero de dos mil veintisiete"),
        (date(2026, 10, 26), 15, "diciembre", "martes quince de diciembre"),
    ],
    ids=["past-december-day", "january-day", "same-year"],
)
async def test_the_free_times_the_read_back_and_the_booking_say_the_year_when_it_changes(
    today: date, day_number: int, month: str, said: str
) -> None:
    call = await guarded_call()
    graph = _graph(call, [today])
    check = _functions(graph.initial_node())["check_availability"]
    _, offer = await _run(check, service_id="haircut", day_number=day_number, month=month)
    assert offer is not None and offer.get("name") == Step.CHOOSE_TIME.value
    call.caller_speaks()
    select = _functions(offer)["select_start"]
    _, confirm = await _run(select, start=time(10, 0).isoformat(), client_name="Ana Ejemplo")
    assert confirm is not None and confirm.get("name") == Step.CONFIRM.value
    call.caller_speaks()
    _, booked = await _run(_functions(confirm)["confirm_booking"])
    assert booked is not None and booked.get("name") == Step.BOOKED.value
    for line in (_said(offer)[0], _said(confirm)[0], _said(booked)[0]):
        assert said in line
        assert ("dos mil" in line) == ("dos mil" in said)


async def test_today_is_the_day_the_function_runs_not_the_day_the_call_started() -> None:
    today = [date(2026, 10, 26)]
    graph = _graph(await guarded_call(), today)
    check = _functions(graph.initial_node())["check_availability"]
    today[0] = date(2026, 10, 27)  # The call crossed midnight.
    result, _ = await _run(check, service_id="haircut", relative_day="tomorrow")
    assert result["day"] == "2026-10-28"

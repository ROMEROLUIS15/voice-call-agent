"""A time the model passes counts only when the caller said it, in any loaded language, and the
words since have not replaced it; otherwise the code offers the free times, and a choice among
them is read from the caller's words (ADR 0019)."""

from datetime import date, time
from itertools import product

from tests.browser_peer import reported_error_codes
from tests.practice_catalogs import MONDAY, TWO_BUSINESSES
from tests.write_guard_fixtures import CALL_ID, GuardedCall, guarded_call
from voice_call_agent.booking_flow.booking_steps import BookingSteps
from voice_call_agent.booking_flow.step_outcomes import Step
from voice_call_agent.booking_flow.time_check import HeardTimes
from voice_call_agent.conversation_content.content_loader import load_supported_contents
from voice_call_agent.conversation_content.spoken_moments import spoken_time
from voice_call_agent.scheduling_backend.scheduling_models import OpeningHours

CONTENTS = load_supported_contents()
ALL = tuple(CONTENTS.values())
ES, EN = CONTENTS["es"], CONTENTS["en"]
HOURS = OpeningHours(opens=time(9), closes=time(18))
ALWAYS = OpeningHours(opens=time(0), closes=time(23, 59))
TUESDAY = "2026-10-27"


def _heard(
    start: time,
    *turns: str,
    hours: OpeningHours | None = HOURS,
    own: tuple[str, ...] = (),
    others: tuple[str, ...] = (),
) -> time | None:
    times = HeardTimes(lambda: " ".join(turns), lambda: turns, ALL)
    return times.requested(start, hours, own, others)


def test_every_time_the_code_itself_says_is_recognised() -> None:
    wrong = []
    for content, hour, minute in product(ALL, range(24), (0, 15, 30, 45)):
        moment = time(hour, minute)
        said = spoken_time(content, moment)
        if _heard(moment, said, hours=None) != moment:
            wrong.append((content.locale, said, moment))
    assert wrong == []


NATURAL: list[tuple[str, time]] = [
    ("10 am", time(10)),
    ("10 a.m. please", time(10)),
    ("10:30", time(10, 30)),
    ("half past ten", time(10, 30)),
    ("a quarter past ten", time(10, 15)),
    ("quarter to four", time(15, 45)),
    ("ten thirty", time(10, 30)),
    ("at three", time(15)),
    ("three works for me", time(15)),
    ("noon", time(12)),
    ("at 3 pm", time(15)),
    ("at 3pm", time(15)),
    ("eleven o'clock", time(11)),
    ("ten oh five", time(10, 5)),
    ("a las tres y media", time(15, 30)),
    ("cuatro menos cuarto", time(15, 45)),
    ("las quince horas", time(15)),
    ("al mediodía", time(12)),
    ("tres de la tarde", time(15)),
    ("a la una", time(13)),
    ("diez para las tres", time(14, 50)),
    ("a las diez y veinte", time(10, 20)),
    ("a las 4", time(16)),
    ("a las 11 de la mañana", time(11)),
    ("el martes 3 a las 4", time(16)),
    ("para el 27 a las 11:00", time(11)),
    ("tomorrow at 10", time(10)),
]


def test_the_ways_callers_say_a_time() -> None:
    assert [(said, at) for said, at in NATURAL if _heard(at, said) != at] == []


def test_a_number_that_is_not_a_time_is_not_one() -> None:
    for turn in [
        "el 3 de noviembre",
        "November 3",
        "el martes 10",
        "the 10th",
        "dura 15 minutos",
        "somos 3",
        "una cita",
        "one haircut",
        "quiero un corte",
        "for two hours",
    ]:
        for hour in (3, 10, 13, 14, 15):
            assert _heard(time(hour), turn) is None, (turn, hour)


def test_a_time_the_caller_did_not_say_is_not_used() -> None:
    with reported_error_codes() as codes:
        assert _heard(time(16), "a las tres de la tarde") is None
    assert codes == ["TIME_NOT_SAID"]
    assert _heard(time(15), "a las tres de la mañana") is None
    assert _heard(time(10, 0), "half past ten") is None


def test_a_bare_hour_open_both_halves_of_the_day_is_not_settled() -> None:
    assert _heard(time(10), "a las diez", hours=ALWAYS) is None
    assert _heard(time(10), "a las diez de la mañana", hours=ALWAYS) == time(10)
    assert _heard(time(22), "at ten at night", hours=HOURS) == time(22)  # Closed: said so.


def test_a_corrected_time_is_not_used() -> None:
    for turns in [
        ("a las tres... no, a las cuatro",),
        ("at three, no, at four",),
        ("a las tres", "mejor a las cuatro"),
        ("at three", "can we do four o'clock?"),
        ("a las tres", "a las tres no puedo"),
        ("at three", "not at three"),
    ]:
        assert _heard(time(15), *turns) is None, turns
    assert _heard(time(16), "a las tres... no, a las cuatro") == time(16)


def test_a_later_turn_about_something_else_keeps_the_time() -> None:
    for turns in [
        ("a las tres", "sí, el martes 27"),
        ("at three", "also a shave at five"),
        ("a las tres", "¿abren hasta las seis?"),
        ("at three", "my name is Ana Example"),
    ]:
        assert _heard(time(15), *turns) == time(15), turns


def test_a_time_said_for_another_service_does_not_count() -> None:
    turn = "a haircut at three and a shave at four"
    assert _heard(time(15), turn, own=("haircut",), others=("shave",)) == time(15)
    assert _heard(time(16), turn, own=("haircut",), others=("shave",)) is None
    assert _heard(time(16), turn, own=("shave",), others=("haircut",)) == time(16)


def _steps(call: GuardedCall, turns: list[str]) -> BookingSteps:
    business = TWO_BUSINESSES.business("barbershop")
    return BookingSteps(
        call_id=CALL_ID,
        catalog=business.services,
        backend=call.backend,
        guard=call.guard,
        content=ES,
        weekly_hours=business.weekly_hours,
        today=lambda: MONDAY,
        caller_words=lambda: " ".join(turns),
        day_languages=ALL,
        turns=lambda: turns,
    )


_HAIRCUT = {"service_id": "haircut", "day_number": date.fromisoformat(TUESDAY).day}


async def test_without_a_time_said_the_request_goes_on_to_the_free_times() -> None:
    steps = _steps(await guarded_call(), ["quiero un corte el 27"])
    outcome = await steps.check_availability({**_HAIRCUT, "start": "11:00"})
    assert (outcome.next_step, outcome.result["status"]) == (Step.CHOOSE_TIME, "choose_time")
    assert steps.slot is None and steps.choice is not None and steps.choice.taken is None


async def _offered(*answers: str) -> tuple[BookingSteps, GuardedCall, list[str]]:
    call = await guarded_call()
    turns = ["quiero un corte el 27"]
    steps = _steps(call, turns)
    await steps.check_availability(_HAIRCUT)
    for answer in answers:
        call.turns[0] += 1
        turns.append(answer)
    return steps, call, turns


async def test_a_choice_by_place_is_resolved_from_the_offered_times() -> None:
    for content, (name, place) in product(
        ALL, [("earliest", 0), ("second", 1), ("third", 2), ("latest", -1)]
    ):
        for phrase in getattr(content.booking_briefing.time_words, name):
            steps, _, _ = await _offered(phrase)
            assert steps.choice is not None
            expected = steps.choice.starts[place]
            outcome = await steps.select_start({"start": "03:00"})  # Whatever the model says.
            assert outcome.next_step is Step.NAME, phrase
            assert steps.slot is not None and steps.slot.start == expected, phrase


async def test_a_time_the_caller_did_not_choose_keeps_them_choosing() -> None:
    for answer in ["sí", "that one", "esa", "not the first one", "a las cuatro"]:
        steps, _, _ = await _offered(answer)
        outcome = await steps.select_start({"start": "11:00"})
        assert (outcome.next_step, outcome.result["status"]) == (Step.CHOOSE_TIME, "time_not_said")
        assert steps.slot is None


async def test_that_one_is_the_only_time_offered() -> None:
    steps, _, turns = await _offered("that one")
    choice = steps.choice
    assert choice is not None
    times = HeardTimes(lambda: " ".join(turns), lambda: turns, ALL)
    only = type(choice)(**{**vars(choice), "starts": [time(11)]})
    assert times.chosen(time(15), only, (), ()) == time(11)


async def test_the_time_chosen_among_those_offered_is_taken() -> None:
    steps, _, _ = await _offered("a las once")
    outcome = await steps.select_start({"start": "11:00"})
    assert outcome.next_step is Step.NAME


def test_a_change_of_service_keeps_the_time_said_for_the_first() -> None:
    turns = ("a haircut at three", "make it a shave instead")
    assert _heard(time(15), *turns, own=("shave",), others=("haircut",)) == time(15)


def test_a_limit_or_a_choice_between_two_is_not_a_time_said() -> None:
    for turns in [
        ("después de las tres",),
        ("antes de las tres",),
        ("a partir de las tres",),
        ("entre las tres y las cuatro",),
        ("como a las tres o a las cuatro",),
        ("a las tres o cuatro de la tarde",),
        ("after three",),
        ("before three",),
        ("between three and four",),
        ("at three or at four",),
        ("a las tres", "mejor después de las cinco"),
    ]:
        for hour in (15, 16):
            assert _heard(time(hour), *turns) is None, (turns, hour)
    assert _heard(time(10, 15), "a quarter after ten") == time(10, 15)
    assert _heard(time(15), "después del corte, a las tres") == time(15)

"""A caller who asks for the free times again, for others or for a part of the day: the code says
them from the starts already offered, never the model (ADR 0019)."""

from datetime import time
from typing import Any

import pytest
from pipecat.flows import NodeConfig

from tests.practice_catalogs import MONDAY, TWO_BUSINESSES
from tests.unit.booking_flow.test_booking_graph import _functions, _run, _said
from tests.write_guard_fixtures import CALL_ID, TUESDAY, GuardedCall, guarded_call
from voice_call_agent.booking_flow.booking_graph import BookingGraph
from voice_call_agent.booking_flow.booking_state import TimeChoice
from voice_call_agent.booking_flow.booking_steps import BookingSteps
from voice_call_agent.booking_flow.farewell import ANSWER_WAIT_SECS, Farewell
from voice_call_agent.booking_flow.step_outcomes import Step
from voice_call_agent.conversation_content.content_loader import (
    load_conversation_content,
    load_supported_contents,
)
from voice_call_agent.conversation_content.spoken_moments import day_part
from voice_call_agent.scheduling_backend.scheduling_models import OpeningHours

SHOP = TWO_BUSINESSES.business("barbershop")
ES = load_conversation_content("es")
EN = load_conversation_content("en")
# Six ranges every half hour; the third one crosses noon.
STARTS = [time(9, 0), time(9, 30), time(10, 30), time(11, 30), time(12, 0), time(12, 30)]
STARTS += [time(13, 0), time(14, 0), time(15, 0), time(16, 30), time(17, 0)]
FIRST_FOUR = (
    "entre las nueve de la mañana y las nueve y media de la mañana, a las diez y media de la "
    "mañana, entre las once y media de la mañana y la una de la tarde y a las dos de la tarde"
)
REST = "a las tres de la tarde y entre las cuatro y media de la tarde y las cinco de la tarde"


def _offer(times: str, *, reason: str = "") -> str:
    return (
        f"{reason}El martes veintisiete de octubre la cita puede empezar {times}. "
        "¿A qué hora sería?"
    )


class _Call:
    """A call at the choose_time step, with the caller's turns it has heard."""

    def __init__(self, guarded: GuardedCall, starts: list[time], locale: str) -> None:
        self.guarded = guarded
        self.turns: list[str] = []
        content = load_conversation_content(locale)
        self.steps = BookingSteps(
            call_id=CALL_ID,
            catalog=SHOP.services,
            backend=guarded.backend,
            guard=guarded.guard,
            content=content,
            weekly_hours=SHOP.weekly_hours,
            today=lambda: MONDAY,
            caller_words=lambda: self.turns[-1] if self.turns else "",
            day_languages=tuple(load_supported_contents().values()),
            turns=lambda: self.turns,
        )
        farewell = Farewell(
            content=content,
            business_name="Barbería Uno",
            call_id=CALL_ID,
            watch=lambda _end: None,
            answer_wait_secs=ANSWER_WAIT_SECS,
        )
        self.graph = BookingGraph(
            steps=self.steps, content=content, role="", greeting="", farewell=farewell
        )
        hours = OpeningHours(opens=time(9, 0), closes=time(21, 0))
        service = SHOP.services[0]
        self.steps.choice = TimeChoice(service, TUESDAY, starts, None, 0, hours)
        self.node = self.graph.node(Step.CHOOSE_TIME)

    def says(self, words: str) -> None:
        self.turns.append(words)
        self.guarded.caller_speaks()

    async def asks(self, **arguments: Any) -> str:
        self.says("...")
        function = _functions(self.node)["say_free_times"]
        result, node = await _run(function, **arguments)
        assert result == {"status": "times_said"}
        assert node is not None and node.get("name") == Step.CHOOSE_TIME.value
        assert node.get("respond_immediately") is False
        self.node = node
        [line] = _said(node)
        return line


async def _call(starts: list[time] = STARTS, locale: str = "es") -> _Call:
    return _Call(await guarded_call(), starts, locale)


def _task(node: NodeConfig) -> str:
    [task] = node.get("task_messages", [])
    return str(task["content"])


async def test_a_short_list_is_just_repeated() -> None:
    call = await _call([time(15, 0), time(15, 30)])
    said = _offer("entre las tres de la tarde y las tres y media de la tarde")
    assert _said(call.node) == [said]
    assert await call.asks() == said
    assert await call.asks() == said


async def test_the_ranges_not_said_yet_come_next_and_then_it_starts_over() -> None:
    call = await _call()
    first = _offer(f"{FIRST_FOUR}, entre otras")
    assert _said(call.node) == [first]
    assert await call.asks() == _offer(f"{REST}, entre otras")
    assert await call.asks() == first
    assert await call.asks() == _offer(f"{REST}, entre otras")


@pytest.mark.parametrize(
    ("part", "times"),
    [
        (
            "morning",
            "entre las nueve de la mañana y las nueve y media de la mañana, a las diez y media "
            "de la mañana y a las once y media de la mañana",
        ),
        (
            "afternoon",
            "entre las doce del mediodía y la una de la tarde, a las dos de la tarde, a las tres "
            "de la tarde y entre las cuatro y media de la tarde y las cinco de la tarde",
        ),
        (
            "Tarde",
            "entre las doce del mediodía y la una de la tarde, a las dos de la tarde, a las tres "
            "de la tarde y entre las cuatro y media de la tarde y las cinco de la tarde",
        ),
    ],
)
async def test_a_part_of_the_day_says_only_its_starts(part: str, times: str) -> None:
    call = await _call()
    assert await call.asks(part_of_day=part) == _offer(times)


async def test_the_evening_is_where_the_locale_says_it_is() -> None:
    starts = [time(17, 30), time(18, 0), time(19, 30), time(20, 0)]
    spanish = await _call(starts)
    assert await spanish.asks(part_of_day="noche") == _offer("a las ocho de la noche")
    english = await _call(starts, "en")
    line = await english.asks(part_of_day="evening")
    assert "six in the evening" in line and "eight in the evening" in line
    assert "five thirty" not in line


async def test_a_part_with_more_ranges_than_are_said_goes_on_with_the_rest() -> None:
    starts = [time(9, 0), time(9, 15)]  # Every quarter hour.
    starts += [time(hour, 0) for hour in (13, 15, 17, 19)] + [time(19, 45)]
    call = await _call(starts)
    first = await call.asks(part_of_day="afternoon")
    assert first.count("de la tarde") == 4 and "entre otras" in first
    second = await call.asks(part_of_day="afternoon")
    assert "ocho menos" not in second
    assert "a las siete y cuarenta y cinco de la tarde, entre otras" in second


async def test_an_empty_part_is_said_with_the_times_there_are() -> None:
    call = await _call([time(9, 0), time(9, 30)])
    assert await call.asks(part_of_day="evening") == _offer(
        "entre las nueve de la mañana y las nueve y media de la mañana",
        reason="Por la noche no queda ninguna hora libre. ",
    )


async def test_an_english_call_says_them_in_english() -> None:
    call = await _call([time(9, 0), time(9, 30), time(15, 0)], "en")
    assert await call.asks(part_of_day="tarde") == (
        "On Tuesday, October twenty-seventh the appointment can start at three in the "
        "afternoon. What time would you like?"
    )
    assert (await call.asks(part_of_day="evening")).startswith(
        "There are no free times in the evening. On Tuesday"
    )


async def test_the_reason_of_a_refused_time_is_not_repeated() -> None:
    call = await _call([time(15, 0), time(15, 30)])
    call.says("A las ocho de la mañana.")
    refused, node = await _run(_functions(call.node)["select_start"], start="08:00")
    assert refused["status"] == "not_offered" and node is not None
    assert _said(node)[0].startswith("A las ocho de la mañana no se atiende")
    call.node = node
    assert await call.asks() == _offer("entre las tres de la tarde y las tres y media de la tarde")


async def test_an_unknown_part_is_an_invalid_argument() -> None:
    call = await _call()
    call.says("...")
    result, node = await _run(_functions(call.node)["say_free_times"], part_of_day="later")
    assert result == {"status": "invalid_arguments", "fields": ["part_of_day"]} and node is None
    result, node = await _run(_functions(call.node)["say_free_times"], business_id="x")
    assert result["status"] == "invalid_arguments" and node is None


async def test_it_is_only_offered_while_a_time_is_chosen() -> None:
    call = await _call()
    for step in Step:
        offered = "say_free_times" in _functions(call.graph.node(step))
        assert offered is (step is Step.CHOOSE_TIME)


async def test_it_reads_nothing_from_the_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    call = await _call()

    async def refused(*_arguments: object) -> None:
        raise AssertionError("no request")

    monkeypatch.setattr(call.guarded.backend, "availability", refused)
    await call.asks()
    await call.asks(part_of_day="morning")


async def test_no_time_is_chosen_in_the_turn_that_asked_for_them() -> None:
    call = await _call()
    await call.asks()
    result, _ = await _run(_functions(call.node)["select_start"], start="15:00")
    assert result == {"status": "waiting_for_the_choice"}


@pytest.mark.parametrize(
    ("words", "start"),
    [
        ("A las tres de la tarde.", "15:00"),  # Inside the part asked for.
        ("A las nueve de la mañana.", "09:00"),  # Outside it: still offered.
    ],
)
async def test_every_offered_start_stays_choosable(words: str, start: str) -> None:
    call = await _call()
    await call.asks(part_of_day="afternoon")
    call.says(words)
    result, _ = await _run(_functions(call.node)["select_start"], start=start)
    assert result == {"status": "selected", "start": start}


async def test_the_first_one_is_the_first_of_the_times_just_said() -> None:
    call = await _call()
    await call.asks(part_of_day="afternoon")
    call.says("La primera.")
    result, _ = await _run(_functions(call.node)["select_start"], start="12:00")
    assert result == {"status": "selected", "start": "12:00"}


async def test_asking_for_the_times_is_neither_a_stall_nor_progress() -> None:
    call = await _call()
    for _ in range(2):
        call.says("A las ocho de la mañana.")
        _, node = await _run(_functions(call.node)["select_start"], start="08:00")
        assert node is not None and node.get("name") == Step.CHOOSE_TIME.value
        call.node = node
    for _ in range(3):
        await call.asks()
    call.says("A las ocho de la mañana.")
    _, node = await _run(_functions(call.node)["select_start"], start="08:00")
    assert node is not None and node.get("name") == Step.OFFER_WAY_OUT.value


async def test_a_change_of_language_says_the_last_answer_in_the_new_one() -> None:
    call = await _call()
    await call.asks(part_of_day="morning")
    call.graph.use_content(EN, "")
    [line] = _said(call.graph.resumed())
    assert line == (
        "On Tuesday, October twenty-seventh the appointment can start between nine in the "
        "morning and nine thirty in the morning, at ten thirty in the morning and at eleven "
        "thirty in the morning. What time would you like?"
    )


@pytest.mark.parametrize("content", [ES, EN], ids=["es", "en"])
async def test_the_task_forbids_the_model_to_say_the_times(content: Any) -> None:
    task = content.booking_flow.tasks.choose_time
    assert "say_free_times" in task and "{free_times}" in task
    assert "respóndele con estos tramos" not in task and "answer with these ranges" not in task
    labels = {label for _, label in content.spoken_moments.day_parts}
    for texts in content.booking_flow.choices.parts_of_day.values():
        assert set(texts.day_parts) <= labels
    assert day_part(content, time(11, 30)) in labels
    assert "say_free_times" in _task((await _call(locale=content.locale)).node)

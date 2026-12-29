"""The booking graph switched to the caller's language: every node built after the switch, and
every line the code says, comes from the new locale's content (bilingual calls)."""

from collections.abc import Callable
from datetime import date, timedelta
from functools import partial
from typing import Any, cast

from pipecat.flows import FlowManager, FlowsFunctionSchema, NodeConfig

from tests.practice_catalogs import MONDAY, TWO_BUSINESSES
from tests.write_guard_fixtures import CALL_ID, TUESDAY, GuardedCall, guarded_call
from voice_call_agent.booking_flow.booking_graph import BookingGraph
from voice_call_agent.booking_flow.booking_steps import BookingSteps
from voice_call_agent.booking_flow.farewell import ANSWER_WAIT_SECS, Farewell
from voice_call_agent.booking_flow.step_outcomes import Step
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.practice_schedule.in_memory_schedule import InMemorySchedule
from voice_call_agent.scheduling_backend.scheduling_models import AvailabilityResult
from voice_call_agent.scheduling_backend.scheduling_port import SchedulingBackend

SPANISH, ENGLISH = load_conversation_content("es"), load_conversation_content("en")
_BRIEFING = ENGLISH.booking_briefing
ENGLISH_DAY_WORDS = ", ".join(
    [
        "también",
        "also",
        *_BRIEFING.weekdays,
        *(str(number) for number in range(1, 32)),
        "15:30",
        "11:00",
    ]
)


def _graph(call: GuardedCall, backend: SchedulingBackend | None = None) -> BookingGraph:
    business = TWO_BUSINESSES.business("barbershop")
    steps = BookingSteps(
        call_id=CALL_ID,
        catalog=business.services,
        backend=backend or call.backend,
        guard=call.guard,
        content=SPANISH,
        weekly_hours=business.weekly_hours,
        today=lambda: MONDAY,
        caller_words=lambda: ENGLISH_DAY_WORDS,
    )
    return BookingGraph(
        steps=steps,
        content=SPANISH,
        role="rol",
        greeting="Hola, Barbería Uno.",
        farewell=Farewell(
            content=SPANISH,
            business_name="Barbería Uno",
            call_id=CALL_ID,
            watch=lambda _end: None,
            answer_wait_secs=ANSWER_WAIT_SECS,
        ),
    )


def _functions(node: NodeConfig) -> dict[str, FlowsFunctionSchema]:
    return {f.name: f for f in node.get("functions", []) if isinstance(f, FlowsFunctionSchema)}


def _task(node: NodeConfig) -> str:
    [task] = node.get("task_messages", [])
    return str(task["content"])


def _said(node: NodeConfig) -> list[str]:
    return [action["text"] for action in node.get("pre_actions", []) if "text" in action]


async def _run(function: FlowsFunctionSchema, **arguments: Any) -> tuple[Any, NodeConfig | None]:
    result: tuple[Any, NodeConfig | None] = await function.handler(
        arguments, FlowManager.__new__(FlowManager)
    )  # type: ignore[call-arg]
    return result


async def test_the_current_task_is_the_request_until_the_call_moves_on() -> None:
    graph = _graph(await guarded_call())
    graph.initial_node()
    assert graph.current_task() == SPANISH.booking_flow.tasks.request
    graph.use_content(ENGLISH, "role")
    assert graph.current_task() == ENGLISH.booking_flow.tasks.request


async def test_after_the_switch_the_nodes_and_the_codes_lines_are_in_the_new_language() -> None:
    graph = _graph(await guarded_call())
    graph.use_content(ENGLISH, "role")
    initial = graph.initial_node()
    assert initial.get("role_message") == "role"
    assert _task(initial) == ENGLISH.booking_flow.tasks.request
    check = _functions(initial)["check_availability"]
    sunday = (TUESDAY + timedelta(days=5)).day
    _, closed = await _run(check, service_id="haircut", day_number=sunday)
    assert closed is not None
    [said] = _said(closed)
    assert said.startswith("We are closed on Sunday")  # The steps' lines switched too.
    _, choose = await _run(check, service_id="haircut", day_number=TUESDAY.day)
    assert choose is not None and choose.get("name") == Step.CHOOSE_TIME.value
    assert _task(choose).startswith("Your task now")
    assert graph.current_task() == _task(choose)
    _, name = await _run(check, service_id="haircut", day_number=TUESDAY.day, start="15:30")
    assert name is not None
    _, confirm = await _run(_functions(name)["propose_booking"], client_name="Ana Example")
    assert confirm is not None and confirm.get("name") == Step.CONFIRM.value
    assert _task(confirm) == ENGLISH.booking_flow.tasks.confirm
    assert _said(confirm)[-1] == ENGLISH.read_back_question


async def test_the_way_out_speaks_the_new_language() -> None:
    graph = _graph(await guarded_call())
    graph.use_content(ENGLISH, "role")
    check = _functions(graph.initial_node())["check_availability"]
    for _ in range(3):  # Three services the business does not offer: the way out.
        _, node = await _run(check, service_id="massage", day_number=TUESDAY.day)
    assert node is not None and node.get("name") == Step.OFFER_WAY_OUT.value
    assert _said(node) == [ENGLISH.offer_way_out]


async def test_an_english_call_names_each_service_in_english_from_the_times_to_the_read_back() -> (
    None
):
    graph = _graph(await guarded_call())
    graph.use_content(ENGLISH, "role")
    check = _functions(graph.initial_node())["check_availability"]
    _, choose = await _run(check, service_id="haircut", day_number=TUESDAY.day)
    assert choose is not None and "For Haircut on Tuesday" in _task(choose)
    _, name = await _run(check, service_id="haircut", day_number=TUESDAY.day, start="15:30")
    assert name is not None and _task(name).startswith("Your task now: the name. Haircut is free")
    result, confirm = await _run(_functions(name)["propose_booking"], client_name="Ana Example")
    assert result["service"] == "Haircut"  # What the model is told was proposed.
    assert confirm is not None and _said(confirm)[0].startswith("To confirm: Haircut, on Tuesday")


async def test_an_english_call_says_the_original_name_of_a_service_without_an_english_one() -> None:
    call = await guarded_call()
    graph = _graph(call)
    graph.use_content(ENGLISH, "role")
    check = _functions(graph.initial_node())["check_availability"]
    said = {"day_number": TUESDAY.day, "start": "11:00"}
    await _run(check, service_id="full", client_name="Ana Example", **said)
    queued, confirm = await _run(check, service_id="haircut", **said)
    assert (queued["service"], queued["after"]) == ("Haircut", "Corte y barba")
    assert confirm is not None
    assert _said(confirm)[0] == (
        "To confirm: Corte y barba, on Tuesday, October twenty-seventh, at eleven in the morning, "
        "under the name Ana Example. Then we go on with haircut."
    )
    call.caller_speaks()
    booked, node = await _run(_functions(graph.node(Step.CONFIRM))["confirm_booking"])
    assert booked["next_service"] == "Haircut" and node is not None
    assert _said(node)[0].startswith(
        "All set, the corte y barba appointment is booked for Tuesday, October twenty-seventh, "
        "at eleven in the morning. Now, the haircut appointment. To confirm: Haircut,"
    )


async def test_a_spanish_call_keeps_the_spanish_names_of_services_with_an_english_one() -> None:
    graph = _graph(await guarded_call())
    check = _functions(graph.initial_node())["check_availability"]
    said = {"day_number": TUESDAY.day, "start": "11:00"}
    result, confirm = await _run(check, service_id="haircut", client_name="Ana Ejemplo", **said)
    assert result["service"] == "Corte" and confirm is not None
    assert _said(confirm)[0].startswith("Para confirmar: Corte, el martes")


async def test_a_switch_at_the_confirm_step_keeps_the_proposal_and_names_it_anew() -> None:
    call = await guarded_call()
    graph = _graph(call)
    check = _functions(graph.initial_node())["check_availability"]
    said = {"day_number": TUESDAY.day, "start": "11:00"}
    _, confirm = await _run(check, service_id="haircut", client_name="Ana Example", **said)
    assert confirm is not None and confirm.get("name") == Step.CONFIRM.value
    graph.use_content(ENGLISH, "role")
    assert graph.current_task() == ENGLISH.booking_flow.tasks.confirm
    assert await call.backend.upcoming_appointments(CALL_ID) == []  # The switch writes nothing.
    again = graph.node(Step.CONFIRM)  # Read back anew, were the last one spoken over.
    assert _said(again)[0].startswith("To confirm: Haircut, on Tuesday")
    call.caller_speaks()
    result, _ = await _run(_functions(again)["confirm_booking"])
    assert result["status"] == "booked"
    assert len(await call.backend.upcoming_appointments(CALL_ID)) == 1


async def test_a_switch_while_a_function_runs_moves_its_result_to_the_new_language() -> None:
    switch: list[Callable[[], None]] = []

    class _SwitchingBackend:
        def __init__(self, practice: InMemorySchedule) -> None:
            self._practice = practice

        def __getattr__(self, name: str) -> Any:  # Any: the port's other methods, untouched.
            return getattr(self._practice, name)

        async def availability(
            self, call_id: str, service_id: str, day: date
        ) -> AvailabilityResult:
            switch[0]()  # The caller's turn lands while the backend is being read.
            return await self._practice.availability(call_id, service_id, day)

    call = await guarded_call()
    graph = _graph(call, backend=cast(SchedulingBackend, _SwitchingBackend(call.backend)))
    switch.append(partial(graph.use_content, ENGLISH, "role"))
    check = _functions(graph.initial_node())["check_availability"]
    _, choose = await _run(check, service_id="haircut", day_number=TUESDAY.day)
    assert choose is not None and _task(choose).startswith("Your task now")
    assert _said(choose)[0].startswith("On Tuesday")

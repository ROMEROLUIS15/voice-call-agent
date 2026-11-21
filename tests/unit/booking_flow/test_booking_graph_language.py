"""The booking graph switched to the caller's language: every node built after the switch, and
every line the code says, comes from the new locale's content (bilingual calls)."""

from datetime import timedelta
from typing import Any

from pipecat.flows import FlowManager, FlowsFunctionSchema, NodeConfig

from tests.practice_catalogs import MONDAY, TWO_BUSINESSES
from tests.write_guard_fixtures import CALL_ID, TUESDAY, GuardedCall, guarded_call
from voice_call_agent.booking_flow.booking_graph import BookingGraph
from voice_call_agent.booking_flow.booking_steps import BookingSteps
from voice_call_agent.booking_flow.step_outcomes import Step
from voice_call_agent.conversation_content.content_loader import load_conversation_content

SPANISH, ENGLISH = load_conversation_content("es"), load_conversation_content("en")
_BRIEFING = ENGLISH.booking_briefing
ENGLISH_DAY_WORDS = " ".join([*_BRIEFING.weekdays, *(str(number) for number in range(1, 32))])


def _graph(call: GuardedCall) -> BookingGraph:
    business = TWO_BUSINESSES.business("barbershop")
    steps = BookingSteps(
        call_id=CALL_ID,
        catalog=business.services,
        backend=call.backend,
        guard=call.guard,
        content=SPANISH,
        weekly_hours=business.weekly_hours,
        today=MONDAY,
        caller_words=lambda: ENGLISH_DAY_WORDS,
    )
    return BookingGraph(steps=steps, content=SPANISH, role="rol", greeting="Hola, Barbería Uno.")


def _functions(node: NodeConfig) -> dict[str, FlowsFunctionSchema]:
    return {f.name: f for f in node.get("functions", []) if isinstance(f, FlowsFunctionSchema)}


def _task(node: NodeConfig) -> str:
    [task] = node.get("task_messages", [])
    return str(task["content"])


def _said(node: NodeConfig) -> list[str]:
    return [action["text"] for action in node.get("pre_actions", [])]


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

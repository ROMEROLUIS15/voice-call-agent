"""A caller who asks for the other language gets it in the same call, which goes on from the step
it is on, keeping what was chosen (ADR 0021): at the request step the model answers from the
conversation; at every other one the code says that step's line."""

from typing import Any, cast

import pytest
from pipecat.flows import NO_RESPONSE, FlowManager, FlowsFunctionSchema
from pipecat.frames.frames import TTSSpeakFrame

from tests.practice_catalogs import TWO_BUSINESSES
from tests.unit.booking_flow.test_booking_graph_language import (
    ENGLISH,
    SPANISH,
    _functions,
    _graph,
    _run,
    _said,
)
from tests.write_guard_fixtures import CALL_ID, TUESDAY, GuardedCall, guarded_call
from voice_call_agent.booking_flow.booking_graph import BookingGraph
from voice_call_agent.booking_flow.language_request import LanguageAnswer, language_function
from voice_call_agent.booking_flow.step_outcomes import Step
from voice_call_agent.conversation_content.content_loader import ConversationContent

CONTENTS = {"es": SPANISH, "en": ENGLISH}
TO = ["en", "es"]
_SLOT = {"day_number": TUESDAY.day, "start": "11:00"}


class _Manager:
    def __init__(self) -> None:
        self.frames: list[Any] = []
        self.worker = self

    async def queue_frame(self, frame: object) -> None:
        self.frames.append(frame)


async def _ask(
    graph: BookingGraph, to: str, answer: LanguageAnswer = LanguageAnswer.MOVED
) -> tuple[_Manager, Any, Any]:
    """The model calls the function; `answer` is what the language lock made of the request."""

    async def change(requested: str) -> LanguageAnswer:
        if answer is LanguageAnswer.MOVED:
            graph.use_content(CONTENTS[requested], "role")
        return answer

    manager = _Manager()
    function: FlowsFunctionSchema = language_function(change, graph)
    result, node = await function.handler({"language": to}, cast(FlowManager, manager))  # type: ignore[call-arg]
    return manager, result, node


async def _at(step: Step, call: GuardedCall, start: str) -> BookingGraph:
    """A call in the `start` language that reached `step`."""
    graph = _graph(call)
    graph.use_content(CONTENTS[start], "role")
    check = _functions(graph.initial_node())["check_availability"]
    if step is Step.REQUEST:
        return graph
    if step is Step.CHOOSE_TIME:
        await _run(check, service_id="haircut", day_number=TUESDAY.day)
    elif step is Step.NAME:
        await _run(check, service_id="haircut", **_SLOT)
    else:
        await _run(check, service_id="haircut", client_name="Ana Example", **_SLOT)
    if step is Step.BOOKED:
        call.caller_speaks()
        await _run(_functions(graph.node(Step.CONFIRM))["confirm_booking"])
    return graph


def _line(content: ConversationContent, step: Step) -> str:
    """How the line the code says on resuming `step` starts."""
    service = "Haircut" if content.locale == "en" else "Corte"
    lines = {
        Step.CHOOSE_TIME: "On Tuesday" if content.locale == "en" else "El martes",
        Step.NAME: content.name_ask,
        Step.CONFIRM: content.read_back.split("{")[0] + service,
        Step.BOOKED: content.anything_else,
    }
    return lines[step]


def _other(locale: str) -> str:
    return {"es": "en", "en": "es"}[locale]


@pytest.mark.parametrize("to", TO)
@pytest.mark.parametrize("step", [Step.CHOOSE_TIME, Step.NAME, Step.CONFIRM, Step.BOOKED])
async def test_the_code_goes_on_from_the_step_in_the_language_asked_for(
    step: Step, to: str
) -> None:
    call = await guarded_call()
    graph = await _at(step, call, _other(to))
    booked_before = await call.backend.upcoming_appointments(CALL_ID)
    _, result, node = await _ask(graph, to)
    assert result["status"] == "language_changed"
    assert node is not None and node.get("name") == step.value
    assert node.get("respond_immediately") is False  # The code speaks, not the model.
    assert _said(node)[0].startswith(_line(CONTENTS[to], step)), _said(node)
    if step is Step.CONFIRM:
        assert _said(node)[-1] == CONTENTS[to].read_back_question
    if step is Step.BOOKED:  # The booking is never said or made again.
        assert _said(node) == [CONTENTS[to].anything_else]
    assert await call.backend.upcoming_appointments(CALL_ID) == booked_before


@pytest.mark.parametrize("to", TO)
async def test_at_the_request_step_the_model_answers_at_once_in_the_new_language(to: str) -> None:
    graph = await _at(Step.REQUEST, await guarded_call(), _other(to))
    _, _, node = await _ask(graph, to)
    assert node is not None and node.get("name") == Step.REQUEST.value
    assert node.get("respond_immediately") is True  # What was asked is not asked again.
    assert _said(node) == []
    [task] = node["task_messages"]
    assert task["content"] == CONTENTS[to].booking_flow.tasks.request


@pytest.mark.parametrize("to", TO)
async def test_at_the_confirm_step_only_a_later_yes_books_and_only_once(to: str) -> None:
    call = await guarded_call()
    graph = await _at(Step.CONFIRM, call, _other(to))
    _, _, node = await _ask(graph, to)
    assert node is not None
    assert await call.backend.upcoming_appointments(CALL_ID) == []
    call.caller_speaks()
    result, _ = await _run(_functions(node)["confirm_booking"])
    assert result["status"] == "booked"
    assert len(await call.backend.upcoming_appointments(CALL_ID)) == 1


async def test_the_waiting_services_are_kept_and_named_in_the_new_language() -> None:
    call = await guarded_call()
    graph = await _at(Step.CHOOSE_TIME, call, "es")
    check = _functions(graph.node(Step.CHOOSE_TIME))["check_availability"]
    await _run(check, service_id="full", in_addition=True, **_SLOT)
    _, confirm = await _run(check, service_id="haircut", client_name="Ana Example", **_SLOT)
    assert confirm is not None
    _, _, again = await _ask(graph, "en")
    assert again is not None
    assert "Then we go on with corte y barba." in _said(again)[0]


@pytest.mark.parametrize("to", TO)
async def test_an_unsupported_language_is_answered_by_the_code_and_the_call_stays(to: str) -> None:
    call = await guarded_call()
    start = _other(to)
    graph = await _at(Step.NAME, call, start)
    manager, result, node = await _ask(graph, "fr", LanguageAnswer.UNSUPPORTED)
    assert result["status"] == "unsupported_language" and node is NO_RESPONSE
    [spoken] = manager.frames
    assert isinstance(spoken, TTSSpeakFrame)
    assert spoken.text == CONTENTS[start].language_unsupported
    assert graph.current_task().startswith(CONTENTS[start].booking_flow.tasks.name[:20])


async def test_the_language_already_in_use_changes_nothing_and_is_no_stall() -> None:
    call = await guarded_call()
    graph = _graph(call)
    check = _functions(graph.initial_node())["check_availability"]
    unknown = {"service_id": "massage", "day_number": TUESDAY.day}
    await _run(check, **unknown)
    await _run(check, **unknown)
    for _ in range(3):
        manager, result, node = await _ask(graph, "es", LanguageAnswer.SAME)
        assert (node, manager.frames) == (None, [])
        assert result["status"] == "already_in_that_language"
    _, third = await _run(check, **unknown)  # Still the third stall: nothing was counted anew.
    assert third is not None and third.get("name") == Step.OFFER_WAY_OUT.value


@pytest.mark.parametrize("arguments", [{}, {"language": "en", "business_id": "other"}])
async def test_the_function_refuses_arguments_it_does_not_take(arguments: dict[str, str]) -> None:
    graph = _graph(await guarded_call())
    asked: list[str] = []

    async def change(requested: str) -> LanguageAnswer:
        asked.append(requested)
        return LanguageAnswer.MOVED

    function = language_function(change, graph)
    result, node = await function.handler(arguments, cast(FlowManager, _Manager()))  # type: ignore[call-arg]
    assert result["status"] == "invalid_arguments" and node is None and asked == []


def test_the_function_takes_a_language_and_nothing_about_the_business() -> None:
    async def change(_requested: str) -> LanguageAnswer:
        return LanguageAnswer.SAME

    function = language_function(change, cast(BookingGraph, None))
    assert list(function.properties) == ["language"] and function.required == ["language"]
    assert "enum" not in function.properties["language"]
    assert not {s.id for s in TWO_BUSINESSES.business("barbershop").services} & set(
        function.description.split()
    )


async def test_a_yes_in_the_same_response_as_the_request_is_not_to_the_new_read_back() -> None:
    armed: list[str] = []
    call = await guarded_call(read_back_missed=lambda: "not_played" if armed else None)
    graph = await _at(Step.CONFIRM, call, "es")
    graph._on_read_back = lambda: armed.append("armed")
    _, _, node = await _ask(graph, "en")
    assert node is not None and armed == ["armed"]  # Watched at once, not once it is queued.
    call.caller_speaks()
    result, _ = await _run(_functions(node)["confirm_booking"])
    assert result["status"] == "read_back_repeated"
    assert await call.backend.upcoming_appointments(CALL_ID) == []


@pytest.mark.parametrize(
    ("before", "after"), [(Step.BOOKED, Step.BOOKED), (Step.CONFIRM, Step.REQUEST)]
)
async def test_a_goodbye_spoken_over_to_change_language_goes_back_to_what_else_is_needed(
    before: Step, after: Step
) -> None:
    call = await guarded_call()
    graph = await _at(before, call, "es")
    graph.node(Step.END)  # After a booking, or a caller who ends the call without one.
    _, _, node = await _ask(graph, "en")
    assert node is not None and node.get("name") == after.value
    answers = after is Step.REQUEST  # With nothing booked, the model goes on itself.
    assert node.get("respond_immediately") is answers
    assert _said(node) == ([] if answers else [ENGLISH.anything_else])

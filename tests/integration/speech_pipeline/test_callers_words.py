"""In a whole call, a model that passes a day the caller's words no longer leave is not
followed: the code asks, and takes what the caller answers (ADR 0019)."""

from datetime import date, time

import pytest
from pipecat.frames.frames import FunctionCallFromLLM
from pipecat.processors.aggregators.llm_context import LLMContext

from evals.conversation_harness.scripted_language_model import ScriptedLanguageModel
from tests.browser_peer import reported_error_codes
from tests.integration.speech_pipeline.booking_call import a_booking_call
from voice_call_agent.practice_schedule.in_memory_schedule import InMemorySchedule
from voice_call_agent.scheduling_backend.scheduling_models import (
    AvailabilityResult,
    AvailableSlots,
    CallOutcome,
)

_CORRECTED = (
    "Quiero un corte para el martes, no, mejor el miércoles a las cuatro de la tarde, a nombre "
    "de Ana Ejemplo."
)


async def test_a_day_the_caller_corrected_is_asked_about_and_their_answer_is_booked() -> None:
    # The scripted model passes Tuesday the 27th, the day replaced, both times.
    with reported_error_codes() as codes:
        async with a_booking_call(answer_wait_secs=60) as call:
            await call.line_said("Hola")
            await call.says(_CORRECTED)
            await call.line_said(
                "¿La cita es para el martes veintisiete de octubre o para el miércoles "
                "veintiocho de octubre?"
            )
            await call.says("El miércoles.")
            await call.line_said("¿Está bien así?")
            assert "miércoles veintiocho de octubre" in call.last_line
            await call.says("Sí, está bien.")
            await call.line_said("¿Algo más")
    assert call.trace.outcome is CallOutcome.BOOKED
    assert codes.count("DAY_CORRECTED") == 1


async def test_a_time_the_caller_did_not_say_is_offered_instead_of_taken() -> None:
    # The scripted model passes four in the afternoon; the caller said no time.
    with reported_error_codes() as codes:
        async with a_booking_call(answer_wait_secs=60) as call:
            await call.line_said("Hola")
            await call.says("Quiero un corte para mañana, a nombre de Ana Ejemplo.")
            await call.line_said("hora")
            assert "¿Está bien así?" not in call.last_line
    assert "TIME_NOT_SAID" in codes


class _ChoosingModel(ScriptedLanguageModel):
    """Takes the caller's answer at the choice with a time nobody offered."""

    def _tool_call_due(
        self, messages: list[dict[str, object]], context: LLMContext, resumed: bool
    ) -> FunctionCallFromLLM | None:
        tools = getattr(context.tools, "standard_tools", [])
        offered = {tool.name for tool in tools}
        if "select_start" in offered and messages and messages[-1].get("role") == "user":
            arguments = {"start": "16:00", "client_name": "Ana Ejemplo"}
            return FunctionCallFromLLM(
                function_name="select_start",
                tool_call_id="choice",
                arguments=arguments,
                context=context,
            )
        return super()._tool_call_due(messages, context, resumed)


async def test_a_yes_to_the_only_time_offered_takes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    async def one_start(
        self: InMemorySchedule, call_id: str, service_id: str, day: date
    ) -> AvailabilityResult:
        return AvailableSlots(day=day, slots=[time(11)])

    monkeypatch.setattr(InMemorySchedule, "availability", one_start)
    async with a_booking_call(answer_wait_secs=60, model=_ChoosingModel) as call:
        await call.line_said("Hola")
        await call.says("Quiero un corte para mañana, a nombre de Ana Ejemplo.")
        await call.line_said("hora")
        await call.says("Sí, está bien.")
        await call.line_said("¿Está bien así?")
        assert "once de la mañana" in call.last_line

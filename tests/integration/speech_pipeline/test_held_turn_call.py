"""A held turn through the real runner: nothing treats it as silence, and the trace counts it."""

import asyncio

from tests.call_trace_factory import make_call_trace
from tests.integration.speech_pipeline.booking_call import a_booking_call
from voice_call_agent.observability.call_trace import CallTrace, HeldTurns
from voice_call_agent.observability.error_taxonomy import ErrorCode
from voice_call_agent.speech_pipeline.unheard_caller import CallerWaits

_HOLD = 1.5
_EAGER_TO_ASK = CallerWaits(silence_secs=0.4, unheard_secs=0.3)
_NOT_HEARD = "Perdón, no se escuchó la respuesta."


async def test_a_held_turn_is_neither_asked_again_nor_answered() -> None:
    async with a_booking_call(
        answer_wait_secs=5.0, caller_waits=_EAGER_TO_ASK, unfinished_hold_secs=_HOLD
    ) as call:
        await call.line_said("Hola")
        await call.says("Quisiera una cita para el")
        lines = len(call.lines)
        await asyncio.sleep(_HOLD - 0.4)
        assert len(call.lines) == lines
    assert not any(_NOT_HEARD in line for line in call.lines)
    assert call.trace.held_turns == HeldTurns(held=1, continued=0)
    asked = {ErrorCode.CALLER_VOICE_NOT_TRANSCRIBED, ErrorCode.CALLER_ASKED_AGAIN_AFTER_SILENCE}
    assert asked.isdisjoint(error.code for error in call.trace.errors)


async def test_a_held_answer_after_booking_does_not_end_the_call() -> None:
    async with a_booking_call(answer_wait_secs=0.3, unfinished_hold_secs=_HOLD) as call:
        await call.book()
        await call.says("pues sí, pero")
        lines = len(call.lines)
        await asyncio.sleep(_HOLD - 0.4)
        assert len(call.lines) == lines
        assert not call.task.done()
    assert call.trace.held_turns.held == 1


async def test_the_trace_counts_the_held_turn_the_caller_went_on_in() -> None:
    async with a_booking_call(answer_wait_secs=5.0, unfinished_hold_secs=_HOLD) as call:
        await call.line_said("Hola")
        await call.stt.caller_says("para el")
        await asyncio.sleep(0.2)
        await call.says(call.turns[0])
        await call.line_said("¿Está bien así?")
    assert call.trace.held_turns == HeldTurns(held=1, continued=1)
    assert call.trace.caller_turns == 2


def test_an_old_stored_trace_reads_without_held_turns() -> None:
    stored = make_call_trace().model_dump(mode="json")
    del stored["held_turns"]
    assert CallTrace.model_validate(stored).held_turns == HeldTurns()

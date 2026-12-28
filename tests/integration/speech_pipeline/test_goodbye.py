"""The end of a booked call, through the real runner: the goodbye ends it once heard whole, a
caller who speaks over it is heard, and a caller who says nothing gets the goodbye."""

import asyncio
import time
from collections.abc import Iterator

import pytest
from loguru import logger
from pipecat.frames.frames import FunctionCallFromLLM
from pipecat.processors.aggregators.llm_context import LLMContext

from evals.conversation_harness.scripted_language_model import (
    SCRIPTED_REPLY,
    ScriptedLanguageModel,
)
from tests.integration.speech_pipeline.booking_call import a_booking_call, until
from voice_call_agent.booking_flow.booking_steps import BookingSteps
from voice_call_agent.scheduling_backend.scheduling_models import CallOutcome

_WAIT_S = 1.0
"""The wait for an answer, short for the tests that let it run out."""
_QUESTION = "¿Hasta qué hora atienden mañana?"
_ANOTHER = "Quiero otra cita."
_AGREED = "Perfecto, gracias por llamar a {business}. Hasta luego."
_UNANSWERED = "Gracias por llamar a {business}. Hasta luego."
_LAST = "Hasta luego."
_WHICH_OTHER = "Claro, ¿qué otra cita agendamos?"
_NOBODY_ANSWERED = "nobody answered"


@pytest.fixture
def log_messages() -> Iterator[list[str]]:
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(message.record["message"]))
    yield messages
    logger.remove(sink)


async def test_the_goodbye_after_no_ends_the_call_as_soon_as_it_was_said(
    log_messages: list[str],
) -> None:
    async with a_booking_call(answer_wait_secs=5.0) as call:
        await call.book()
        await call.says("No, nada más, muchas gracias.")
        output = call.transport.output()
        goodbye = _AGREED.format(business=call.business)
        await until(lambda: call.last_line == goodbye and output.speaking)
        await until(lambda: not output.speaking)
        said_at = time.monotonic()
        await until(call.task.done)
        ended_after = time.monotonic() - said_at
    assert call.last_line == _AGREED.format(business=call.business)
    assert ended_after < 1.5  # Only the transport's end silence, not a wait for the caller.
    assert call.trace.outcome is CallOutcome.BOOKED
    assert call.trace.errors == []
    call.close_call.assert_awaited_once_with(call.trace.call_id, CallOutcome.BOOKED)
    assert not any(_NOBODY_ANSWERED in message for message in log_messages)


async def test_a_question_over_the_goodbye_is_answered_and_the_call_goes_on() -> None:
    async with a_booking_call(answer_wait_secs=_WAIT_S) as call:
        await call.book()
        await call.says("No, nada más, muchas gracias.")
        await call.says_over_the_next_line(_QUESTION)
        await call.line_said(SCRIPTED_REPLY)
        assert not call.task.done()
        await until(call.task.done)  # Then nobody says anything: the goodbye, and the end.
    assert call.lines[-2:] == [SCRIPTED_REPLY, _UNANSWERED.format(business=call.business)]
    assert call.trace.writes[-1].outcome == "booked"
    assert len(call.trace.writes) == 2  # Resuming books nothing.


async def test_thanks_over_the_goodbye_get_a_short_last_line_and_the_call_ends() -> None:
    async with a_booking_call(answer_wait_secs=5.0) as call:
        await call.book()
        await call.says("No, nada más.")
        await call.says_over_the_next_line("Gracias, chao.")
        await until(call.task.done)
    assert call.last_line == _LAST
    assert call.lines.count(_AGREED.format(business=call.business)) == 1


async def test_thanks_over_the_last_line_get_it_again_and_no_full_goodbye() -> None:
    async with a_booking_call(answer_wait_secs=5.0) as call:
        await call.book()
        await call.says("No, nada más.")
        await call.says_over_the_next_line("Gracias, chao.")
        await call.says_over_the_next_line("Chao.")
        await until(call.task.done)
    assert call.lines[-2:] == [_LAST, _LAST]


async def test_a_voice_without_a_turn_over_the_goodbye_keeps_the_call_open(
    log_messages: list[str],
) -> None:
    async with a_booking_call(answer_wait_secs=5.0) as call:
        await call.book()
        await call.says("No, nada más.")
        await call.makes_noise_over_the_next_line()
        goodbye = _AGREED.format(business=call.business)
        await call.line_said(goodbye)  # The noise did not cut it.
        await asyncio.sleep(2.0)  # Longer than the transport takes to hang up.
        assert not call.task.done()
        await call.says(_QUESTION)  # The transcript arrives late and is answered.
        await call.line_said(SCRIPTED_REPLY)
        assert not call.task.done()
    assert any("spoken over by a voice alone" in message for message in log_messages)


async def test_words_after_a_voice_over_the_goodbye_give_the_next_one_in_full() -> None:
    async with a_booking_call(answer_wait_secs=_WAIT_S) as call:
        await call.book()
        await call.says("No, nada más.")
        await call.makes_noise_over_the_next_line()
        await call.line_said(_AGREED.format(business=call.business))
        await call.says(_QUESTION)
        await call.line_said(SCRIPTED_REPLY)
        await until(call.task.done)
    assert call.last_line == _UNANSWERED.format(business=call.business)


async def test_noise_over_every_goodbye_gets_two_and_the_call_ends(
    log_messages: list[str],
) -> None:
    async with a_booking_call(answer_wait_secs=_WAIT_S) as call:
        await call.book()
        await call.says("No, nada más.")
        await call.makes_noise_over_the_next_line()
        await call.makes_noise_over_the_next_line()
        await until(call.task.done)
    assert call.lines[-1].endswith(f"{_AGREED.format(business=call.business)} {_LAST}") or (
        call.lines[-1] == _LAST
    )
    assert call.trace.errors == []
    assert any("ending on a capped goodbye" in message for message in log_messages)


async def test_no_answer_after_the_booking_gets_the_goodbye_and_the_call_ends(
    log_messages: list[str],
) -> None:
    async with a_booking_call(answer_wait_secs=_WAIT_S) as call:
        await call.book()
        booked_said_at = time.monotonic()
        await until(call.task.done)
    assert time.monotonic() - booked_said_at >= _WAIT_S * 0.9
    assert call.last_line.endswith(_UNANSWERED.format(business=call.business))
    assert call.trace.errors == []  # A normal end, not an error.
    assert call.trace.outcome is CallOutcome.BOOKED
    assert any(_NOBODY_ANSWERED in message for message in log_messages)


class _AsksForAnother(ScriptedLanguageModel):
    def _tool_call_due(
        self, messages: list[dict[str, object]], context: LLMContext, resumed: bool
    ) -> FunctionCallFromLLM | None:
        call = super()._tool_call_due(messages, context, resumed)
        if call is not None and self.caller_messages[-1] == _ANOTHER:
            return FunctionCallFromLLM(
                function_name="new_request", tool_call_id="another", arguments={}, context=context
            )
        return call


@pytest.mark.parametrize("function_takes_s", [0.0, _WAIT_S * 1.5], ids=["at-once", "slowly"])
async def test_asking_for_another_appointment_stops_the_short_wait(
    monkeypatch: pytest.MonkeyPatch, function_takes_s: float
) -> None:
    change_request = BookingSteps.change_request

    async def slowly(steps: BookingSteps, arguments: dict[str, object]) -> object:
        await asyncio.sleep(function_takes_s)
        return await change_request(steps, arguments)

    monkeypatch.setattr(BookingSteps, "change_request", slowly)
    async with a_booking_call(answer_wait_secs=_WAIT_S, model=_AsksForAnother) as call:
        await call.book()
        await call.says(_ANOTHER)
        await call.line_said(_WHICH_OTHER)
        await asyncio.sleep(_WAIT_S * 2)  # Before a booking there is no short timer.
        assert not call.task.done()
        assert call.last_line.endswith(_WHICH_OTHER)
    assert not any("Hasta luego." in line for line in call.lines)


async def test_a_model_slower_than_the_wait_is_not_taken_for_a_silent_caller() -> None:
    async with a_booking_call(answer_wait_secs=_WAIT_S, answers_after_s=_WAIT_S * 2) as call:
        await call.book()
        await call.says(_QUESTION)
        await call.line_said(SCRIPTED_REPLY)
        assert not call.task.done()
        assert call.last_line == SCRIPTED_REPLY
    assert not any("Hasta luego." in line for line in call.lines)

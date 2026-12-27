"""A caller who is not transcribed, through the real runner: the code asks them again."""

import asyncio
from functools import partial

from evals.conversation_harness.loopback_transport import LoopbackTransport
from evals.conversation_harness.scripted_language_model import ScriptedLanguageModel
from evals.conversation_harness.scripted_speech import (
    RecordingTextToSpeech,
    ScriptedSpeechToText,
    scripted_factories,
)
from tests.call_trace_factory import SERVICES
from tests.integration.speech_pipeline.booking_call import BookingCall, a_booking_call, until
from tests.integration.speech_pipeline.test_goodbye import _AsksForAnother
from voice_call_agent.call_session.session_builders import build_twilio_session
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.observability.error_taxonomy import ErrorCode, ErrorKind
from voice_call_agent.speech_pipeline.audio_format import AudioFormat
from voice_call_agent.speech_pipeline.conversation_runner import PipecatConversationRunner
from voice_call_agent.speech_pipeline.unheard_caller import CallerWaits

_ASK = "Perdón, no se escuchó la respuesta. Otra vez, por favor."
_UNHEARD = CallerWaits(silence_secs=60.0, unheard_secs=0.3)
_SILENT = CallerWaits(silence_secs=0.6, unheard_secs=60.0)
_BOTH = CallerWaits(silence_secs=0.6, unheard_secs=0.3)


def _asks(call: BookingCall) -> int:
    return sum(line.count(_ASK) for line in call.lines)


def _asked(call: BookingCall, times: int) -> bool:
    return _asks(call) == times


def _errors(call: BookingCall) -> list[tuple[ErrorCode, ErrorKind, int]]:
    return [(error.code, error.kind, error.count) for error in call.trace.errors]


async def test_a_voice_without_words_is_asked_again_and_the_caller_can_still_book() -> None:
    async with a_booking_call(answer_wait_secs=5.0, caller_waits=_UNHEARD) as call:
        await call.line_said("Hola")
        await call.voice_without_words()
        await call.line_said(_ASK)
        await call.says(call.turns[0])
        await call.line_said("¿Está bien así?")
        await call.says(call.turns[1])
        await call.line_said("¿Algo más")
    assert _asks(call) == 1
    assert call.trace.writes[-1].outcome == "booked"
    assert _errors(call) == [(ErrorCode.CALLER_VOICE_NOT_TRANSCRIBED, ErrorKind.REAL_FAILURE, 1)]
    assert call.trace.detected_languages == {"es": 2}


async def test_a_silent_caller_is_asked_again_twice_and_no_more() -> None:
    async with a_booking_call(answer_wait_secs=5.0, caller_waits=_SILENT) as call:
        await until(lambda: _asks(call) == 2)
        await asyncio.sleep(_SILENT.silence_secs * 3)
        assert not call.task.done()  # From here on only the silence limit ends the call.
    assert _asks(call) == 2
    assert _errors(call) == [
        (ErrorCode.CALLER_ASKED_AGAIN_AFTER_SILENCE, ErrorKind.EXPECTED_OUTCOME, 2)
    ]
    assert call.trace.detected_languages == {}


async def test_a_noise_that_never_brings_words_gets_two_asks_and_words_reset_the_count() -> None:
    async with a_booking_call(answer_wait_secs=5.0, caller_waits=_UNHEARD) as call:
        await call.line_said("Hola")
        for asked in (1, 2):
            await call.voice_without_words()
            await until(partial(_asked, call, asked))
            await call.line_said(_ASK)
        await call.voice_without_words()
        await asyncio.sleep(_UNHEARD.unheard_secs * 3)
        assert _asks(call) == 2
        await call.says("¿Hasta qué hora atienden mañana?")
        await call.line_said("Te escucho.")
        await call.voice_without_words()
        await until(lambda: _asks(call) == 3)


async def test_a_caller_who_answers_in_time_is_not_asked_again() -> None:
    async with a_booking_call(answer_wait_secs=5.0, caller_waits=_BOTH) as call:
        await call.book()
    assert _asks(call) == 0
    assert call.trace.errors == []


async def test_a_voice_that_goes_on_is_waited_for_and_a_new_one_restarts_the_wait() -> None:
    async with a_booking_call(answer_wait_secs=5.0, caller_waits=_BOTH) as call:
        await call.line_said("Hola")
        await call.voice_without_words(secs=_BOTH.silence_secs * 3)  # Both waits outlasted.
        assert _asks(call) == 0
        for _ in range(4):  # Voices closer together than the wait after one.
            await asyncio.sleep(_BOTH.unheard_secs / 3)
            await call.voice_without_words()
        assert _asks(call) == 0
        await until(lambda: _asks(call) == 1)


async def test_after_the_booking_a_voice_without_words_still_gets_the_goodbye() -> None:
    async with a_booking_call(answer_wait_secs=1.0, caller_waits=_UNHEARD) as call:
        await call.book()
        await call.voice_without_words()
        await until(call.task.done)
    assert _asks(call) == 0
    assert call.last_line.endswith(f"Gracias por llamar a {call.business}. Hasta luego.")
    assert call.trace.errors == []


async def test_asking_again_at_the_confirmation_books_nothing_and_a_later_yes_books() -> None:
    async with a_booking_call(answer_wait_secs=5.0, caller_waits=_UNHEARD) as call:
        await call.line_said("Hola")
        await call.says(call.turns[0])
        await call.line_said("¿Está bien así?")
        await call.voice_without_words()
        await call.line_said(_ASK)
        await call.says(call.turns[1])
        await call.line_said("¿Algo más")
    assert [write.outcome for write in call.trace.writes] == ["proposed", "booked"]
    assert not any("lo repito completo" in line for line in call.lines)


async def test_the_wait_is_back_once_a_booked_caller_asks_for_another_appointment() -> None:
    async with a_booking_call(
        answer_wait_secs=5.0, caller_waits=_SILENT, model=_AsksForAnother
    ) as call:
        await call.book()
        await call.says("Quiero otra cita.")
        await until(lambda: _asks(call) == 1)


async def test_a_call_without_a_booking_flow_asks_a_silent_caller_again_too() -> None:
    tts, transport = RecordingTextToSpeech(), LoopbackTransport()
    runner = PipecatConversationRunner(
        factories=scripted_factories(ScriptedSpeechToText(), tts, ScriptedLanguageModel),
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[],
        caller_waits=_SILENT,
    )
    session = build_twilio_session("CA-plain", "+584120000000", "+13055550100")
    audio = AudioFormat(input_sample_rate_hz=8000, output_sample_rate_hz=8000)
    task = asyncio.create_task(runner.run(transport, session, audio))
    await transport.wait_until_ready(timeout_s=10)
    await transport.connect()
    await until(lambda: _ASK in tts.agent_lines)
    await transport.hang_up()
    await asyncio.wait_for(task, timeout=10)

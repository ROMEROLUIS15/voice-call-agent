"""How a call ends when the caller does not hang up: the silence limit."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from unittest.mock import AsyncMock

from pipecat.frames.frames import TranscriptionFrame

from evals.conversation_harness.loopback_transport import LoopbackTransport
from evals.conversation_harness.schedule_conditions import harness_clock
from evals.conversation_harness.scripted_language_model import ScriptedLanguageModel
from evals.conversation_harness.scripted_speech import (
    RecordingTextToSpeech,
    ScriptedSpeechToText,
    scripted_factories,
)
from tests.call_trace_factory import SERVICES
from tests.practice_catalogs import barbershop_phone_call, schedule
from voice_call_agent.call_session.business_resolution import BusinessResolved
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.observability.call_trace import CallTrace
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.observability.error_taxonomy import ErrorCode, ErrorKind
from voice_call_agent.scheduling_backend.scheduling_models import CallOutcome
from voice_call_agent.speech_pipeline.audio_format import AudioFormat
from voice_call_agent.speech_pipeline.conversation_runner import PipecatConversationRunner

_LIMIT_S = 0.4
_AUDIO = AudioFormat(input_sample_rate_hz=8000, output_sample_rate_hz=8000)


class _Traces:
    def __init__(self) -> None:
        self.records: list[CallTrace] = []

    async def write(self, record: CallTrace) -> None:
        self.records.append(record)


@dataclass
class _Call:
    task: asyncio.Task[None]
    stt: ScriptedSpeechToText
    transport: LoopbackTransport
    traces: _Traces
    close_call: AsyncMock


@asynccontextmanager
async def _a_call_to_the_barbershop(silence_limit_secs: float) -> AsyncIterator[_Call]:
    """A connected booking call whose greeting takes longer to say than the limit."""
    practice, traces = schedule(), _Traces()
    close_call = AsyncMock(wraps=practice.close_call)
    practice.close_call = close_call  # type: ignore[method-assign]  # Records the closing.
    session = barbershop_phone_call("CA-silence")
    resolution = await practice.resolve_call_business(session)
    assert isinstance(resolution, BusinessResolved)
    stt, tts, transport = ScriptedSpeechToText(), RecordingTextToSpeech(), LoopbackTransport()
    runner = PipecatConversationRunner(
        factories=scripted_factories(stt, tts, ScriptedLanguageModel),
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[traces],
        scheduling_backend=practice,
        clock=harness_clock,
        silence_limit_secs=silence_limit_secs,
    )
    long_greeting = " ".join([resolution.context.greeting] * 4)
    context = resolution.context.model_copy(update={"greeting": long_greeting})
    resolved = session.resolve_business(resolution.business_id, context)
    task = asyncio.create_task(runner.run(transport, resolved, _AUDIO))
    await transport.wait_until_ready(timeout_s=10)
    await transport.connect()
    try:
        yield _Call(task, stt, transport, traces, close_call)
    finally:
        if not task.done():
            await transport.hang_up()
        await asyncio.wait_for(task, timeout=10)


async def _until_speaking_is(output: object, speaking: bool) -> None:
    async with asyncio.timeout(10):
        while getattr(output, "speaking") is not speaking:  # noqa: B009, ASYNC110  # Polls.
            await asyncio.sleep(0.01)


async def test_a_silent_call_ends_and_its_trace_says_why() -> None:
    async with _a_call_to_the_barbershop(_LIMIT_S) as call:
        await asyncio.wait_for(asyncio.shield(call.task), timeout=10)  # Nobody hangs up.
        [trace] = call.traces.records
    assert [(error.code, error.kind, error.count) for error in trace.errors] == [
        (ErrorCode.CALL_ENDED_BY_SILENCE, ErrorKind.EXPECTED_OUTCOME, 1)
    ]
    assert not trace.real_failure
    assert trace.outcome is CallOutcome.ABANDONED
    call.close_call.assert_awaited_once_with("CA-silence", CallOutcome.ABANDONED)


async def test_the_agent_and_the_caller_speaking_keep_the_call_open() -> None:
    async with _a_call_to_the_barbershop(_LIMIT_S) as call:
        output = call.transport.output()
        await _until_speaking_is(output, True)
        started = asyncio.get_running_loop().time()
        await _until_speaking_is(output, False)  # The greeting outlasts the limit.
        assert asyncio.get_running_loop().time() - started > _LIMIT_S
        assert not call.task.done()
        for _ in range(8):  # The caller keeps speaking for twice the limit.
            await call.stt.push_frame(TranscriptionFrame("Un momento", "caller", "now"))
            await asyncio.sleep(_LIMIT_S / 4)
        assert not call.task.done()
        await call.transport.hang_up()
    [trace] = call.traces.records
    assert ErrorCode.CALL_ENDED_BY_SILENCE not in [error.code for error in trace.errors]


def test_a_call_waits_20_seconds_of_silence_by_default() -> None:
    runner = PipecatConversationRunner(
        factories=scripted_factories(
            ScriptedSpeechToText(), RecordingTextToSpeech(), ScriptedLanguageModel
        ),
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[],
    )
    assert runner.silence_limit_secs == 20.0

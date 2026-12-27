"""A call without a business has no booking flow: asking for the other language still moves it
(ADR 0021)."""

import asyncio
from collections.abc import Sequence

import pytest
from pipecat.services.ai_service import AIService
from pipecat.transcriptions.language import Language

from evals.conversation_harness.loopback_transport import LoopbackTransport
from evals.conversation_harness.scripted_language_model import ScriptedLanguageModel
from evals.conversation_harness.scripted_speech import (
    RecordingTextToSpeech,
    ScriptedSpeechToText,
    scripted_factories,
)
from tests.call_trace_factory import SERVICES
from tests.integration.speech_pipeline.booking_call import RecordingTraces, until
from voice_call_agent.call_session.session_builders import build_twilio_session
from voice_call_agent.conversation_content.content_loader import load_supported_contents
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.speech_pipeline.audio_format import AudioFormat
from voice_call_agent.speech_pipeline.conversation_runner import PipecatConversationRunner

_AUDIO = AudioFormat(input_sample_rate_hz=8000, output_sample_rate_hz=8000)
_ASKS = "¿Me puedes hablar en inglés?"


@pytest.mark.parametrize(("asked", "locale"), [("en", "en"), ("fr", "es")])
async def test_a_call_without_a_business_moves_to_a_supported_language_asked_for(
    asked: str, locale: str
) -> None:
    contents = load_supported_contents()
    stt, tts = ScriptedSpeechToText(Language.ES), RecordingTextToSpeech()
    transport, traces = LoopbackTransport(), RecordingTraces()
    models: list[ScriptedLanguageModel] = []

    def create(prompt: str) -> AIService:
        models.append(ScriptedLanguageModel(prompt, asks_for={_ASKS: asked}))
        return models[-1]

    runner = PipecatConversationRunner(
        factories=scripted_factories(stt, tts, create),
        contents=contents,
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[traces],
    )
    session = build_twilio_session("CA-language", "+584120000000", "+13055550100")
    call = runner.run(transport, session, _AUDIO)

    async def hold() -> None:
        await transport.wait_until_ready(timeout_s=10)
        await transport.connect()
        await until(lambda: _said(tts.agent_lines, contents["es"].greeting))
        await until(lambda: not transport.output().speaking)
        await stt.caller_says(_ASKS)
        unsupported = contents["es"].language_unsupported
        line = "Te escucho." if locale == "en" else unsupported
        await until(lambda: _said(tts.agent_lines, line))
        await transport.hang_up()

    await asyncio.wait_for(asyncio.gather(call, hold()), timeout=30)
    [trace] = traces.records
    assert trace.locked_locale == locale
    [model] = models
    expected = contents[locale].system_prompt
    assert model._settings.system_instruction == expected


def _said(lines: Sequence[str], line: str) -> bool:
    return line in lines

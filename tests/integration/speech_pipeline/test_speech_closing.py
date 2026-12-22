"""Closing the speech connections never holds a finished call open for long, whoever the
provider: every websocket speech service the composition builds closes within the shared bound."""

from typing import Any

import pytest
from pipecat.services import websocket_service
from pipecat.services.llm_service import LLMService
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pydantic import SecretStr

from evals.conversation_harness.loopback_transport import LoopbackTransport
from evals.conversation_harness.scripted_language_model import ScriptedLanguageModel
from voice_call_agent import service_composition
from voice_call_agent.settings.sections import SpeechSettings
from voice_call_agent.speech_pipeline.pipeline_assembly import assemble_speech_pipeline


async def test_every_speech_service_closes_its_connection_within_the_shared_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    close_timeouts: list[float] = []

    async def connect(_uri: str, **kwargs: Any) -> object:
        close_timeouts.append(kwargs["close_timeout"])
        return object()

    monkeypatch.setattr(websocket_service, "websocket_connect", connect)
    speech = SpeechSettings(
        deepgram_api_key=SecretStr("not-a-key"),
        stt_model="flux-general-multi",
        eot_threshold=0.7,
        eot_timeout_ms=2500,
        tts_voice="aura-2-celeste-es",
        tts_voice_en="aura-2-thalia-en",
    )
    factories = service_composition._speech_factories(  # What a real call is built from.
        speech, lambda prompt: ScriptedLanguageModel(prompt, None)
    )
    assembled = await assemble_speech_pipeline(LoopbackTransport(), factories, "prompt")
    services = [
        processor
        for processor in assembled.pipeline.processors
        if isinstance(processor, STTService | TTSService) and not isinstance(processor, LLMService)
    ]
    assert len(services) == 2
    for service in services:
        # A service that opens its connection another way needs its own bound, and this test.
        assert isinstance(service, websocket_service.WebsocketService), service
        await service._websocket_connect("wss://speech.invalid")
    assert close_timeouts == [0.5, 0.5]

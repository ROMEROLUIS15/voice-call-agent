import asyncio
import json
from typing import Any, cast
from urllib.parse import parse_qs

import pytest
from pipecat.frames.frames import TTSSpeakFrame
from pipecat.pipeline.worker import PipelineParams
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService, DeepgramFluxSTTSettings
from pipecat.services.deepgram.tts import DeepgramTTSService, DeepgramTTSSettings
from pipecat.tests.utils import run_test
from pipecat.transcriptions.language import Language
from pipecat.turns.user_turn_strategies import EagerUserTurnStrategies
from pydantic import SecretStr
from websockets.protocol import State

from voice_call_agent.adapters.deepgram_speech.service_factories import (
    aura_tts_factory,
    aura_voice_for,
    flux_language_lock,
    flux_stt_factory,
)
from voice_call_agent.conversation_content.content_loader import SUPPORTED_LOCALES
from voice_call_agent.observability.pipeline_observers import UsageObserver
from voice_call_agent.settings.sections import SpeechSettings
from voice_call_agent.settings.settings_errors import IncompleteSettingsError

SETTINGS = SpeechSettings(
    deepgram_api_key=SecretStr("key"),
    stt_model="flux-general-multi-v1.5",
    eot_threshold=0.8,
    eot_timeout_ms=2500,
    tts_voice="aura-2-selena-es",
    tts_voice_en="aura-2-helena-en",
)
BOTH = [Language.ES, Language.EN]
ZERO_WIDTH_SPACE = chr(0x200B)


def test_flux_uses_the_multilingual_model_hinted_with_every_supported_language() -> None:
    stt = flux_stt_factory(SETTINGS, BOTH)()
    assert isinstance(stt, DeepgramFluxSTTService)
    stt_settings = cast(DeepgramFluxSTTSettings, stt._settings)
    assert stt_settings.model == "flux-general-multi-v1.5"
    assert stt_settings.language_hints == [Language.ES, Language.EN]
    assert stt_settings.eot_threshold == 0.8
    assert stt_settings.eot_timeout_ms == 2500


@pytest.mark.parametrize(
    "model", ["flux-general-multi", "flux-general-multi-v1.0", "flux-general-multi-v1.5"]
)
async def test_every_multilingual_flux_version_is_sent_the_language_hints(
    model: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pipecat 1.14 only knows the unversioned name and drops the hints of the others, on the
    connection and when the call is locked to a language."""
    stt = flux_stt_factory(SETTINGS.model_copy(update={"stt_model": model}), BOTH)()
    assert isinstance(stt, DeepgramFluxSTTService)
    query = parse_qs(stt._build_query_string())
    assert query["model"] == [model]
    assert query["language_hint"] == ["es", "en"]

    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    monkeypatch.setattr(stt, "_transport_send_json", send)
    locked = cast(DeepgramFluxSTTSettings, flux_language_lock("en"))
    cast(DeepgramFluxSTTSettings, stt._settings).apply_update(locked)
    await stt._send_configure({"language_hints"})
    assert sent == [{"type": "Configure", "language_hints": ["en"]}]


def test_the_english_only_flux_is_sent_no_language_hints() -> None:
    """Deepgram answers a hint to it with a 400."""
    stt = flux_stt_factory(SETTINGS.model_copy(update={"stt_model": "flux-general-en"}), BOTH)()
    assert isinstance(stt, DeepgramFluxSTTService)
    assert "language_hint" not in parse_qs(stt._build_query_string())


def test_flux_answers_no_predicted_end_of_turn_by_default() -> None:
    stt = flux_stt_factory(SETTINGS, BOTH)()
    assert isinstance(stt, DeepgramFluxSTTService)
    assert not stt.eager_end_of_turn_enabled
    assert cast(DeepgramFluxSTTSettings, stt._settings).eager_eot_threshold is None
    strategies = stt.service_metadata_frame().user_turn_strategies
    assert not isinstance(strategies, EagerUserTurnStrategies)


def test_flux_answers_a_predicted_end_of_turn_above_the_configured_threshold() -> None:
    settings = SETTINGS.model_copy(update={"eager_eot_threshold": 0.5})
    stt = flux_stt_factory(settings, BOTH)()
    assert isinstance(stt, DeepgramFluxSTTService)
    assert stt.eager_end_of_turn_enabled
    assert cast(DeepgramFluxSTTSettings, stt._settings).eager_eot_threshold == 0.5
    strategies = stt.service_metadata_frame().user_turn_strategies
    assert isinstance(strategies, EagerUserTurnStrategies)


def test_each_call_gets_its_own_services() -> None:
    create = flux_stt_factory(SETTINGS, BOTH)
    assert create() is not create()


def test_a_locked_call_hints_flux_with_only_the_callers_language() -> None:
    locked = flux_language_lock("en")
    assert isinstance(locked, DeepgramFluxSTTSettings)
    assert locked.language_hints == [Language.EN]


def test_each_locale_speaks_with_its_configured_voice() -> None:
    voice_for = aura_voice_for(SETTINGS, SUPPORTED_LOCALES)
    assert voice_for("en") == DeepgramTTSSettings(voice="aura-2-helena-en")
    assert voice_for("es") == DeepgramTTSSettings(voice="aura-2-selena-es")


def test_a_locale_without_a_voice_fails_when_the_voices_are_built() -> None:
    """At startup, not when a caller's first turn switches to it."""
    with pytest.raises(IncompleteSettingsError, match="fr"):
        aura_voice_for(SETTINGS, ("es", "en", "fr"))


def test_aura_uses_the_configured_voice() -> None:
    tts = aura_tts_factory(SETTINGS)()
    assert isinstance(tts, DeepgramTTSService)
    assert cast(DeepgramTTSSettings, tts._settings).voice == "aura-2-selena-es"


class _SilentDeepgramSocket:
    """Takes every message, answers none: no network."""

    state = State.OPEN

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, message: str) -> None:
        self.sent.append(message)

    def __aiter__(self) -> "_SilentDeepgramSocket":
        return self

    async def __anext__(self) -> str:
        await asyncio.Event().wait()
        raise StopAsyncIteration


async def test_aura_reports_each_character_it_sends_once(monkeypatch: pytest.MonkeyPatch) -> None:
    # Pipecat's WebSocket service reports no usage by itself: without the adapter the count is 0,
    # and if a Pipecat upgrade starts reporting it, the count doubles and this fails.
    socket = _SilentDeepgramSocket()

    async def connect(service: DeepgramTTSService) -> None:
        service._websocket = socket  # stands in for the real socket

    async def disconnect(service: DeepgramTTSService) -> None:
        service._websocket = None

    monkeypatch.setattr(DeepgramTTSService, "_connect_websocket", connect)
    monkeypatch.setattr(DeepgramTTSService, "_disconnect_websocket", disconnect)
    usage = UsageObserver()
    text = "Hola, gracias por llamar."
    await run_test(
        aura_tts_factory(SETTINGS)(),
        frames_to_send=[TTSSpeakFrame(text)],
        observers=[usage],
        pipeline_params=PipelineParams(enable_usage_metrics=True),
    )
    spoken = [
        message["text"] for message in map(json.loads, socket.sent) if message["type"] == "Speak"
    ]
    assert text in "".join(spoken)
    # What Deepgram bills: the characters of every Speak message, as sent.
    assert usage.usage.tts_characters == sum(len(chunk) for chunk in spoken)


async def test_aura_never_speaks_marks_without_sound(monkeypatch: pytest.MonkeyPatch) -> None:
    # Asterisks and zero-width spaces around a word are never spoken.
    socket = _SilentDeepgramSocket()

    async def connect(service: DeepgramTTSService) -> None:
        service._websocket = socket  # stands in for the real socket

    async def disconnect(service: DeepgramTTSService) -> None:
        service._websocket = None

    monkeypatch.setattr(DeepgramTTSService, "_connect_websocket", connect)
    monkeypatch.setattr(DeepgramTTSService, "_disconnect_websocket", disconnect)
    await run_test(
        aura_tts_factory(SETTINGS)(),
        frames_to_send=[TTSSpeakFrame(f"Tu cita ****{ZERO_WIDTH_SPACE}** **quedó** confirmada.")],
    )
    spoken = "".join(
        message["text"] for message in map(json.loads, socket.sent) if message["type"] == "Speak"
    )
    assert "quedó" in spoken
    assert "*" not in spoken and ZERO_WIDTH_SPACE not in spoken

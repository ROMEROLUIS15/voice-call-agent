"""Factories of Deepgram's Flux speech-to-text and Aura-2 text-to-speech services."""

from collections.abc import AsyncGenerator, Callable, Collection, Sequence

from pipecat.frames.frames import Frame
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.services.deepgram.tts import DeepgramTTSService
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.transcriptions.language import Language

from voice_call_agent.settings.sections import SpeechSettings
from voice_call_agent.settings.settings_errors import IncompleteSettingsError
from voice_call_agent.speech_pipeline.spoken_text import SPOKEN_TEXT_TRANSFORMS

_MULTILINGUAL_FLUX = "flux-general-multi"
"""The unversioned name; the versions add a suffix (`flux-general-multi-v1.5`)."""


def flux_stt_factory(
    settings: SpeechSettings, languages: Sequence[Language]
) -> Callable[[], STTService]:
    """Flux with built-in turn detection, hinted with every language a call may be in.

    Non-English speech needs the multilingual model (`flux-general-multi-v1.5`): `flux-general-en`
    only understands English and rejects `language_hint`. Each final transcript carries the
    language Flux detected; the call locks its own on the caller's first turn
    (`flux_language_lock`). `eot_threshold` is the confidence Flux
    needs to end the caller's turn: Deepgram's default, 0.7, can end it on a short word followed by
    a pause, before the rest of the sentence. `eot_timeout_ms` is the silence after which Flux ends
    the turn anyway: its default, 5 s, left a caller who paused mid-sentence waiting over 6 s
    (manifest §10).

    With `eager_eot_threshold`, Flux also predicts the end of a turn and Pipecat starts the model
    on that prediction: the answer is held until the turn ends and thrown away if the caller goes
    on, and a prediction that leads to a function call is cancelled before the function runs.
    """
    api_key = settings.deepgram_api_key.get_secret_value()

    def create() -> STTService:
        stt = DeepgramFluxSTTService(
            api_key=api_key,
            enable_eager_end_of_turn=settings.eager_eot_threshold is not None,
            settings=DeepgramFluxSTTService.Settings(
                model=settings.stt_model,
                language_hints=list(languages),
                eot_threshold=settings.eot_threshold,
                eot_timeout_ms=settings.eot_timeout_ms,
                eager_eot_threshold=settings.eager_eot_threshold,
            ),
        )
        if settings.stt_model.startswith(_MULTILINGUAL_FLUX):
            # Pipecat 1.14 sends the language hints only to the model named here, the unversioned
            # one; a versioned one would lose them on the connection and on the language lock.
            stt._MULTILINGUAL_MODEL = settings.stt_model
        return stt

    return create


def flux_language_lock(locale: str) -> STTSettings:
    """Flux's settings once a call is locked to the caller's language: only it as a hint."""
    return DeepgramFluxSTTService.Settings(language_hints=[Language(locale)])


class CharacterReportingDeepgramTTSService(DeepgramTTSService):
    """Aura-2 over WebSocket that reports the characters it sends to Deepgram.

    Pipecat 1.14's WebSocket service reports no text-to-speech usage (only its HTTP variant does),
    so the call trace's cost would leave the voice out. Deepgram bills the characters sent, spoken
    or interrupted, which is what this counts.
    """

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        await self.start_tts_usage_metrics(text)
        async for frame in super().run_tts(text, context_id):
            yield frame


def aura_tts_factory(settings: SpeechSettings) -> Callable[[], TTSService]:
    """Aura-2 over WebSocket; the voice (`aura-2-*-es`) sets the language. It never speaks the
    marks that have no sound (`speech_pipeline.spoken_text`)."""
    api_key = settings.deepgram_api_key.get_secret_value()

    def create() -> TTSService:
        return CharacterReportingDeepgramTTSService(
            api_key=api_key,
            settings=DeepgramTTSService.Settings(voice=settings.tts_voice),
            text_transforms=SPOKEN_TEXT_TRANSFORMS,
        )

    return create


def aura_voice_for(
    settings: SpeechSettings, locales: Collection[str]
) -> Callable[[str], TTSSettings]:
    """The Aura-2 voice of each of `locales`, which sets the language it speaks. A locale
    without a voice fails here, when the service starts, not when a call switches to it."""
    voices = settings.voices
    if missing := sorted(set(locales) - voices.keys()):
        raise IncompleteSettingsError(f"No text-to-speech voice for the locales {missing}")

    def voice_for(locale: str) -> TTSSettings:
        return DeepgramTTSService.Settings(voice=voices[locale])

    return voice_for

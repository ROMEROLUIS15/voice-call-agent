"""The real providers' services assemble into a pipeline without touching the network."""

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport

from tests.settings_factory import make_service_settings
from voice_call_agent.adapters.deepgram_speech.service_factories import (
    aura_tts_factory,
    flux_stt_factory,
)
from voice_call_agent.adapters.language_model_providers.provider_selection import (
    language_model_factory,
)
from voice_call_agent.speech_pipeline.language_lock import LanguageLock, LanguageSwitch
from voice_call_agent.speech_pipeline.pipeline_assembly import (
    SpeechServiceFactories,
    assemble_speech_pipeline,
)


class LoopbackTransport(BaseTransport):
    def __init__(self) -> None:
        super().__init__()
        self._input = FrameProcessor()
        self._output = FrameProcessor()

    def input(self) -> FrameProcessor:
        return self._input

    def output(self) -> FrameProcessor:
        return self._output


def _factories() -> SpeechServiceFactories:
    settings = make_service_settings()
    speech = settings.speech()
    return SpeechServiceFactories(
        create_stt=flux_stt_factory(speech, [Language.ES, Language.EN]),
        create_language_model=language_model_factory(settings.language_model()),
        create_tts=aura_tts_factory(speech),
        create_vad=SileroVADAnalyzer,
    )


async def test_pipeline_runs_stt_llm_tts_between_the_transport_ends() -> None:
    assembled = await assemble_speech_pipeline(LoopbackTransport(), _factories(), "prompt")

    names = [type(processor).__name__ for processor in assembled.pipeline.processors]
    assert names[1:-1] == [
        "FrameProcessor",
        "DeepgramFluxSTTService",
        "LLMUserAggregator",
        "TimeBoundOpenRouterLLMService",
        "CharacterReportingDeepgramTTSService",
        "FrameProcessor",
        "LLMAssistantAggregator",
    ]


async def test_the_language_lock_sits_between_the_stt_and_the_user_aggregator() -> None:
    lock = LanguageLock(locale="es", supported=("es", "en"), switch=lambda *_: LanguageSwitch())
    assembled = await assemble_speech_pipeline(
        LoopbackTransport(), _factories(), "prompt", language_lock=lock
    )

    processors = assembled.pipeline.processors
    names = [type(processor).__name__ for processor in processors]
    assert names[2:5] == ["DeepgramFluxSTTService", "LanguageLock", "LLMUserAggregator"]
    assert lock in processors

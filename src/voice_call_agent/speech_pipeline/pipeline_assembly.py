"""Assembly of the cascaded pipeline: transport → STT → (language lock) → LLM → TTS → transport."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from pipecat.audio.vad.vad_analyzer import VADAnalyzer
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.services.ai_service import AIService
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_transport import BaseTransport


@dataclass(frozen=True)
class AssembledPipeline:
    """A call's pipeline, with the pieces a Pipecat Flows graph drives (ADR 0019)."""

    pipeline: Pipeline
    language_model: AIService
    context_aggregator: LLMContextAggregatorPair


@dataclass(frozen=True)
class SpeechServiceFactories:
    """Builds fresh services for each call; every call needs its own provider connections.

    The language model factory returns the non-generic `AIService` base: the pipeline only
    needs a processor, and the concrete LLM adapter type stays inside its provider adapter.
    """

    create_stt: Callable[[], STTService]
    create_language_model: Callable[[str], AIService]
    """Takes the system prompt."""
    create_tts: Callable[[], TTSService]
    create_vad: Callable[[], VADAnalyzer]
    tts_settings_for: Callable[[str], TTSSettings] | None = None
    """The voice of each locale. With `stt_settings_for`, lets a call lock the caller's language;
    without them, every call stays in the default locale."""
    stt_settings_for: Callable[[str], STTSettings] | None = None
    """The speech-to-text's settings once a call is locked to a locale."""


async def assemble_speech_pipeline(
    transport: BaseTransport,
    factories: SpeechServiceFactories,
    system_prompt: str,
    context: LLMContext | None = None,
    language_lock: FrameProcessor | None = None,
) -> AssembledPipeline:
    """Build the pipeline of one call. `context` is the conversation the model sees, for
    whoever needs it once the call ends; a booking flow sets its functions. `language_lock`
    goes right after the speech-to-text, to see each final transcript before the model does."""
    # Building the VAD loads its ONNX model (~150 ms measured): keep it off the event loop,
    # where other calls are streaming audio.
    vad = await asyncio.to_thread(factories.create_vad)
    language_model = factories.create_language_model(system_prompt)
    # Turn detection is the STT's (Flux applies its own strategies). The local VAD only emits
    # the "user stopped speaking" frame each turn's latency is measured from.
    # Each node of a flow changes the functions the model may call; Pipecat then tells the model
    # which were added or removed, so it does not answer as if a missing one had run, and the
    # transcript shows what it was offered at each step.
    aggregators = LLMContextAggregatorPair(
        context if context is not None else LLMContext(),
        user_params=LLMUserAggregatorParams(vad_analyzer=vad),
        add_tool_change_messages=True,
    )
    lock = [language_lock] if language_lock is not None else []
    pipeline = Pipeline(
        [
            transport.input(),
            factories.create_stt(),
            *lock,
            aggregators.user(),
            language_model,
            factories.create_tts(),
            transport.output(),
            aggregators.assistant(),
        ]
    )
    return AssembledPipeline(pipeline, language_model, aggregators)

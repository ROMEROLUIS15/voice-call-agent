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
from pipecat.services.settings import TTSSettings
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.services.websocket_service import WebsocketService
from pipecat.transports.base_transport import BaseTransport

from voice_call_agent.speech_pipeline.turn_hold import TurnHold, hold_unfinished_turns

SPEECH_CLOSE_TIMEOUT_SECS = 0.5
"""How long closing a speech connection waits for the provider to acknowledge it. The `EndFrame`,
and with it the hang-up, waits for each in turn: at Pipecat's 2 s each, a practice call whose
peers did not answer closed 5 s after its goodbye (2026-12-21), where in 13 earlier calls they
acknowledged in 0.1 to 0.2 s."""


def _bounded_closing[Service: FrameProcessor](service: Service) -> Service:
    """Sets the bound on a websocket speech service of any provider. The attribute behind
    Pipecat's `ws_close_timeout` is set here because Flux does not pass that argument on
    (Pipecat 1.14), and so that no provider added later can skip it."""
    if isinstance(service, WebsocketService):
        service._ws_close_timeout = SPEECH_CLOSE_TIMEOUT_SECS
    return service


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
    """The voice of each locale: lets a call move to the caller's language; without it, every
    call stays in the default locale."""


async def assemble_speech_pipeline(
    transport: BaseTransport,
    factories: SpeechServiceFactories,
    system_prompt: str,
    context: LLMContext | None = None,
    language_lock: FrameProcessor | None = None,
    user_idle_secs: float = 0.0,
    turn_hold: TurnHold | None = None,
) -> AssembledPipeline:
    """Build the pipeline of one call. `context` is the conversation the model sees, for
    whoever needs it once the call ends; a booking flow sets its functions. `language_lock`
    goes right after the speech-to-text, to see each final transcript before the model does.
    `user_idle_secs` arms the user idle detection from the agent's first line; zero: not yet.
    `turn_hold` keeps a turn that stops on an unfinished sentence open a little longer."""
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
        user_params=LLMUserAggregatorParams(vad_analyzer=vad, user_idle_timeout=user_idle_secs),
        add_tool_change_messages=True,
    )
    lock = [language_lock] if language_lock is not None else []
    stt = _bounded_closing(factories.create_stt())
    if turn_hold is not None:
        hold_unfinished_turns(stt, turn_hold)
    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            *lock,
            aggregators.user(),
            language_model,
            _bounded_closing(factories.create_tts()),
            transport.output(),
            aggregators.assistant(),
        ]
    )
    return AssembledPipeline(pipeline, language_model, aggregators)

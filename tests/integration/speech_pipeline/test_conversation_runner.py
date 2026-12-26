"""A whole conversation with pass-through processors instead of providers."""

import asyncio
from dataclasses import replace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from fastapi import Request
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import TranscriptionFrame
from pipecat.processors.filters.identity_filter import IdentityFilter
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.services.ai_service import AIService
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.transcriptions.language import Language

from evals.conversation_harness.loopback_transport import LoopbackTransport
from evals.conversation_harness.scripted_speech import ScriptedSpeechToText
from tests.browser_peer import reported_error_codes, reported_error_fields
from tests.call_trace_factory import SERVICES
from tests.practice_catalogs import barbershop_phone_call, schedule
from tests.sentry_capture import CapturingTransport
from voice_call_agent.call_session.business_resolution import BusinessChoiceNeeded, BusinessResolved
from voice_call_agent.call_session.session_builders import build_twilio_session
from voice_call_agent.call_supervision.call_supervisor import CallSupervisor
from voice_call_agent.call_transports.browser_webrtc import practice_routes
from voice_call_agent.call_transports.browser_webrtc.peer_connection import (
    BrowserAnswer,
    BrowserOffer,
)
from voice_call_agent.conversation_content.content_loader import (
    ConversationContent,
    load_conversation_content,
)
from voice_call_agent.observability.call_trace import CallTrace
from voice_call_agent.observability.conversation_transcript import ConversationTranscript
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.observability.error_taxonomy import ErrorCode, ErrorKind
from voice_call_agent.scheduling_backend.scheduling_errors import (
    SchedulingBackendError,
    SchedulingBackendRejectedRequestError,
    SchedulingBackendUnavailableError,
)
from voice_call_agent.scheduling_backend.scheduling_models import CallOutcome
from voice_call_agent.scheduling_backend.scheduling_port import SchedulingBackend
from voice_call_agent.speech_pipeline.audio_format import AudioFormat
from voice_call_agent.speech_pipeline.conversation_runner import (
    PipecatConversationRunner,
)
from voice_call_agent.speech_pipeline.conversation_start import FlowNeedsALanguageModelError
from voice_call_agent.speech_pipeline.pipeline_assembly import SpeechServiceFactories


def _pass_through() -> FrameProcessor:
    # A bare FrameProcessor forwards nothing; IdentityFilter forwards every frame.
    return IdentityFilter()  # type: ignore[no-untyped-call]  # Pipecat's __init__ is unannotated.


class RecordingTraceSink:
    def __init__(self) -> None:
        self.records: list[CallTrace] = []

    async def write(self, record: CallTrace) -> None:
        self.records.append(record)


def _pass_through_factories() -> SpeechServiceFactories:
    # Pass-through processors stand in for the providers: no network, same pipeline shape.
    return SpeechServiceFactories(
        create_stt=lambda: cast(STTService, _pass_through()),
        create_language_model=lambda _prompt: cast(AIService, _pass_through()),
        create_tts=lambda: cast(TTSService, _pass_through()),
        create_vad=SileroVADAnalyzer,
    )


async def test_conversation_ends_on_hang_up_and_publishes_its_trace() -> None:
    sink = RecordingTraceSink()
    runner = PipecatConversationRunner(
        factories=_pass_through_factories(),
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[sink],
    )
    transport = LoopbackTransport()
    session = build_twilio_session("CA-runner", "+584120000000", "+13055550100")
    audio = AudioFormat(input_sample_rate_hz=8000, output_sample_rate_hz=8000)

    conversation = asyncio.create_task(runner.run(transport, session, audio))
    # Wait for the pipeline itself, not a fixed delay: under coverage it starts slower.
    await transport.wait_until_ready(timeout_s=10)
    await transport.connect()
    await transport.hang_up()
    await asyncio.wait_for(conversation, timeout=10)

    [trace] = sink.records
    assert trace.call_id == "CA-runner"
    assert trace.channel_label == "twilio"
    assert not trace.identity_verified
    assert trace.outcome is CallOutcome.ABANDONED  # The caller hung up without speaking.
    assert trace.services.prompt_version == SERVICES.prompt_version
    assert trace.services.llm_model == SERVICES.llm_model
    assert not trace.real_failure
    assert trace.errors == []
    assert trace.cost.price_table_version == load_price_table().version


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (SchedulingBackendUnavailableError, ErrorCode.SCHEDULING_BACKEND_UNAVAILABLE),
        (SchedulingBackendRejectedRequestError, ErrorCode.SCHEDULING_BACKEND_REJECTED),
        (None, None),
    ],
    ids=["unavailable", "rejected", "unresolved"],
)
async def test_practice_offer_keeps_its_business_lookup_error_in_the_call_trace(
    monkeypatch: pytest.MonkeyPatch,
    sentry_capture: CapturingTransport,
    failure: type[SchedulingBackendError] | None,
    code: ErrorCode | None,
) -> None:
    sink, transport = RecordingTraceSink(), LoopbackTransport()
    runner = PipecatConversationRunner(
        factories=_pass_through_factories(),
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[sink],
    )
    # The route and trace publication are real; audio processing is outside this test.
    converse = AsyncMock()
    monkeypatch.setattr(runner, "_converse", converse)
    resolver = schedule()
    resolve = AsyncMock(side_effect=failure, return_value=BusinessChoiceNeeded())
    monkeypatch.setattr(resolver, "resolve_call_business", resolve)
    peer = object()
    answer = BrowserAnswer(sdp="answer", type="answer")
    monkeypatch.setattr(practice_routes, "answer_offer", AsyncMock(return_value=(peer, answer)))
    monkeypatch.setattr(practice_routes, "wait_until_connected", AsyncMock(return_value=True))
    close = AsyncMock()
    monkeypatch.setattr(practice_routes, "close_peer", close)
    monkeypatch.setattr(practice_routes, "build_webrtc_transport", lambda _: transport)
    supervisor = CallSupervisor(1)
    endpoints = practice_routes.BrowserPracticeEndpoints(
        supervisor,
        runner,
        resolver,
        practice_lines=(),
        page="",
        script="",
        connect_timeout_seconds=1,
    )
    with reported_error_fields() as errors:
        response = await endpoints.receive_offer(
            BrowserOffer(sdp="offer", type="offer"),
            Request({"type": "http", "client": ("127.0.0.1", 0)}),
        )
        assert response.status_code == 200
        await supervisor.drain(grace_seconds=10)

    [trace] = sink.records
    assert trace.channel_label == "browser"
    assert trace.business_id is None
    assert trace.outcome is CallOutcome.ABANDONED
    assert trace.writes == []
    assert [(error.code, error.kind, error.count) for error in trace.errors] == (
        [(code, ErrorKind.REAL_FAILURE, 1)] if code else []
    )
    assert trace.real_failure == (code is not None)
    assert [(error["error_code"], error["call_id"]) for error in errors] == (
        [(code.value, trace.call_id)] if code else []
    )
    assert [event["tags"]["error_code"] for event in sentry_capture.items("event")] == (
        [code.value] if code else []
    )
    metrics = [item for batch in sentry_capture.items("trace_metric") for item in batch["items"]]
    error_metrics = [item for item in metrics if item["name"] == "voice.error"]
    assert [item["value"] for item in error_metrics] == ([1] if code else [])
    assert all("call_id" not in item["attributes"] for item in error_metrics)
    resolve.assert_awaited_once()
    converse.assert_awaited_once()
    close.assert_awaited_once_with(peer)


async def test_a_failure_closing_the_backend_call_is_reported() -> None:
    class _CannotClose:
        async def close_call(self, call_id: str, outcome: CallOutcome) -> None:
            raise SchedulingBackendUnavailableError

    runner = PipecatConversationRunner(
        factories=_pass_through_factories(),
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[],
        scheduling_backend=cast(SchedulingBackend, _CannotClose()),
    )
    session = build_twilio_session("CA1", None, None).resolve_business("barbershop")
    with reported_error_codes() as codes:
        await runner._close_backend_call(session, CallOutcome.INFO_ONLY)
    assert codes == ["SCHEDULING_BACKEND_UNAVAILABLE"]


async def test_a_booking_flow_needs_a_language_model_that_calls_functions() -> None:
    practice = schedule()
    session = barbershop_phone_call("CA-flow")
    resolution = await practice.resolve_call_business(session)
    assert isinstance(resolution, BusinessResolved)
    runner = PipecatConversationRunner(
        factories=_pass_through_factories(),  # A pass-through processor stands for the model.
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[],
        scheduling_backend=practice,
    )
    audio = AudioFormat(input_sample_rate_hz=8000, output_sample_rate_hz=8000)
    resolved = session.resolve_business(resolution.business_id, resolution.context)
    with pytest.raises(FlowNeedsALanguageModelError):
        await runner.run(LoopbackTransport(), resolved, audio)


class _RecordingTranscriptSink:
    def __init__(self) -> None:
        self.transcripts: list[ConversationTranscript] = []

    async def write(self, transcript: ConversationTranscript) -> None:
        self.transcripts.append(transcript)


async def _a_call_whose_caller_speaks_english(
    contents: dict[str, ConversationContent],
    asked: list[str],
    transcripts: _RecordingTranscriptSink | None = None,
) -> CallTrace:
    """A call without a business: the caller's first turn is in English; then they hang up."""
    stt, sink = ScriptedSpeechToText(), RecordingTraceSink()

    def voice_for(locale: str) -> TTSSettings:
        asked.append(f"voice {locale}")
        return TTSSettings(voice=f"voice-{locale}")

    def hints_for(locale: str) -> STTSettings:
        asked.append(f"hints {locale}")
        return STTSettings(language=locale)

    factories = replace(
        _pass_through_factories(),
        create_stt=lambda: stt,
        tts_settings_for=voice_for,
        stt_settings_for=hints_for,
    )
    runner = PipecatConversationRunner(
        factories=factories,
        contents=contents,
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[sink],
        transcript_sink=transcripts,
    )
    transport = LoopbackTransport()
    session = build_twilio_session("CA-english", "+584120000000", "+13055550100")
    audio = AudioFormat(input_sample_rate_hz=8000, output_sample_rate_hz=8000)
    conversation = asyncio.create_task(runner.run(transport, session, audio))
    await transport.wait_until_ready(timeout_s=10)
    await transport.connect()
    await stt.push_frame(TranscriptionFrame("Hi there", "caller", "now", language=Language.EN_US))
    await asyncio.sleep(0.2)  # The transcript crosses the pipeline.
    await transport.hang_up()
    await asyncio.wait_for(conversation, timeout=10)
    [trace] = sink.records
    return trace


async def test_a_bilingual_call_locks_the_callers_language_on_their_first_turn() -> None:
    asked: list[str] = []
    both = {"es": load_conversation_content("es"), "en": load_conversation_content("en")}
    trace = await _a_call_whose_caller_speaks_english(both, asked)
    assert trace.locked_locale == "en"
    assert asked == ["hints en", "voice en"]


async def test_the_transcript_shows_the_prompt_the_call_ended_with() -> None:
    """A developer reads what the model was last told: the prompt in the caller's language."""
    both = {"es": load_conversation_content("es"), "en": load_conversation_content("en")}
    transcripts = _RecordingTranscriptSink()
    await _a_call_whose_caller_speaks_english(both, [], transcripts)
    [transcript] = transcripts.transcripts
    assert transcript.system_prompt == both["en"].system_prompt


async def test_a_call_with_one_locale_keeps_it_whatever_the_caller_speaks() -> None:
    asked: list[str] = []
    trace = await _a_call_whose_caller_speaks_english({"es": load_conversation_content()}, asked)
    assert trace.locked_locale is None
    assert asked == []

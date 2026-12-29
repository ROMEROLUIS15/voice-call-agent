"""The browser cannot book when its initial business lookup fails."""

import asyncio
from dataclasses import replace
from datetime import date, time
from unittest.mock import AsyncMock

import pytest
from fastapi import Request
from pipecat.audio.vad.vad_analyzer import VADAnalyzer
from pipecat.frames.frames import Frame, LLMContextFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.transcriptions.language import Language

from evals.conversation_harness.loopback_transport import LoopbackTransport
from evals.conversation_harness.scripted_language_model import (
    ScriptedLanguageModel,
    _offered_functions,
)
from evals.conversation_harness.scripted_speech import (
    RecordingTextToSpeech,
    ScriptedSpeechToText,
    scripted_factories,
)
from evals.golden_cases import ExpectedToolCall
from tests.call_trace_factory import SERVICES
from tests.integration.speech_pipeline.test_conversation_runner import RecordingTraceSink
from tests.practice_catalogs import NOW, barbershop_call, schedule
from voice_call_agent.call_supervision.call_supervisor import CallSupervisor
from voice_call_agent.call_transports.browser_webrtc import browser_call, practice_routes
from voice_call_agent.call_transports.browser_webrtc.peer_connection import (
    BrowserAnswer,
    BrowserOffer,
)
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.observability.error_taxonomy import ErrorCode
from voice_call_agent.scheduling_backend.scheduling_errors import SchedulingBackendUnavailableError
from voice_call_agent.scheduling_backend.scheduling_models import AvailableSlots, CallOutcome
from voice_call_agent.speech_pipeline.conversation_runner import PipecatConversationRunner

_REQUEST = "Quiero un corte mañana a las tres de la tarde a nombre de Julia Ejemplo."
_DAY = date(2026, 10, 27)


class _SilentVAD(VADAnalyzer):
    """This test supplies speech frames rather than audio samples."""

    def num_frames_required(self) -> int:
        return 160

    def voice_confidence(self, buffer: bytes) -> float:
        return 0.0


class _BookingModel(ScriptedLanguageModel):
    """Ask for the booking whenever the actual conversation makes it possible."""

    def __init__(self, prompt: str) -> None:
        super().__init__(
            prompt,
            write=ExpectedToolCall(
                name="propose_booking",
                arguments={
                    "service_id": "haircut",
                    "day": _DAY.isoformat(),
                    "start": "15:00",
                    "client_name": "Julia Ejemplo",
                },
            ),
        )
        self.received_request = asyncio.Event()
        self.offered_tools: set[str] = set()

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and _REQUEST in self.caller_messages:
            self.offered_tools.update(_offered_functions(frame.context))
            self.received_request.set()


async def test_practice_cannot_book_after_business_lookup_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = schedule()
    check = barbershop_call("availability-check")
    await backend.resolve_call_business(check)
    before = await backend.availability(check.call_id, "haircut", _DAY)
    assert isinstance(before, AvailableSlots)
    assert time(15) in before.slots
    resolve = AsyncMock(side_effect=SchedulingBackendUnavailableError)
    book = AsyncMock(wraps=backend.book_appointment)
    monkeypatch.setattr(backend, "resolve_call_business", resolve)
    monkeypatch.setattr(backend, "book_appointment", book)

    sink, transport = RecordingTraceSink(), LoopbackTransport()
    model = _BookingModel(load_conversation_content().system_prompt)
    stt = ScriptedSpeechToText(Language.ES)
    runner = PipecatConversationRunner(
        factories=replace(
            scripted_factories(stt, RecordingTextToSpeech(), lambda _: model), create_vad=_SilentVAD
        ),
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[sink],
        scheduling_backend=backend,
        clock=lambda: NOW,
    )
    peer, answer = object(), BrowserAnswer(sdp="answer", type="answer")
    monkeypatch.setattr(practice_routes, "answer_offer", AsyncMock(return_value=(peer, answer)))
    monkeypatch.setattr(browser_call, "wait_until_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(browser_call, "close_peer", AsyncMock())
    monkeypatch.setattr(browser_call, "build_webrtc_transport", lambda _: transport)
    supervisor = CallSupervisor(1)
    endpoints = practice_routes.BrowserPracticeEndpoints(
        supervisor,
        runner,
        backend,
        practice_lines=(),
        page="",
        script="",
        connect_timeout_seconds=1,
    )
    response = await endpoints.receive_offer(
        BrowserOffer(sdp="offer", type="offer"),
        Request({"type": "http", "client": ("127.0.0.1", 0)}),
    )
    assert response.status_code == 200
    try:
        await transport.wait_until_ready(timeout_s=10)
        await transport.connect()
        await stt.caller_says(_REQUEST)
        await asyncio.wait_for(model.received_request.wait(), timeout=5)
    finally:
        await transport.hang_up()
        await supervisor.drain(grace_seconds=10)

    resolve.assert_awaited_once()
    assert model.caller_messages == [_REQUEST]
    assert model.offered_tools == set()
    book.assert_not_awaited()
    assert await backend.availability(check.call_id, "haircut", _DAY) == before
    [trace] = sink.records
    assert trace.business_id is None
    assert trace.outcome is CallOutcome.INFO_ONLY
    assert trace.writes == []
    assert [(error.code, error.count) for error in trace.errors] == [
        (ErrorCode.SCHEDULING_BACKEND_UNAVAILABLE, 1)
    ]

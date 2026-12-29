import pytest
from loguru import logger
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    ClientConnectedFrame,
    Frame,
    InterruptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import FramePushed
from pipecat.observers.user_bot_latency_observer import (
    LatencyBreakdown,
    MeasuredFrom,
    UserBotLatencyObserver,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from tests.unit.observability.latency_breakdowns import breakdown
from voice_call_agent.observability.latency_tracking import CallLatencyTracker
from voice_call_agent.observability.trace_context import CallTraceContext


def test_greeting_and_turns_are_kept_apart() -> None:
    tracker = CallLatencyTracker(CallTraceContext(call_id="CA1", channel_label="twilio"))
    tracker.record(
        breakdown(("speech_synthesis", 0.4), measured_from=MeasuredFrom.CLIENT_CONNECTED)
    )
    tracker.record(breakdown(("llm_inference", 0.5), measured_from=MeasuredFrom.USER_SILENCE))

    assert tracker.greeting_ms == pytest.approx(400)
    assert len(tracker.turns) == 1
    assert tracker.turns[0].llm_ms == pytest.approx(500)


def _tracker() -> CallLatencyTracker:
    return CallLatencyTracker(CallTraceContext(call_id="CA1", channel_label="twilio"))


def _from_connection(secs: float) -> LatencyBreakdown:
    return breakdown(("pipeline", secs), measured_from=MeasuredFrom.CLIENT_CONNECTED)


def test_a_later_measurement_from_the_connection_keeps_the_greeting() -> None:
    tracker = _tracker()
    tracker.record(_from_connection(0.4))
    tracker.record(breakdown(("llm_inference", 0.5), measured_from=MeasuredFrom.USER_SILENCE))
    messages: list[str] = []
    sink = logger.add(messages.append, format="{message}", level="INFO")
    try:
        tracker.record(_from_connection(55.0))
    finally:
        logger.remove(sink)

    assert tracker.greeting_ms == pytest.approx(400)
    assert len(tracker.turns) == 1
    assert [m for m in messages if "latency was not measured" in m]


def test_a_measurement_from_the_connection_after_a_turn_is_not_a_greeting() -> None:
    tracker = _tracker()
    tracker.record(breakdown(("llm_inference", 0.5), measured_from=MeasuredFrom.USER_SILENCE))
    tracker.record(_from_connection(55.0))

    assert tracker.greeting_ms is None


async def test_an_interrupted_turn_of_the_real_observer_keeps_the_greeting() -> None:
    """The interruption clears the turn's start, so the observer counts it from the connection."""
    clock = [1000.0]
    tracker = _tracker()
    observer = UserBotLatencyObserver(time_source=lambda: clock[0])
    breakdowns: list[LatencyBreakdown] = []

    async def collect(_observer: object, measured: LatencyBreakdown) -> None:
        breakdowns.append(measured)

    observer.add_event_handler("on_latency_breakdown", collect)
    source = FrameProcessor()

    async def push(frame: Frame, after_secs: float = 0.0) -> None:
        clock[0] += after_secs
        await observer.on_push_frame(
            FramePushed(source, source, frame, FrameDirection.DOWNSTREAM, timestamp=0)
        )

    await push(ClientConnectedFrame())
    await push(BotStartedSpeakingFrame(), after_secs=0.4)
    await push(VADUserStartedSpeakingFrame(), after_secs=50.0)
    clock[0] += 2.0
    await push(VADUserStoppedSpeakingFrame(timestamp=clock[0], stop_secs=0.2))
    await push(InterruptionFrame())
    await push(BotStartedSpeakingFrame(), after_secs=1.0)
    await observer.cleanup()  # type: ignore[no-untyped-call]  # Pipecat leaves it untyped.

    assert [b.measured_from for b in breakdowns] == [MeasuredFrom.CLIENT_CONNECTED] * 2
    assert breakdowns[1].total_secs > 50
    for measured in breakdowns:
        tracker.record(measured)
    assert tracker.greeting_ms == pytest.approx(400)
    assert tracker.turns == []

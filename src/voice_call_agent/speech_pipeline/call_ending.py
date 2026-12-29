"""How a call ends when the agent does not end it: the caller hangs up, nobody speaks, or the
call reaches its longest duration.

The agent ending it is the booking flow's goodbye (`booking_flow.farewell`).
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner

from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode

SILENCE_LIMIT_SECS = 20.0
"""A call in which nobody speaks for this long is ended: a silent open call holds a call slot.
Measured 2026-12-21 on the practice calls' logs: callers took at most 12.3 s to answer (108 turns,
p95 5.0 s) and the agent at most 8.3 s to reply (125 turns). A model request that failed for longer
(10 s, one retry) would reach it too: that call is already lost. The caller's speech
and transcripts and the agent's speech restart it (Pipecat's idle timeout frames)."""


def report_silence_limit(worker: PipelineWorker) -> None:
    """Records in the call's trace that Pipecat's idle timeout, which cancels the call, ran out."""

    async def on_silence(_worker: PipelineWorker) -> None:
        report_error(ErrorCode.CALL_ENDED_BY_SILENCE)

    worker.add_event_handler("on_idle_timeout", on_silence)


@asynccontextmanager
async def ended_after(runner: WorkerRunner, max_duration_secs: float | None) -> AsyncIterator[None]:
    """Cancels the call, as a hang-up does, if the block outlasts `max_duration_secs`."""

    async def end(seconds: float) -> None:
        await asyncio.sleep(seconds)
        report_error(ErrorCode.CALL_ENDED_BY_MAX_DURATION)
        await runner.cancel()

    limit = None if max_duration_secs is None else asyncio.create_task(end(max_duration_secs))
    try:
        yield
    finally:
        if limit is not None:
            limit.cancel()


def say_goodbye_when_unanswered(
    user_aggregator: FrameProcessor, unanswered: Callable[[], Awaitable[None]]
) -> None:
    """Pipecat's user idle detection, which the booking flow arms only once a call is booked."""

    async def on_idle(_aggregator: FrameProcessor) -> None:
        await unanswered()

    user_aggregator.add_event_handler("on_user_turn_idle", on_idle)


def start_on_connect_and_stop_on_hang_up(
    transport: BaseTransport, runner: WorkerRunner, start: Callable[[], Awaitable[None]]
) -> None:
    async def on_connect(_transport: BaseTransport, _client: object) -> None:
        await start()

    async def stop(_transport: BaseTransport, _client: object) -> None:
        await runner.cancel()

    transport.add_event_handler("on_client_connected", on_connect)
    transport.add_event_handler("on_client_disconnected", stop)

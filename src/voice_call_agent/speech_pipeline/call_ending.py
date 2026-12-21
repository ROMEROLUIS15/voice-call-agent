"""How a call ends when the agent does not end it: the caller hangs up, or nobody speaks.

The agent ending it is the booking flow's `end_call` (`booking_flow.way_out`).
"""

from collections.abc import Awaitable, Callable

from pipecat.pipeline.worker import PipelineWorker
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner

from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode

SILENCE_LIMIT_SECS = 60.0
"""A call in which nobody speaks for this long is ended: a silent open call holds a call slot.
It is well over the longest wait on the providers (a model request is 10 s with one retry, a
backend request 3 s with one retry), so only an abandoned call reaches it. The caller's speech
and transcripts and the agent's speech restart it (Pipecat's idle timeout frames)."""


def report_silence_limit(worker: PipelineWorker) -> None:
    """Records in the call's trace that Pipecat's idle timeout, which cancels the call, ran out."""

    async def on_silence(_worker: PipelineWorker) -> None:
        report_error(ErrorCode.CALL_ENDED_BY_SILENCE)

    worker.add_event_handler("on_idle_timeout", on_silence)


def start_on_connect_and_stop_on_hang_up(
    transport: BaseTransport, runner: WorkerRunner, start: Callable[[], Awaitable[None]]
) -> None:
    async def on_connect(_transport: BaseTransport, _client: object) -> None:
        await start()

    async def stop(_transport: BaseTransport, _client: object) -> None:
        await runner.cancel()

    transport.add_event_handler("on_client_connected", on_connect)
    transport.add_event_handler("on_client_disconnected", stop)

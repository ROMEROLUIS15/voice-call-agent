"""What the two browser entries share: a call slot for an offer, then the call over its peer."""

from collections.abc import Awaitable, Callable

from fastapi import Response, status
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection

from voice_call_agent.call_session.business_resolution import BusinessResolved, BusinessResolver
from voice_call_agent.call_session.session import CallSession
from voice_call_agent.call_supervision.call_supervisor import CallSlot, CallSupervisor
from voice_call_agent.call_transports.browser_webrtc.peer_connection import (
    BrowserAnswer,
    close_peer,
    wait_until_connected,
)
from voice_call_agent.call_transports.pipecat_webrtc_transport import (
    WEBRTC_AUDIO_FORMAT,
    build_webrtc_transport,
)
from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode
from voice_call_agent.scheduling_backend.scheduling_errors import (
    SchedulingBackendError,
    SchedulingBackendUnavailableError,
)
from voice_call_agent.speech_pipeline.conversation_runner import ConversationRunner

AnsweredCall = tuple[CallSlot, SmallWebRTCConnection, BrowserAnswer]


class BrowserCallEndpoints:
    """Base of an entry whose calls a browser page starts with one WebRTC offer."""

    def __init__(
        self,
        supervisor: CallSupervisor,
        conversation_runner: ConversationRunner,
        business_resolver: BusinessResolver | None,
        *,
        connect_timeout_seconds: float,
        entry: str,
        not_connected: ErrorCode,
    ) -> None:
        """`entry` labels the entry's error reports; `not_connected` is its code for a peer
        that never connects."""
        self._supervisor = supervisor
        self._conversation_runner = conversation_runner
        self._business_resolver = business_resolver
        self._connect_timeout_seconds = connect_timeout_seconds
        self._entry = entry
        self._not_connected = not_connected

    async def _answer_in_a_slot(
        self, answer: Callable[[], Awaitable[tuple[SmallWebRTCConnection, BrowserAnswer]]]
    ) -> AnsweredCall | Response:
        """Reserve a call slot and answer the offer; every failure frees the slot."""
        slot = self._supervisor.try_reserve()
        if slot is None:
            report_error(ErrorCode.CALL_REJECTED_NO_SLOT, entry=self._entry)
            return Response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
        try:
            connection, description = await answer()
        except ValueError as error:
            slot.release()
            report_error(ErrorCode.REQUEST_INVALID, error=error, entry=self._entry)
            return Response(status_code=status.HTTP_400_BAD_REQUEST)
        except BaseException:
            slot.release()
            raise
        return slot, connection, description

    async def _converse(self, connection: SmallWebRTCConnection, session: CallSession) -> None:
        """Hold the call once the browser connects, then close its peer."""
        try:
            if not await wait_until_connected(connection, self._connect_timeout_seconds):
                report_error(self._not_connected, call_id=session.call_id)
                return
            session, startup_error = await self._with_business(session)
            transport = build_webrtc_transport(connection)
            await self._conversation_runner.run(
                transport, session, WEBRTC_AUDIO_FORMAT, startup_error=startup_error
            )
        finally:
            await close_peer(connection)

    async def _with_business(self, session: CallSession) -> tuple[CallSession, ErrorCode | None]:
        """The session with the resolved business, and any reported error for its call trace.

        The backend decides from the line the session dialed, as it does from a phone-line
        call's dialed number; without one, the practice schedule picks its default business.
        Unresolved, the call goes on without a business and nothing can be written
        (constitution §3).
        """
        if self._business_resolver is None:
            return session, None
        try:
            resolution = await self._business_resolver.resolve_call_business(session)
        except SchedulingBackendError as error:
            code = (
                ErrorCode.SCHEDULING_BACKEND_UNAVAILABLE
                if isinstance(error, SchedulingBackendUnavailableError)
                else ErrorCode.SCHEDULING_BACKEND_REJECTED
            )
            report_error(code, error=error, call_id=session.call_id)
            return session, code
        if isinstance(resolution, BusinessResolved):
            return session.resolve_business(resolution.business_id, resolution.context), None
        return session, None

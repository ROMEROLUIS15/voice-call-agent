"""Routes of the browser practice entry: the practice page, its script, the lines it can dial and
the WebRTC offer."""

import ipaddress
import uuid
from collections.abc import Sequence
from importlib import resources

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict

from voice_call_agent.call_session.business_resolution import BusinessResolver
from voice_call_agent.call_session.session_builders import build_browser_session
from voice_call_agent.call_supervision.call_supervisor import CallSupervisor
from voice_call_agent.call_transports.browser_webrtc.browser_call import BrowserCallEndpoints
from voice_call_agent.call_transports.browser_webrtc.peer_connection import (
    CONNECT_TIMEOUT_SECONDS,
    BrowserOffer,
    answer_offer,
)
from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode
from voice_call_agent.speech_pipeline.conversation_runner import ConversationRunner

PRACTICE_PAGE_PATH = "/practice"
PRACTICE_SCRIPT_PATH = "/practice/call.js"
LINES_PATH = "/practice/lines"
OFFER_PATH = "/practice/offer"
PRACTICE_PAGE_POLICY = (
    b"default-src 'none'; script-src 'self'; connect-src 'self'; "
    b"base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
"""The page loads its own script and posts its offer to this service; nothing else."""


class PracticeLine(BaseModel):
    """A number the practice page can dial, as a phone-line caller dials a business's number."""

    model_config = ConfigDict(frozen=True)

    number: str
    business_name: str


def build_practice_router(
    supervisor: CallSupervisor,
    conversation_runner: ConversationRunner,
    business_resolver: BusinessResolver | None,
    practice_lines: Sequence[PracticeLine] = (),
    connect_timeout_seconds: float = CONNECT_TIMEOUT_SECONDS,
) -> APIRouter:
    """Router of the practice entry. Reads the page once, at startup."""
    page = resources.files(__package__) / "practice_page"
    endpoints = BrowserPracticeEndpoints(
        supervisor,
        conversation_runner,
        business_resolver,
        practice_lines=tuple(practice_lines),
        page=(page / "index.html").read_text(encoding="utf-8"),
        script=(page / "call.js").read_text(encoding="utf-8"),
        connect_timeout_seconds=connect_timeout_seconds,
    )
    router = APIRouter()
    router.add_api_route(PRACTICE_PAGE_PATH, endpoints.practice_page, methods=["GET"])
    router.add_api_route(PRACTICE_SCRIPT_PATH, endpoints.practice_script, methods=["GET"])
    router.add_api_route(LINES_PATH, endpoints.list_lines, methods=["GET"])
    router.add_api_route(OFFER_PATH, endpoints.receive_offer, methods=["POST"])
    return router


class BrowserPracticeEndpoints(BrowserCallEndpoints):
    """The practice page and the offer that starts a call from it."""

    def __init__(
        self,
        supervisor: CallSupervisor,
        conversation_runner: ConversationRunner,
        business_resolver: BusinessResolver | None,
        *,
        practice_lines: tuple[PracticeLine, ...],
        page: str,
        script: str,
        connect_timeout_seconds: float,
    ) -> None:
        super().__init__(
            supervisor,
            conversation_runner,
            business_resolver,
            connect_timeout_seconds=connect_timeout_seconds,
            entry="browser",
            not_connected=ErrorCode.PRACTICE_CALL_NOT_CONNECTED,
        )
        self._practice_lines = practice_lines
        self._page = page
        self._script = script

    async def practice_page(self) -> Response:
        return HTMLResponse(self._page)

    async def practice_script(self) -> Response:
        return Response(self._script, media_type="text/javascript")

    async def list_lines(self) -> Response:
        """The numbers the page offers to dial; none without a practice schedule."""
        return JSONResponse([line.model_dump() for line in self._practice_lines])

    async def receive_offer(self, offer: BrowserOffer, request: Request) -> Response:
        """Answer the offer of a browser on this machine and start the call."""
        if not _is_loopback(request.client.host if request.client else None):
            report_error(ErrorCode.PRACTICE_CLIENT_NOT_LOCAL, entry="browser")
            return Response(status_code=status.HTTP_403_FORBIDDEN)
        if offer.dialed_number is not None and offer.dialed_number not in {
            line.number for line in self._practice_lines
        }:
            report_error(ErrorCode.REQUEST_INVALID, entry="browser")
            return Response(status_code=status.HTTP_400_BAD_REQUEST)
        answered = await self._answer_in_a_slot(lambda: answer_offer(offer))
        if isinstance(answered, Response):
            return answered
        slot, connection, answer = answered
        session = build_browser_session(f"practice-{uuid.uuid4().hex}", offer.dialed_number)
        self._supervisor.launch(slot, self._converse(connection, session))
        return JSONResponse(answer.model_dump())


def _is_loopback(host: str | None) -> bool:
    """Whether the client address is this machine's.

    A local tunnel that sends `X-Forwarded-For` does not pass for local: uvicorn trusts the proxy
    headers of `TRUSTED_PROXY_ADDRESSES` (`127.0.0.1` by default) and puts the forwarded client
    here. One that strips the header would, which is one reason the entry is development only.
    """
    if host is None:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:  # not an error: a host name, never a loopback address here
        return False

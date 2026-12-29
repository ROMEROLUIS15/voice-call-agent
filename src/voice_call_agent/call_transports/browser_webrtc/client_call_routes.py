"""Routes of the client call page: the page a signed link opens, the check of that link and the
WebRTC offer that starts the call. The business's line and the caller come only from the
verified link; no body can state them."""

import uuid
from collections.abc import Awaitable, Callable
from importlib import resources

from fastapi import APIRouter, Response, status
from fastapi.responses import JSONResponse
from limits.aio.strategies import MovingWindowRateLimiter
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pydantic import BaseModel, ConfigDict, Field

from voice_call_agent.call_session.business_resolution import BusinessResolver
from voice_call_agent.call_session.session_builders import build_client_link_session
from voice_call_agent.call_supervision.call_supervisor import CallSupervisor
from voice_call_agent.call_transports.browser_webrtc.browser_call import BrowserCallEndpoints
from voice_call_agent.call_transports.browser_webrtc.client_call_limits import (
    CallLimitReachedError,
    ClientCallLimits,
)
from voice_call_agent.call_transports.browser_webrtc.client_call_link import (
    MAX_TOKEN_LENGTH,
    ClientCallLink,
    LinkRefusal,
    LinkRefusedError,
    verify_call_link,
)
from voice_call_agent.call_transports.browser_webrtc.peer_connection import (
    BrowserAnswer,
    SessionOffer,
    answer_offer,
)
from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode
from voice_call_agent.settings.sections import ClientCallSettings
from voice_call_agent.speech_pipeline.conversation_runner import ConversationRunner

CALL_PAGE_PATH = "/call"
LINK_PATH = "/call/link"
CALL_OFFER_PATH = "/call/offer"
CALL_PAGE_POLICY = (
    b"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    b"base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
"""The page loads its own script and styles and calls this service; nothing else."""
CLIENT_CONNECT_TIMEOUT_SECONDS = 45.0
"""A client's phone may be on mobile data, with STUN to go through. Kept below Pipecat's own
connecting timeout (60 s), whose close leaves a later close hanging (manifest §10)."""
_PAGE_FILES = (
    (CALL_PAGE_PATH, "index.html", "text/html"),
    ("/call/call.js", "call.js", "text/javascript"),
    ("/call/page.css", "page.css", "text/css"),
    ("/call/page_texts.json", "page_texts.json", "application/json"),
)


class LinkCheck(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    token: str = Field(min_length=1, max_length=MAX_TOKEN_LENGTH)


class ClientCallOffer(SessionOffer):
    """The page's offer: the link's token and nothing about who calls whom."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    token: str = Field(min_length=1, max_length=MAX_TOKEN_LENGTH)


def build_client_call_router(
    supervisor: CallSupervisor,
    conversation_runner: ConversationRunner,
    business_resolver: BusinessResolver | None,
    rate_limiter: MovingWindowRateLimiter,
    settings: ClientCallSettings,
) -> APIRouter:
    """Router of the client call entry. Reads the page's files once, at startup."""
    endpoints = ClientCallEndpoints(
        supervisor,
        conversation_runner,
        business_resolver,
        limits=ClientCallLimits(rate_limiter, settings),
        settings=settings,
    )
    router = APIRouter()
    page = resources.files(__package__) / "client_call_page"
    for path, name, media_type in _PAGE_FILES:
        content = (page / name).read_text(encoding="utf-8")
        router.add_api_route(path, _serve(content, media_type), methods=["GET"])
    router.add_api_route(LINK_PATH, endpoints.check_link, methods=["POST"])
    router.add_api_route(CALL_OFFER_PATH, endpoints.receive_offer, methods=["POST"])
    return router


def _serve(content: str, media_type: str) -> Callable[[], Awaitable[Response]]:
    async def page_file() -> Response:
        return Response(content, media_type=media_type)

    return page_file


class ClientCallEndpoints(BrowserCallEndpoints):
    """What the page asks for with its link."""

    def __init__(
        self,
        supervisor: CallSupervisor,
        conversation_runner: ConversationRunner,
        business_resolver: BusinessResolver | None,
        *,
        limits: ClientCallLimits,
        settings: ClientCallSettings,
    ) -> None:
        super().__init__(
            supervisor,
            conversation_runner,
            business_resolver,
            connect_timeout_seconds=CLIENT_CONNECT_TIMEOUT_SECONDS,
            entry="client_link",
            not_connected=ErrorCode.CLIENT_CALL_NOT_CONNECTED,
        )
        self._limits = limits
        self._settings = settings

    async def check_link(self, body: LinkCheck) -> Response:
        """The business's name and the STUN servers, for a link that still works."""
        link = self._verified(body.token)
        if isinstance(link, Response):
            return link
        ice_servers = [{"urls": url} for url in self._settings.stun_urls]
        return JSONResponse({"business_name": link.business_name, "ice_servers": ice_servers})

    async def receive_offer(self, offer: ClientCallOffer) -> Response:
        """Verify the link again, take a slot, count the call and answer the offer.

        A call refused because every slot is taken is not counted: the client tries again.
        """
        link = self._verified(offer.token)
        if isinstance(link, Response):
            return link

        async def count_and_answer() -> tuple[SmallWebRTCConnection, BrowserAnswer]:
            if not await self._limits.allows(link):
                raise CallLimitReachedError
            return await answer_offer(offer, self._settings.stun_urls)

        try:
            answered = await self._answer_in_a_slot(count_and_answer)
        except CallLimitReachedError:
            report_error(ErrorCode.CLIENT_CALL_LIMIT_REACHED, entry=self._entry)
            return Response(status_code=status.HTTP_429_TOO_MANY_REQUESTS)
        if isinstance(answered, Response):
            return answered
        slot, connection, answer = answered
        session = build_client_link_session(
            f"link-{uuid.uuid4().hex}",
            link.caller,
            link.line,
            self._settings.max_duration_seconds,
        )
        self._supervisor.launch(slot, self._converse(connection, session))
        return JSONResponse(answer.model_dump())

    def _verified(self, token: str) -> ClientCallLink | Response:
        try:
            return verify_call_link(token, self._settings.link_secret)
        except LinkRefusedError as refused:
            report_error(
                ErrorCode.CLIENT_CALL_LINK_REFUSED,
                entry=self._entry,
                reason=refused.reason.value,
            )
            code = "expired" if refused.reason is LinkRefusal.EXPIRED else "invalid"
            return JSONResponse({"error": code}, status_code=status.HTTP_403_FORBIDDEN)

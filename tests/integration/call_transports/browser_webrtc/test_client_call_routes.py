"""The client call page of the real application, with aiortc playing the client's browser."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

import httpx
import pytest
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from fastapi.testclient import TestClient

from tests.app_builder import AppUnderTest
from tests.browser_peer import browser_offer, reported_error_codes, wait_until
from tests.call_trace_factory import SERVICES
from tests.client_call_links import CLIENT_CALL, CLIENT_PHONE, call_link
from tests.integration.speech_pipeline.test_conversation_runner import _pass_through_factories
from tests.practice_catalogs import SPA_NUMBER, schedule
from tests.recording_doubles import RecordingConversationRunner
from voice_call_agent.call_session.session import CallSession
from voice_call_agent.call_transports.browser_webrtc import client_call_routes
from voice_call_agent.call_transports.browser_webrtc.client_call_routes import CALL_PAGE_POLICY
from voice_call_agent.call_transports.pipecat_webrtc_transport import WEBRTC_AUDIO_FORMAT
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.speech_pipeline.conversation_runner import PipecatConversationRunner


def test_the_entry_is_not_mounted_without_its_secret() -> None:
    with TestClient(AppUnderTest().build()) as client:
        assert client.get("/call").status_code == 404
        assert client.post("/call/link", json={"token": "x"}).status_code == 404
        assert client.post("/call/offer", json={}).status_code == 404


@pytest.mark.parametrize(
    ("path", "media_type"),
    [
        ("/call", "text/html"),
        ("/call/call.js", "text/javascript"),
        ("/call/page.css", "text/css"),
        ("/call/page_texts.json", "application/json"),
    ],
)
def test_the_page_and_its_files_are_served_with_safe_headers(path: str, media_type: str) -> None:
    with TestClient(AppUnderTest().build(**CLIENT_CALL)) as client:
        response = client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(media_type)
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    # Nothing keeps the page from the microphone.
    assert "permissions-policy" not in response.headers
    assert "feature-policy" not in response.headers


def test_the_page_has_its_own_policy_and_asks_for_nothing_outside() -> None:
    with TestClient(AppUnderTest().build(**CLIENT_CALL)) as client:
        page = client.get("/call")
        texts = client.get("/call/page_texts.json").json()
    assert page.headers["content-security-policy"] == CALL_PAGE_POLICY.decode()
    assert '<script src="/call/call.js"' in page.text
    assert "playsinline" in page.text
    assert "http://" not in page.text
    assert "https://" not in page.text
    assert texts["es"].keys() == texts["en"].keys()


def test_a_valid_link_tells_the_page_the_business_and_its_stun_servers() -> None:
    settings = CLIENT_CALL | {"webrtc_stun_urls": "stun:stun.example.com:3478"}
    with TestClient(AppUnderTest().build(**settings)) as client:
        response = client.post("/call/link", json={"token": call_link()})
    assert response.status_code == 200
    assert response.json() == {
        "business_name": "Barbería Local",
        "ice_servers": [{"urls": "stun:stun.example.com:3478"}],
    }


@asynccontextmanager
async def _client(app_under_test: AppUnderTest) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app_under_test.build(**CLIENT_CALL))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


async def _call(app_under_test: AppUnderTest, token: str) -> CallSession:
    """Offer with the link, connect as the browser would, and return the session that ran."""
    before = len(app_under_test.runner.calls)
    browser, offer = await browser_offer()
    try:
        async with _client(app_under_test) as client:
            response = await client.post("/call/offer", json=offer | {"token": token})
        assert response.status_code == 200
        await browser.setRemoteDescription(RTCSessionDescription(**response.json()))
        await wait_until(lambda: len(app_under_test.runner.calls) > before)
    finally:
        await browser.close()
    await wait_until(lambda: app_under_test.supervisor.active_calls == 0)
    session, audio_format = app_under_test.runner.calls[-1]
    assert audio_format == WEBRTC_AUDIO_FORMAT
    return session


async def test_a_valid_link_books_a_session_with_its_caller_and_line() -> None:
    session = await _call(AppUnderTest(business_resolver=schedule()), call_link())
    assert session.call_id.startswith("link-")
    assert len(session.call_id) <= 64  # The contract's limit.
    assert session.caller_phone == CLIENT_PHONE
    assert session.dialed_phone == "+13055550101"
    assert not session.identity_verified
    assert session.max_duration_secs == 600
    assert session.trace_context().channel_label == "client_link"


async def test_each_link_reaches_only_its_own_business() -> None:
    app_under_test = AppUnderTest(business_resolver=schedule())
    spa = await _call(app_under_test, call_link(line=SPA_NUMBER, business_name="Barbería Uno"))
    barbershop = await _call(app_under_test, call_link(business_name="Spa Dos"))
    # The line decides, never the name the link shows.
    assert (spa.business_id, barbershop.business_id) == ("spa", "barbershop")


async def test_a_page_that_never_connects_ends_the_call_and_frees_its_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(client_call_routes, "CLIENT_CONNECT_TIMEOUT_SECONDS", 0.2)
    app_under_test = AppUnderTest()
    browser, offer = await browser_offer()  # Its answer is never applied.
    try:
        with reported_error_codes() as codes:
            async with _client(app_under_test) as client:
                response = await client.post("/call/offer", json=offer | {"token": call_link()})
                assert response.status_code == 200
                await wait_until(lambda: app_under_test.supervisor.active_calls == 0)
    finally:
        await browser.close()
    assert codes[0] == "CLIENT_CALL_NOT_CONNECTED"
    assert app_under_test.runner.calls == []


async def test_a_call_at_its_longest_duration_hangs_up_on_the_page() -> None:
    runner = PipecatConversationRunner(
        factories=_pass_through_factories(),
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[],
        silence_limit_secs=5,  # Without the cap the call ends so, and the test fails.
    )
    # The real runner: only it ends a call at its longest duration.
    app_under_test = AppUnderTest(runner=cast(RecordingConversationRunner, runner))
    app = app_under_test.build(**(CLIENT_CALL | {"client_call_max_duration_seconds": 1}))
    browser = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    browser.addTransceiver("audio", direction="sendrecv")
    messages: list[str] = []
    browser.createDataChannel("keep-alive").on("message", messages.append)
    await browser.setLocalDescription(await browser.createOffer())
    offer = {"sdp": browser.localDescription.sdp, "type": "offer", "token": call_link()}
    try:
        with reported_error_codes() as codes:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
                answer = await c.post("/call/offer", json=offer)
            await browser.setRemoteDescription(RTCSessionDescription(**answer.json()))
            await wait_until(lambda: app_under_test.supervisor.active_calls == 0)
            # What the page reads to know the agent hung up.
            await wait_until(lambda: any('"peerLeft"' in message for message in messages))
    finally:
        await browser.close()
    assert "CALL_ENDED_BY_MAX_DURATION" in codes
    assert "CALL_ENDED_BY_SILENCE" not in codes  # The cap ended it, not the safety net.

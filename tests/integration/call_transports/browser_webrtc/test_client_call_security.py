"""Negative security tests of the client call page: every case fails closed, and neither the
link, the client's number nor the business's name is logged."""

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import pytest
from loguru import logger

from tests.app_builder import AppUnderTest
from tests.browser_peer import browser_offer, reported_error_codes, reported_error_fields
from tests.client_call_links import CLIENT_CALL, CLIENT_PHONE, call_link
from voice_call_agent.call_supervision.call_supervisor import CallSupervisor
from voice_call_agent.call_transports.browser_webrtc import client_call_routes
from voice_call_agent.call_transports.browser_webrtc.client_call_limits import ClientCallLimits
from voice_call_agent.call_transports.browser_webrtc.client_call_link import ClientCallLink

SDP_WITHOUT_AUDIO = "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"
UNANSWERABLE = {"sdp": SDP_WITHOUT_AUDIO, "type": "offer"}


def _client(app_under_test: AppUnderTest, **settings: object) -> httpx.AsyncClient:
    app = app_under_test.build(**(CLIENT_CALL | settings))
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


def _refused_tokens() -> dict[str, tuple[str, str]]:
    version, payload, mac = call_link().split(".")
    other_payload = call_link(caller="+13055550188").split(".")[1]
    return {
        "tampered-payload": (f"{version}.{other_payload}.{mac}", "invalid"),
        "tampered-mac": (f"{version}.{payload}.{mac[::-1]}", "invalid"),
        "wrong-secret": (call_link(secret="x" * 40), "invalid"),
        "wrong-version": (f"v2.{payload}.{mac}", "invalid"),
        "expired": (call_link(seconds=-1), "expired"),
        "too-far-ahead": (call_link(seconds=25 * 3600), "invalid"),
        "expiry-beyond-any-clock": (call_link(seconds=10**400), "invalid"),
    }


@pytest.mark.parametrize("case", list(_refused_tokens()))
async def test_a_link_that_is_not_valid_is_refused_on_both_routes(case: str) -> None:
    token, code = _refused_tokens()[case]
    app_under_test = AppUnderTest()
    browser, offer = await browser_offer()
    try:
        with reported_error_codes() as codes:
            async with _client(app_under_test) as client:
                link = await client.post("/call/link", json={"token": token})
                call = await client.post("/call/offer", json=offer | {"token": token})
    finally:
        await browser.close()
    assert (link.status_code, link.json()) == (403, {"error": code})
    assert (call.status_code, call.json()) == (403, {"error": code})
    assert codes == ["CLIENT_CALL_LINK_REFUSED"] * 2
    assert app_under_test.runner.calls == []
    assert app_under_test.supervisor.active_calls == 0


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/call/offer", UNANSWERABLE | {"token": "t", "caller": "+13055550199"}),
        ("/call/offer", UNANSWERABLE | {"token": "t", "line": "+13055550199"}),
        ("/call/offer", UNANSWERABLE | {"token": "t", "business_id": "spa"}),
        ("/call/offer", UNANSWERABLE | {"token": "t", "dialed_number": "+13055550199"}),
        ("/call/offer", UNANSWERABLE),
        ("/call/offer", UNANSWERABLE | {"token": "t" * 5000}),
        ("/call/link", {"token": "t" * 5000}),
        ("/call/link", {"token": "t", "business_name": "Otro"}),
    ],
    ids=[
        "caller",
        "line",
        "business",
        "dialed-number",
        "no-token",
        "oversized-offer-token",
        "oversized-link-token",
        "extra-on-link",
    ],
)
async def test_a_body_that_states_anything_else_is_refused(path: str, body: dict[str, str]) -> None:
    app_under_test = AppUnderTest()
    async with _client(app_under_test) as client:
        response = await client.post(path, json=body)
    assert response.status_code == 422
    assert response.json() == {"error": "unprocessable_entity"}
    assert app_under_test.supervisor.active_calls == 0


async def _offer_statuses(client: httpx.AsyncClient, *tokens: str) -> list[int]:
    # An offer without audio passes the link and the limits, then is refused: no call starts.
    return [
        (await client.post("/call/offer", json=UNANSWERABLE | {"token": token})).status_code
        for token in tokens
    ]


async def test_one_link_starts_a_few_calls_an_hour() -> None:
    app_under_test = AppUnderTest()
    token, another = call_link(), call_link(caller="+13055550188")
    with reported_error_codes() as codes:
        async with _client(app_under_test) as client:
            statuses = await _offer_statuses(client, token, token, token, token, another)
    assert statuses == [400, 400, 400, 429, 400]
    assert codes.count("CLIENT_CALL_LIMIT_REACHED") == 1
    assert app_under_test.supervisor.active_calls == 0


async def test_one_client_number_is_limited_over_all_its_links() -> None:
    async with _client(AppUnderTest(), client_call_caller_rate_limit="2/day") as client:
        statuses = await _offer_statuses(
            client, call_link(), call_link(), call_link(), call_link(caller="+13055550188")
        )
    assert statuses == [400, 400, 429, 400]


async def test_an_invalid_link_does_not_count_against_anyone() -> None:
    forged = call_link(link_id="the-same-link-id-0001", secret="x" * 40)
    genuine = call_link(link_id="the-same-link-id-0001")
    async with _client(AppUnderTest(), client_call_link_rate_limit="1/hour") as client:
        statuses = await _offer_statuses(client, forged, forged, genuine, genuine)
    assert statuses == [403, 403, 400, 429]


@pytest.mark.parametrize("path", ["/call/link", "/call/offer"])
async def test_requests_from_one_address_are_rate_limited(path: str) -> None:
    async with _client(AppUnderTest(), webhook_rate_limit="2/minute") as client:
        statuses = [(await client.post(path, json={})).status_code for _ in range(3)]
    assert statuses == [422, 422, 429]


async def test_an_offer_without_a_free_slot_is_refused() -> None:
    app_under_test = AppUnderTest(supervisor=CallSupervisor(1))
    assert app_under_test.supervisor.try_reserve() is not None
    with reported_error_codes() as codes:
        async with _client(app_under_test) as client:
            statuses = await _offer_statuses(client, call_link())
    assert statuses == [503]
    assert codes == ["CALL_REJECTED_NO_SLOT"]


async def test_a_call_refused_for_lack_of_a_slot_does_not_use_up_the_link() -> None:
    supervisor = CallSupervisor(max_concurrent_calls=1)
    busy = supervisor.try_reserve()
    assert busy is not None
    app_under_test = AppUnderTest(supervisor=supervisor)
    token = call_link()
    async with _client(app_under_test) as client:
        assert await _offer_statuses(client, *[token] * 4) == [503] * 4
        busy.release()
        assert await _offer_statuses(client, token) == [400]


async def test_the_slot_is_taken_before_a_slow_store_counts_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    allows = ClientCallLimits.allows

    async def _slow(limits: ClientCallLimits, link: ClientCallLink) -> bool:
        await asyncio.sleep(0.05)
        return await allows(limits, link)

    monkeypatch.setattr(ClientCallLimits, "allows", _slow)
    app_under_test = AppUnderTest(supervisor=CallSupervisor(1))
    token = call_link()
    async with _client(app_under_test) as client:
        together = await asyncio.gather(*(_offer_statuses(client, token) for _ in range(3)))
        assert sorted(together) == [[400], [503], [503]]
        assert await _offer_statuses(client, token, token, token) == [400, 400, 429]
    assert app_under_test.supervisor.active_calls == 0


async def test_an_unexpected_failure_answering_frees_the_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fails(*_arguments: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(client_call_routes, "answer_offer", _fails)
    app_under_test = AppUnderTest()
    app = app_under_test.build(**CLIENT_CALL)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert await _offer_statuses(client, call_link()) == [500]
    assert app_under_test.supervisor.active_calls == 0


@contextmanager
def _every_log_record() -> Iterator[list[str]]:
    records: list[str] = []
    sink_id = logger.add(records.append, serialize=True, level="DEBUG")
    try:
        yield records
    finally:
        logger.remove(sink_id)


async def test_neither_the_link_the_number_nor_the_name_is_logged() -> None:
    token = call_link(business_name="Negocio Secreto")
    expired = call_link(business_name="Negocio Secreto", seconds=-1)
    with _every_log_record() as records, reported_error_fields() as reports:
        async with _client(AppUnderTest(), client_call_link_rate_limit="1/hour") as client:
            await client.post("/call/link", json={"token": expired})
            await client.post("/call/link", json={"token": token, "extra": CLIENT_PHONE})
            await _offer_statuses(client, token, token)
    written = "".join(records) + json.dumps(reports, default=str)
    assert reports
    for secret in (token, expired, token.split(".")[1], CLIENT_PHONE, "5550177", "Negocio"):
        assert secret not in written

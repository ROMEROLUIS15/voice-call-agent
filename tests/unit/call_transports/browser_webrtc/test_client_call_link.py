"""The signed link a client calls from: only an untouched, current one is accepted."""

import base64
import hashlib
import hmac
import json

import pytest
from pydantic import SecretStr

from voice_call_agent.call_transports.browser_webrtc.client_call_link import (
    MAX_LIFETIME_SECONDS,
    ClientCallLink,
    LinkRefusal,
    LinkRefusedError,
    sign_call_link,
    verify_call_link,
)

SECRET = SecretStr("test-link-secret-of-at-least-32-characters")
NOW = 1_800_000_000


def _link(**changes: object) -> ClientCallLink:
    values: dict[str, object] = {
        "id": "link-id-0123456789",
        "line": "+13055550101",
        "caller": "+13055550177",
        "business_name": "Barbería Local",
        "exp": NOW + 3600,
    }
    return ClientCallLink.model_validate(values | changes)


def _signed_payload(payload: str, version: str = "v1") -> str:
    """A token with any payload and a correct MAC, as a faulty signer would send it."""
    encoded = base64.urlsafe_b64encode(payload.encode()).rstrip(b"=").decode()
    signed = f"{version}.{encoded}"
    digest = hmac.new(SECRET.get_secret_value().encode(), signed.encode(), hashlib.sha256)
    return f"{signed}.{base64.urlsafe_b64encode(digest.digest()).rstrip(b'=').decode()}"


def _refusal(token: str) -> LinkRefusal:
    with pytest.raises(LinkRefusedError) as refused:
        verify_call_link(token, SECRET, now=NOW)
    return refused.value.reason


def test_a_signed_link_is_read_back() -> None:
    token = sign_call_link(_link(), SECRET)
    assert token.startswith("v1.")
    assert verify_call_link(token, SECRET, now=NOW) == _link()


def test_the_documented_format_is_what_is_signed() -> None:
    # Another system signs these links from the contract's description.
    payload = json.dumps(_link().model_dump())
    assert verify_call_link(_signed_payload(payload), SECRET, now=NOW) == _link()


def test_an_altered_payload_or_mac_is_refused() -> None:
    version, payload, mac = sign_call_link(_link(), SECRET).split(".")
    other = sign_call_link(_link(caller="+13055550188"), SECRET).split(".")[1]
    flipped = ("A" if mac[0] != "A" else "B") + mac[1:]
    assert _refusal(f"{version}.{other}.{mac}") is LinkRefusal.BAD_SIGNATURE
    assert _refusal(f"{version}.{payload}.{flipped}") is LinkRefusal.BAD_SIGNATURE


def test_a_link_signed_with_another_secret_is_refused() -> None:
    token = sign_call_link(_link(), SecretStr("another-secret-of-at-least-32-characters"))
    assert _refusal(token) is LinkRefusal.BAD_SIGNATURE


def test_another_version_is_refused() -> None:
    payload = json.dumps(_link().model_dump())
    assert _refusal(_signed_payload(payload, "v2")) is LinkRefusal.MALFORMED


def test_an_expired_link_is_refused() -> None:
    assert _refusal(sign_call_link(_link(exp=NOW), SECRET)) is LinkRefusal.EXPIRED


def test_a_link_that_would_live_too_long_is_refused() -> None:
    longest = sign_call_link(_link(exp=NOW + MAX_LIFETIME_SECONDS), SECRET)
    assert verify_call_link(longest, SECRET, now=NOW).exp == NOW + MAX_LIFETIME_SECONDS
    too_long = sign_call_link(_link(exp=NOW + MAX_LIFETIME_SECONDS + 1), SECRET)
    assert _refusal(too_long) is LinkRefusal.MALFORMED


@pytest.mark.parametrize(
    "token",
    ["", "v1", "v1.a.b.c", "v1..", "v1.ñ.ñ", "v1." + "a" * 5000 + ".b"],
    ids=["empty", "no-parts", "too-many-parts", "empty-parts", "not-ascii", "oversized"],
)
def test_a_token_that_is_not_one_is_refused(token: str) -> None:
    assert _refusal(token) in {LinkRefusal.MALFORMED, LinkRefusal.BAD_SIGNATURE}


@pytest.mark.parametrize(
    "changes",
    [
        {"business_id": "another-business"},
        {"id": "short"},
        {"id": "x" * 65},
        {"line": "13055550101"},
        {"caller": "anonymous"},
        {"business_name": ""},
        {"business_name": "x" * 121},
        {"exp": str(NOW + 60)},
    ],
    ids=["extra", "short-id", "long-id", "line", "caller", "no-name", "long-name", "text-exp"],
)
def test_a_signed_payload_outside_the_contract_is_refused(changes: dict[str, object]) -> None:
    payload = json.dumps(_link().model_dump() | changes)
    with pytest.raises(LinkRefusedError) as refused:
        verify_call_link(_signed_payload(payload), SECRET, now=NOW)
    assert refused.value.reason is LinkRefusal.MALFORMED
    # Neither the number nor the name travels in the error, its cause included.
    assert refused.value.__cause__ is None
    assert refused.value.__suppress_context__
    assert "5550177" not in str(refused.value)

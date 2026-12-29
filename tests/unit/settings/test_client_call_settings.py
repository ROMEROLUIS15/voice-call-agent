"""The client call page's variables: enabled by its secret, refused when unsafe."""

import pytest
from pydantic import ValidationError

from tests.settings_factory import make_service_settings

SECRET = "test-link-secret-of-at-least-32-characters"
ENABLED = {"client_call_link_secret": SECRET, "scheduling_backend": "practice"}


def test_without_its_secret_the_entry_is_off() -> None:
    assert make_service_settings().client_call() is None


def test_the_entry_works_in_production_with_an_api_backend() -> None:
    settings = make_service_settings(
        client_call_link_secret=SECRET,
        environment="production",
        scheduling_backend="api",
        scheduling_api_url="https://backend.example.com",
        scheduling_api_signing_secret="signing-secret",
    )
    client_call = settings.client_call()
    assert client_call is not None
    assert client_call.link_rate_limit == "3/hour"
    assert client_call.caller_rate_limit == "10/day"
    assert client_call.max_duration_seconds == 600
    assert client_call.stun_urls == ("stun:stun.l.google.com:19302",)


def test_a_short_secret_is_refused_without_quoting_it() -> None:
    with pytest.raises(ValidationError, match="at least 32") as refused:
        make_service_settings(
            **(ENABLED | {"client_call_link_secret": "s" * 31}), environment="development"
        )
    assert "s" * 31 not in str(refused.value)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"scheduling_backend": "none"}, "needs a SCHEDULING_BACKEND"),
        ({"client_call_link_rate_limit": "often"}, "CLIENT_CALL_LINK_RATE_LIMIT"),
        ({"client_call_caller_rate_limit": "often"}, "CLIENT_CALL_CALLER_RATE_LIMIT"),
        ({"webrtc_stun_urls": "https://example.com"}, "WEBRTC_STUN_URLS"),
    ],
    ids=["no-backend", "link-limit", "caller-limit", "stun-url"],
)
def test_an_unsafe_or_incomplete_setting_is_refused(changes: dict[str, str], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        make_service_settings(**(ENABLED | changes), environment="development")

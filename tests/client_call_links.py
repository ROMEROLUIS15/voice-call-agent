"""Settings of an app with the client call page, and links signed for it."""

import time
import uuid

from pydantic import SecretStr

from voice_call_agent.call_transports.browser_webrtc.client_call_link import (
    ClientCallLink,
    sign_call_link,
)

LINK_SECRET = "test-link-secret-of-at-least-32-characters"
CLIENT_PHONE = "+13055550177"
BUSINESS_LINE = "+13055550101"
CLIENT_CALL: dict[str, object] = {
    "client_call_link_secret": LINK_SECRET,
    "environment": "production",
    "scheduling_backend": "api",
    "scheduling_api_url": "https://backend.example.com",
    "scheduling_api_signing_secret": "signing-secret",
    "webrtc_stun_urls": "",  # Host addresses only: tests never leave the machine.
}


def call_link(
    *,
    link_id: str | None = None,
    line: str = BUSINESS_LINE,
    caller: str = CLIENT_PHONE,
    business_name: str = "Barbería Local",
    seconds: int = 600,
    secret: str = LINK_SECRET,
) -> str:
    """A token valid for `seconds` from now."""
    link = ClientCallLink(
        id=link_id or uuid.uuid4().hex,
        line=line,
        caller=caller,
        business_name=business_name,
        exp=int(time.time()) + seconds,
    )
    return sign_call_link(link, SecretStr(secret))

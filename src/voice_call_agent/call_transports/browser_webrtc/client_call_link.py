"""The signed link a business's client calls from: `v1.<payload>.<mac>`, both base64url without
padding, the MAC an HMAC-SHA256 over `v1.<payload>` (the contract's "Client call link").

The link travels in the page URL's fragment, which no server receives. Its content is personal
data: it is never logged, and a refusal says why without quoting it.

Run as a module to make one in development:
`python -m voice_call_agent.call_transports.browser_webrtc.client_call_link --help`.
"""

import argparse
import base64
import hashlib
import hmac
import secrets
import sys
import time
from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from voice_call_agent.settings.service_settings import ServiceSettings

VERSION = "v1"
MAX_LIFETIME_SECONDS = 24 * 60 * 60
"""A link whose expiry is further ahead than this is refused, whoever signed it."""
MAX_TOKEN_LENGTH = 4096
"""Room for the longest name, every character escaped by the signer's JSON."""
_DEFAULT_LIFETIME_MINUTES = 60
_E164 = r"^\+[1-9][0-9]{6,14}$"


class LinkRefusal(StrEnum):
    MALFORMED = "malformed"
    BAD_SIGNATURE = "bad_signature"
    EXPIRED = "expired"


class LinkRefusedError(ValueError):
    def __init__(self, reason: LinkRefusal) -> None:
        super().__init__(f"call link refused: {reason.value}")
        self.reason = reason


class ClientCallLink(BaseModel):
    """What a link states: who calls which business's line, and until when."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, hide_input_in_errors=True)

    id: str = Field(min_length=16, max_length=64)
    """Random; the calls a link may start are counted under it."""
    line: str = Field(pattern=_E164)
    """The number of the business's line: the scheduling backend finds the business from it."""
    caller: str = Field(pattern=_E164)
    business_name: str = Field(min_length=1, max_length=120)
    """Shown on the page only; it decides nothing."""
    exp: int
    """Unix seconds after which the link no longer works."""


def sign_call_link(link: ClientCallLink, secret: SecretStr) -> str:
    signed = f"{VERSION}.{_encode(link.model_dump_json().encode())}"
    return f"{signed}.{_mac(signed, secret)}"


def verify_call_link(token: str, secret: SecretStr, now: float | None = None) -> ClientCallLink:
    """The link a token states. The MAC is checked before anything of the payload is read."""
    if len(token) > MAX_TOKEN_LENGTH or not token.isascii():
        raise LinkRefusedError(LinkRefusal.MALFORMED)
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != VERSION:
        raise LinkRefusedError(LinkRefusal.MALFORMED)
    version, payload, mac = parts
    if not hmac.compare_digest(mac.encode(), _mac(f"{version}.{payload}", secret).encode()):
        raise LinkRefusedError(LinkRefusal.BAD_SIGNATURE)
    try:
        link = ClientCallLink.model_validate_json(_decode(payload))
    except ValueError:  # `ValidationError` and bad base64; their messages quote the payload
        raise LinkRefusedError(LinkRefusal.MALFORMED) from None
    current = time.time() if now is None else now
    if link.exp <= current:
        raise LinkRefusedError(LinkRefusal.EXPIRED)
    if link.exp > current + MAX_LIFETIME_SECONDS:
        raise LinkRefusedError(LinkRefusal.MALFORMED)
    return link


def main(arguments: Sequence[str] | None = None) -> None:
    """Print a link signed with `CLIENT_CALL_LINK_SECRET`, for development."""
    parser = argparse.ArgumentParser(description="Make a client call link.")
    parser.add_argument("--line", required=True, help="the business's line, E.164")
    parser.add_argument("--caller", required=True, help="the client's number, E.164")
    parser.add_argument("--business-name", required=True)
    parser.add_argument("--base-url", required=True, help="for instance http://localhost:8000")
    parser.add_argument("--minutes", type=int, default=_DEFAULT_LIFETIME_MINUTES)
    options = parser.parse_args(arguments)
    client_call = ServiceSettings().client_call()
    if client_call is None:
        parser.error("set CLIENT_CALL_LINK_SECRET")
    if not 0 < options.minutes * 60 <= MAX_LIFETIME_SECONDS:
        parser.error("--minutes takes 1 to 1440")
    try:
        link = ClientCallLink(
            id=secrets.token_urlsafe(16),
            line=options.line,
            caller=options.caller,
            business_name=options.business_name,
            exp=int(time.time()) + options.minutes * 60,
        )
    except ValidationError as error:  # not an error: the command tells its user
        parser.error(str(error))
    token = sign_call_link(link, client_call.link_secret)
    sys.stdout.write(f"{options.base_url.rstrip('/')}/call#{token}\n")


def _mac(signed: str, secret: SecretStr) -> str:
    key = secret.get_secret_value().encode()
    return _encode(hmac.new(key, signed.encode(), hashlib.sha256).digest())


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


if __name__ == "__main__":
    main()

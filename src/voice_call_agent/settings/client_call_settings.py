"""Variables of the client call page: the entry is enabled by its signing secret, needs a
scheduling backend, and unlike the practice entry is allowed in production."""

import re

from limits import parse
from pydantic import Field, SecretStr

from voice_call_agent.settings.scheduling_variables import SchedulingVariables
from voice_call_agent.settings.sections import (
    ClientCallSettings,
    SchedulingBackendKind,
    comma_separated,
)
from voice_call_agent.settings.settings_errors import IncompleteSettingsError, UnsafeSettingsError

_MIN_SECRET_LENGTH = 32
_STUN_URL = re.compile(r"stuns?:[A-Za-z0-9.-]+(:\d{1,5})?")


class ClientCallVariables(SchedulingVariables):
    """Read as part of `ServiceSettings`, whose configuration it shares."""

    client_call_link_secret: SecretStr | None = None
    client_call_link_rate_limit: str = "3/hour"
    client_call_caller_rate_limit: str = "10/day"
    client_call_max_duration_seconds: float = Field(default=600.0, gt=0, le=3600)
    webrtc_stun_urls: str = "stun:stun.l.google.com:19302"

    def check_client_call(self) -> None:
        secret = self.client_call_link_secret
        if secret is None:
            return
        if len(secret.get_secret_value()) < _MIN_SECRET_LENGTH:
            raise UnsafeSettingsError("CLIENT_CALL_LINK_SECRET needs at least 32 characters")
        if self.scheduling_backend is SchedulingBackendKind.NONE:
            raise IncompleteSettingsError("CLIENT_CALL_LINK_SECRET needs a SCHEDULING_BACKEND")
        for name, limit in (
            ("CLIENT_CALL_LINK_RATE_LIMIT", self.client_call_link_rate_limit),
            ("CLIENT_CALL_CALLER_RATE_LIMIT", self.client_call_caller_rate_limit),
        ):
            try:
                parse(limit)
            except ValueError as error:
                raise UnsafeSettingsError(f"{name} is not a valid rate limit") from error
        if not all(_STUN_URL.fullmatch(url) for url in comma_separated(self.webrtc_stun_urls)):
            raise UnsafeSettingsError("WEBRTC_STUN_URLS takes `stun:host:port`, comma separated")

    def client_call(self) -> ClientCallSettings | None:
        """The client call entry's settings, or `None` when the entry is disabled."""
        if self.client_call_link_secret is None:
            return None
        return ClientCallSettings(
            link_secret=self.client_call_link_secret,
            link_rate_limit=self.client_call_link_rate_limit,
            caller_rate_limit=self.client_call_caller_rate_limit,
            max_duration_seconds=self.client_call_max_duration_seconds,
            stun_urls=comma_separated(self.webrtc_stun_urls),
        )

"""Variables of the scheduling backend: which one, and how to reach its API."""

from pydantic import Field, HttpUrl, SecretStr
from pydantic_settings import BaseSettings

from voice_call_agent.settings.sections import (
    PracticeLinesSpec,
    SchedulingApiSettings,
    SchedulingBackendKind,
)
from voice_call_agent.settings.settings_errors import IncompleteSettingsError, UnsafeSettingsError


class SchedulingVariables(BaseSettings):
    """Read as part of `ServiceSettings`, whose configuration it shares."""

    scheduling_backend: SchedulingBackendKind = SchedulingBackendKind.NONE
    scheduling_api_url: HttpUrl | None = None
    scheduling_api_signing_secret: SecretStr | None = None
    scheduling_api_region: str = Field(default="", pattern=r"^([a-z]{2}-[a-z]+-[0-9])?$")
    practice_lines: PracticeLinesSpec = ""

    def check_scheduling_api(self, *, production: bool) -> None:
        url, secret = self.scheduling_api_url, self.scheduling_api_signing_secret
        if self.scheduling_backend is SchedulingBackendKind.API and (url is None or secret is None):
            raise IncompleteSettingsError(
                "SCHEDULING_BACKEND=api needs SCHEDULING_API_URL and SCHEDULING_API_SIGNING_SECRET"
            )
        if url and url.scheme != "https" and production:
            raise UnsafeSettingsError("SCHEDULING_API_URL must use https outside development")

    def scheduling_api(self) -> SchedulingApiSettings | None:
        """The scheduling backend's HTTP API when it is the chosen backend; `None` otherwise."""
        url, secret = self.scheduling_api_url, self.scheduling_api_signing_secret
        if self.scheduling_backend is not SchedulingBackendKind.API or not (url and secret):
            return None  # Not chosen; an incomplete choice is refused at startup.
        return SchedulingApiSettings(
            base_url=str(url).rstrip("/"),
            signing_secret=secret,
            region=self.scheduling_api_region or None,
        )

"""Typed configuration sections. Each component receives only the section it needs."""

import re
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Protocol

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, HttpUrl, SecretStr

from voice_call_agent.settings.settings_errors import IncompleteSettingsError


class _Section(BaseModel):
    model_config = ConfigDict(frozen=True)


class ServerSettings(_Section):
    """HTTP server bind address."""

    host: str
    port: int


class SpeechSettings(_Section):
    """Speech-to-text and text-to-speech."""

    deepgram_api_key: SecretStr
    stt_model: str
    eot_threshold: float
    """Confidence the speech-to-text needs to end the caller's turn."""
    eot_timeout_ms: int
    """Silence after which the speech-to-text ends the turn whatever its confidence."""
    tts_voice: str
    """The voice of the default locale (Spanish)."""
    tts_voice_en: str
    """The voice of a call locked to English."""
    eager_eot_threshold: float | None = None
    """Confidence of a predicted end of turn the model starts on; `None` waits for the end."""

    @property
    def voices(self) -> dict[str, str]:
        """The text-to-speech voice of each locale, the only place a locale gets one: the
        composition root checks every supported locale has its voice at startup."""
        return {"es": self.tts_voice, "en": self.tts_voice_en}


class LanguageModelProvider(StrEnum):
    """Supported language model providers."""

    GROQ = "groq"
    GOOGLE = "google"
    OPENAI = "openai"
    OPENROUTER = "openrouter"
    """Groq's model through OpenRouter, for networks Groq refuses (manifest §10)."""


class ReasoningEffort(StrEnum):
    """How much the model reasons before it answers (OpenRouter's `reasoning.effort`)."""

    NONE = "none"
    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class LanguageModelSettings(_Section):
    """Language model used for the conversation."""

    provider: LanguageModelProvider
    api_key: SecretStr
    model: str | None
    """`None` keeps Pipecat's default model for the provider."""
    request_timeout_seconds: float = Field(gt=0)
    stall_timeout_seconds: float = Field(default=3.0, gt=0)
    """Time the model has to show life before the request goes to the fallback provider."""
    reasoning_effort: ReasoningEffort = ReasoningEffort.LOW
    """Sent to OpenRouter's models; low unless a candidate is measured otherwise."""


class SchedulingBackendKind(StrEnum):
    """Where the agent reads and writes appointments."""

    NONE = "none"
    """No backend yet (phase 0): the agent converses and books nothing."""
    PRACTICE = "practice"
    """The in-memory practice schedule with fictitious businesses; development only."""
    API = "api"
    """The scheduling backend's HTTP API, every request signed (contract §2)."""


_PRACTICE_LINE = re.compile(r"\+1\d{3}55501\d{2}=[^;=]+")


def practice_lines(spec: str) -> tuple[tuple[str, str], ...]:
    """`number=Business name;…` as (number, name) pairs; every number in 555-0100 to 555-0199,
    the range reserved for fiction, so a practice page can never dial a real business's line."""
    entries = [entry.strip() for entry in spec.split(";") if entry.strip()]
    for entry in entries:
        if not _PRACTICE_LINE.fullmatch(entry):
            raise ValueError(
                "PRACTICE_LINES takes `+1NNN55501NN=Business name;…` (fictitious numbers)"
            )
    return tuple((number, name.strip()) for number, name in (e.split("=", 1) for e in entries))


PracticeLinesSpec = Annotated[str, AfterValidator(lambda spec: (practice_lines(spec), spec)[1])]
"""Practice lines a browser practice call can dial when the backend is an API (development)."""


class SchedulingApiSettings(_Section):
    """The scheduling backend's HTTP API: where it is and the secret requests are signed with."""

    base_url: str
    signing_secret: SecretStr
    read_timeout_seconds: float = Field(default=1.5, gt=0)
    """Contract §7: the caller is waiting."""
    write_timeout_seconds: float = Field(default=3.0, gt=0)
    region: str | None = Field(default=None, pattern=r"^[a-z]{2}-[a-z]+-[0-9]$")
    """Region the API's functions run in, near its database; `None` lets the host choose."""


class TwilioMediaStreamsSettings(_Section):
    """Phone-line entry."""

    public_base_url: HttpUrl
    """Exact public URL Twilio calls (ngrok in development); Twilio signs webhooks with it."""
    account_sid: str
    auth_token: SecretStr
    handshake_timeout_seconds: float = Field(gt=0)
    """Maximum wait for the Media Stream `start` event after the WebSocket opens."""
    api_timeout_seconds: float = Field(gt=0)
    """Timeout of each Twilio REST request (ending a call)."""


class WhatsAppCallingSettings(_Section):
    """WhatsApp Cloud API Calling entry."""

    access_token: SecretStr
    phone_number_id: str
    app_secret: SecretStr
    """Meta app secret; signs every webhook (`X-Hub-Signature-256`)."""
    verify_token: SecretStr
    """Token Meta echoes when subscribing the webhook."""
    graph_api_timeout_seconds: float = Field(gt=0)
    """Timeout of each Graph API request (pre-accept, accept, reject, terminate)."""


class ClientCallSettings(_Section):
    """The client call page: the link's signing secret and what bounds its calls."""

    link_secret: SecretStr
    link_rate_limit: str
    """Calls one link may start, in `limits` syntax (`3/hour`)."""
    caller_rate_limit: str
    """Calls one caller number may start, over all its links."""
    max_duration_seconds: float = Field(gt=0)
    stun_urls: tuple[str, ...]
    """STUN servers of the service and of the page; empty: only host addresses."""


class CallSupervisionSettings(_Section):
    """Per-instance concurrency limit and shutdown behaviour."""

    max_concurrent_calls: int = Field(ge=1)
    shutdown_grace_seconds: float = Field(ge=0)
    """How long a shutdown waits for in-progress calls before cutting them."""


class CallTraceLogSettings(_Section):
    """Where per-call traces are stored locally (one JSON line per call)."""

    path: Path


class ConversationTranscriptSettings(_Section):
    """Where each call leaves what was said: development only (ADR 0017)."""

    directory: Path


class LogFormat(StrEnum):
    """Log output format."""

    JSON = "json"
    TEXT = "text"


class LogSettings(_Section):
    """Log level and format, and the development log file if any."""

    level: str
    output_format: LogFormat
    file_path: Path | None = None
    """Development only: a copy of the log at `file_level`, which may hold conversation content."""
    file_level: str = "DEBUG"


class DeploymentEnvironment(StrEnum):
    """Where the service runs. Production is the default: secure unless told otherwise."""

    PRODUCTION = "production"
    DEVELOPMENT = "development"


class HttpHardeningSettings(_Section):
    """HTTP surface of the service (constitution §15)."""

    environment: DeploymentEnvironment
    allowed_hosts: tuple[str, ...]
    """`Host` values the service answers to; anything else gets `400`."""
    trusted_proxy_addresses: str
    """Proxies whose `X-Forwarded-*` headers are trusted (uvicorn `forwarded_allow_ips`)."""
    cors_allowed_origins: tuple[str, ...]
    """Empty: CORS stays closed. Never `*`."""
    max_request_body_bytes: int = Field(gt=0)
    max_websocket_message_bytes: int = Field(gt=0)

    @property
    def is_production(self) -> bool:
        return self.environment is DeploymentEnvironment.PRODUCTION


class WebhookProtectionSettings(_Section):
    """Rate limiting and replay protection of the call entries."""

    rate_limit: str
    """Per client address and route, in `limits` syntax (`60/minute`)."""
    rate_limit_storage_uri: str
    """`async+memory://` per instance; a shared store (`async+redis://…`) for several instances."""
    replay_window_seconds: float = Field(gt=0)
    """How long an event id is remembered to reject repeats."""
    connect_event_max_age_seconds: float = Field(gt=0)
    """Older WhatsApp `connect` events are dropped: Meta allows ~30-60 s to accept a call."""


class ErrorTrackingSettings(_Section):
    """Error tracking and per-call traces in Sentry (ADR 0009). Disabled without a DSN."""

    dsn: SecretStr | None
    environment: DeploymentEnvironment
    release: str
    traces_sample_rate: float = Field(ge=0, le=1)


def comma_separated(value: str) -> tuple[str, ...]:
    """`a, b,c` as `("a", "b", "c")`; blank items dropped."""
    return tuple(item.strip() for item in value.split(",") if item.strip())


def require_complete_group(group: str, *values: object) -> None:
    """A group of settings is set whole or not at all."""
    present = [value is not None for value in values]
    if any(present) and not all(present):
        raise IncompleteSettingsError(f"Incomplete {group} settings: set all of them or none")


class ProviderKeys(Protocol):
    """Settings that name a language model provider and carry each provider's key."""

    llm_provider: LanguageModelProvider
    groq_api_key: SecretStr | None
    google_api_key: SecretStr | None
    openai_api_key: SecretStr | None
    openrouter_api_key: SecretStr | None


def language_model_key(settings: ProviderKeys) -> SecretStr | None:
    """The selected provider's key: only that one is required."""
    return {
        LanguageModelProvider.GROQ: settings.groq_api_key,
        LanguageModelProvider.GOOGLE: settings.google_api_key,
        LanguageModelProvider.OPENAI: settings.openai_api_key,
        LanguageModelProvider.OPENROUTER: settings.openrouter_api_key,
    }[settings.llm_provider]

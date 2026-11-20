"""Service settings read from environment variables (and from `.env` in development).

An entry (phone line, WhatsApp) is enabled only when its group of variables is complete; a
partial group is a startup error, not an entry that fails on its first call. The browser
practice entry is enabled explicitly, and only in development.
"""

from importlib.metadata import version
from pathlib import Path
from typing import Self

from limits import parse
from pydantic import Field, HttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from voice_call_agent.settings.development_only import refuse_development_only
from voice_call_agent.settings.sections import (
    CallSupervisionSettings,
    CallTraceLogSettings,
    ConversationTranscriptSettings,
    DeploymentEnvironment,
    ErrorTrackingSettings,
    HttpHardeningSettings,
    LanguageModelProvider,
    LanguageModelSettings,
    LogFormat,
    LogSettings,
    PracticeLinesSpec,
    SchedulingApiSettings,
    SchedulingBackendKind,
    ServerSettings,
    SpeechSettings,
    TwilioMediaStreamsSettings,
    WebhookProtectionSettings,
    WhatsAppCallingSettings,
    comma_separated,
    require_complete_group,
)
from voice_call_agent.settings.settings_errors import IncompleteSettingsError, UnsafeSettingsError


class ServiceSettings(BaseSettings):
    """Environment variables of the service. Documented in `.env.example`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    host: str = "127.0.0.1"
    port: int = 8000

    deepgram_api_key: SecretStr
    stt_model: str = "flux-general-multi"
    stt_eot_threshold: float = Field(default=0.8, ge=0.5, le=1.0)
    """Flux's end-of-turn confidence: higher waits longer before answering (manifest §10)."""
    stt_eot_timeout_ms: int = Field(default=2500, ge=500, le=10_000)
    """Silence after which Flux ends the turn whatever its confidence (manifest §10)."""
    stt_eager_eot_threshold: float | None = Field(default=None, ge=0.3, le=0.9)
    """Flux's predicted end of turn: the model starts on a prediction above this confidence and
    its answer is thrown away if the caller goes on. Off until measured (manifest §10)."""
    tts_voice: str = "aura-2-selena-es"

    llm_provider: LanguageModelProvider = LanguageModelProvider.OPENROUTER
    """OpenRouter, to Together then Venice (manifest §7, ADR 0020)."""
    llm_model: str | None = None
    llm_request_timeout_seconds: float = 10.0
    llm_stall_timeout_seconds: float = Field(default=3.0, gt=0, le=10.0)
    groq_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None

    public_base_url: HttpUrl | None = None
    twilio_account_sid: str | None = None
    twilio_auth_token: SecretStr | None = None
    twilio_handshake_timeout_seconds: float = 5.0
    twilio_api_timeout_seconds: float = 5.0

    whatsapp_access_token: SecretStr | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_app_secret: SecretStr | None = None
    whatsapp_verify_token: SecretStr | None = None
    whatsapp_graph_api_timeout_seconds: float = 5.0

    browser_practice_enabled: bool = False
    """Practice calls from a browser on this machine (development only, ADR 0015)."""
    scheduling_backend: SchedulingBackendKind = SchedulingBackendKind.NONE
    scheduling_api_url: HttpUrl | None = None
    scheduling_api_signing_secret: SecretStr | None = None
    scheduling_api_region: str = Field(default="", pattern=r"^([a-z]{2}-[a-z]+-[0-9])?$")
    practice_lines: PracticeLinesSpec = ""

    max_concurrent_calls: int = 10
    shutdown_grace_seconds: float = 300.0

    environment: DeploymentEnvironment = DeploymentEnvironment.PRODUCTION
    allowed_hosts: str = "localhost,127.0.0.1"
    trusted_proxy_addresses: str = "127.0.0.1"
    cors_allowed_origins: str = ""
    max_request_body_bytes: int = 65_536
    max_websocket_message_bytes: int = 65_536

    webhook_rate_limit: str = "60/minute"
    rate_limit_storage_uri: str = "async+memory://"
    replay_window_seconds: float = 300.0
    meta_connect_max_age_seconds: float = 60.0

    call_trace_log_path: Path = Path("var/call_traces.jsonl")
    conversation_transcripts_dir: Path | None = None
    """A text file per call with what was said (development only, ADR 0017)."""
    sentry_dsn: SecretStr | None = None
    sentry_traces_sample_rate: float = 1.0
    log_level: str = "INFO"
    log_format: LogFormat = LogFormat.JSON
    log_file_path: Path | None = None
    log_file_level: str = "DEBUG"

    @model_validator(mode="after")
    def _check_groups(self) -> Self:
        if self._llm_api_key() is None:
            raise IncompleteSettingsError(f"Missing API key for LLM provider '{self.llm_provider}'")
        require_complete_group(
            "Twilio Media Streams",
            self.public_base_url,
            self.twilio_account_sid,
            self.twilio_auth_token,
        )
        require_complete_group(
            "WhatsApp Calling",
            self.whatsapp_access_token,
            self.whatsapp_phone_number_id,
            self.whatsapp_app_secret,
            self.whatsapp_verify_token,
        )
        self._check_scheduling_api()
        eager = self.stt_eager_eot_threshold
        if eager is not None and eager >= self.stt_eot_threshold:
            raise ValueError(
                "STT_EAGER_EOT_THRESHOLD must be below STT_EOT_THRESHOLD: a prediction needs less "
                "confidence than the end of turn it comes before"
            )
        if self.environment is DeploymentEnvironment.PRODUCTION:
            refuse_development_only(
                {
                    "BROWSER_PRACTICE_ENABLED": self.browser_practice_enabled,
                    "SCHEDULING_BACKEND=practice": (
                        self.scheduling_backend is SchedulingBackendKind.PRACTICE
                    ),
                    "CONVERSATION_TRANSCRIPTS_DIR": self.conversation_transcripts_dir is not None,
                    "LOG_FILE_PATH": self.log_file_path is not None,
                }
            )
        if "*" in comma_separated(self.cors_allowed_origins):
            raise UnsafeSettingsError("CORS_ALLOWED_ORIGINS must list explicit origins, never '*'")
        try:
            parse(self.webhook_rate_limit)
        except ValueError as error:
            raise UnsafeSettingsError("WEBHOOK_RATE_LIMIT is not a valid rate limit") from error
        return self

    def server(self) -> ServerSettings:
        return ServerSettings(host=self.host, port=self.port)

    def speech(self) -> SpeechSettings:
        return SpeechSettings(
            deepgram_api_key=self.deepgram_api_key,
            stt_model=self.stt_model,
            eot_threshold=self.stt_eot_threshold,
            eot_timeout_ms=self.stt_eot_timeout_ms,
            eager_eot_threshold=self.stt_eager_eot_threshold,
            tts_voice=self.tts_voice,
        )

    def language_model(self) -> LanguageModelSettings:
        api_key = self._llm_api_key()
        if api_key is None:  # Already rejected by the validator; repeated for the type checker.
            raise IncompleteSettingsError(f"Missing API key for LLM provider '{self.llm_provider}'")
        return LanguageModelSettings(
            provider=self.llm_provider,
            api_key=api_key,
            model=self.llm_model,
            request_timeout_seconds=self.llm_request_timeout_seconds,
            stall_timeout_seconds=self.llm_stall_timeout_seconds,
        )

    def twilio_media_streams(self) -> TwilioMediaStreamsSettings | None:
        """Phone-line entry settings, or `None` when the entry is disabled."""
        if not (self.public_base_url and self.twilio_account_sid and self.twilio_auth_token):
            return None
        return TwilioMediaStreamsSettings(
            public_base_url=self.public_base_url,
            account_sid=self.twilio_account_sid,
            auth_token=self.twilio_auth_token,
            handshake_timeout_seconds=self.twilio_handshake_timeout_seconds,
            api_timeout_seconds=self.twilio_api_timeout_seconds,
        )

    def whatsapp_calling(self) -> WhatsAppCallingSettings | None:
        """WhatsApp entry settings, or `None` when the entry is disabled."""
        if not (
            self.whatsapp_access_token
            and self.whatsapp_phone_number_id
            and self.whatsapp_app_secret
            and self.whatsapp_verify_token
        ):
            return None
        return WhatsAppCallingSettings(
            access_token=self.whatsapp_access_token,
            phone_number_id=self.whatsapp_phone_number_id,
            app_secret=self.whatsapp_app_secret,
            verify_token=self.whatsapp_verify_token,
            graph_api_timeout_seconds=self.whatsapp_graph_api_timeout_seconds,
        )

    def call_supervision(self) -> CallSupervisionSettings:
        return CallSupervisionSettings(
            max_concurrent_calls=self.max_concurrent_calls,
            shutdown_grace_seconds=self.shutdown_grace_seconds,
        )

    def http_hardening(self) -> HttpHardeningSettings:
        hosts = comma_separated(self.allowed_hosts)
        if self.public_base_url is not None and self.public_base_url.host:
            hosts = (*hosts, self.public_base_url.host)
        return HttpHardeningSettings(
            environment=self.environment,
            allowed_hosts=tuple(dict.fromkeys(hosts)),
            trusted_proxy_addresses=self.trusted_proxy_addresses,
            cors_allowed_origins=comma_separated(self.cors_allowed_origins),
            max_request_body_bytes=self.max_request_body_bytes,
            max_websocket_message_bytes=self.max_websocket_message_bytes,
        )

    def webhook_protection(self) -> WebhookProtectionSettings:
        return WebhookProtectionSettings(
            rate_limit=self.webhook_rate_limit,
            rate_limit_storage_uri=self.rate_limit_storage_uri,
            replay_window_seconds=self.replay_window_seconds,
            connect_event_max_age_seconds=self.meta_connect_max_age_seconds,
        )

    def call_trace_log(self) -> CallTraceLogSettings:
        return CallTraceLogSettings(path=self.call_trace_log_path)

    def _check_scheduling_api(self) -> None:
        url, secret = self.scheduling_api_url, self.scheduling_api_signing_secret
        if self.scheduling_backend is SchedulingBackendKind.API and (url is None or secret is None):
            raise IncompleteSettingsError(
                "SCHEDULING_BACKEND=api needs SCHEDULING_API_URL and SCHEDULING_API_SIGNING_SECRET"
            )
        if url and url.scheme != "https" and self.environment is DeploymentEnvironment.PRODUCTION:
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

    def conversation_transcripts(self) -> ConversationTranscriptSettings | None:
        """Where calls leave their transcripts, or `None`: no transcripts."""
        if self.conversation_transcripts_dir is None:
            return None
        return ConversationTranscriptSettings(directory=self.conversation_transcripts_dir)

    def error_tracking(self) -> ErrorTrackingSettings:
        return ErrorTrackingSettings(
            dsn=self.sentry_dsn,
            environment=self.environment,
            release=f"voice-call-agent@{version('voice-call-agent')}",
            traces_sample_rate=self.sentry_traces_sample_rate,
        )

    def logging_output(self) -> LogSettings:
        return LogSettings(
            level=self.log_level,
            output_format=self.log_format,
            file_path=self.log_file_path,
            file_level=self.log_file_level,
        )

    def _llm_api_key(self) -> SecretStr | None:
        keys = {
            LanguageModelProvider.GROQ: self.groq_api_key,
            LanguageModelProvider.GOOGLE: self.google_api_key,
            LanguageModelProvider.OPENAI: self.openai_api_key,
            LanguageModelProvider.OPENROUTER: self.openrouter_api_key,
        }
        return keys[self.llm_provider]

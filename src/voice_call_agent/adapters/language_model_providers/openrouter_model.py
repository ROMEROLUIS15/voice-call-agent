"""The service's model through OpenRouter, served by Together or, when Together fails, by the
fallback providers: CoreWeave, then DigitalOcean.

OpenRouter routes each request to Together first and, on a rate limit or failure, to the next in
order: chosen by measurement (ADR 0020), with every parameter the service sends, and none may
collect the data (manifest §10, §11). There are two fallbacks because a provider can stop serving
the model without notice. A request that shows no sign of life within `stall_timeout_seconds` is
sent again to the fallbacks alone, and after two such stalls so is the rest of the call
(`first_token_guard.py`). Which one answered goes to the call trace.

Another model (`LLM_MODEL`, to measure candidates) goes to any provider that serves it with every
parameter sent and does not collect the data.
"""

from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any

from openai import AsyncOpenAI, AsyncStream
from openai.types.chat import ChatCompletionChunk
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.ai_service import AIService
from pipecat.services.openrouter.llm import (
    OpenRouterLLMService,
    OpenRouterLLMSettings,
    OpenRouterProviderPreferences,
)

from voice_call_agent.adapters.language_model_providers.early_connection import (
    EarlyConnectingLLMService,
)
from voice_call_agent.adapters.language_model_providers.first_token_guard import (
    CompletionStream,
    FirstTokenGuard,
)
from voice_call_agent.adapters.language_model_providers.openai_compatible_timeouts import (
    with_request_timeout,
)
from voice_call_agent.observability.upstream_attribution import report_llm_upstream
from voice_call_agent.settings.sections import LanguageModelSettings

DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
"""OpenRouter's id for the model the service uses (manifest §7, ADR 0020)."""
FALLBACK_PROVIDERS = ["coreweave", "digitalocean"]
"""OpenRouter's ids of the providers that serve the model when Together does not, in order."""
DEFAULT_ROUTE = OpenRouterProviderPreferences(
    order=["together", *FALLBACK_PROVIDERS],
    only=["together", *FALLBACK_PROVIDERS],
    allow_fallbacks=False,
    require_parameters=True,
    data_collection="deny",
)
"""Together first, the fallbacks when it fails, never another provider: all serve the model with
tools and reasoning effort, and none may collect the call's data."""
FALLBACK_ROUTE = OpenRouterProviderPreferences(
    order=FALLBACK_PROVIDERS,
    only=FALLBACK_PROVIDERS,
    allow_fallbacks=False,
    require_parameters=True,
    data_collection="deny",
)
"""Where a request Together left without a sign of life goes."""
ANY_PROVIDER_WITHOUT_DATA_COLLECTION = OpenRouterProviderPreferences(
    require_parameters=True, data_collection="deny", sort="latency"
)
"""A candidate model (`LLM_MODEL`) goes to its lowest-latency provider: candidates are measured
for a call, where the first token decides."""


class TimeBoundOpenRouterLLMService(EarlyConnectingLLMService, OpenRouterLLMService):
    """`OpenRouterLLMService` whose HTTP client has an explicit request timeout."""

    def __init__(
        self,
        *,
        api_key: str,
        settings: OpenRouterLLMSettings,
        request_timeout_seconds: float,
        stall_timeout_seconds: float,
        fallback: OpenRouterProviderPreferences | None = None,
    ) -> None:
        # The base initializer calls `create_client`, so the timeout is stored first.
        self._request_timeout_seconds = request_timeout_seconds
        self._fallback = fallback
        self._guard = FirstTokenGuard(stall_timeout_seconds)
        self._last_params: dict[str, Any] = {}  # Any: the SDK's keyword arguments.
        super().__init__(api_key=api_key, settings=settings)

    def create_client(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        organization: str | None = None,
        project: str | None = None,
        default_headers: Mapping[str, str] | None = None,
        **kwargs: object,
    ) -> AsyncOpenAI:
        # Pipecat's `create_client` carries no annotations.
        client = super().create_client(  # type: ignore[no-untyped-call]
            api_key=api_key,
            base_url=base_url,
            organization=organization,
            project=project,
            default_headers=default_headers,
            **kwargs,
        )
        return with_request_timeout(client, self._request_timeout_seconds)

    def build_chat_completion_params(
        self,
        params_from_context: Any,  # Any: Pipecat's invocation parameters, untyped here.
    ) -> dict[str, Any]:  # Any: the SDK's keyword arguments.
        params = super().build_chat_completion_params(params_from_context)
        if self._fallback is not None and self._guard.prefers_fallback:
            params = _routed(params, self._fallback)
        self._last_params = params
        return params

    async def get_chat_completions(self, context: LLMContext) -> AsyncStream[ChatCompletionChunk]:
        open_primary = super().get_chat_completions

        async def primary() -> CompletionStream:
            return await open_primary(context)

        fallback_provider = None if self._guard.prefers_fallback else self._fallback

        async def fallback() -> CompletionStream:
            stream: AsyncStream[ChatCompletionChunk] = await self._client.chat.completions.create(
                **_routed(self._last_params, fallback_provider or FALLBACK_ROUTE)
            )
            return stream

        stream = await self._guard.open(primary, fallback if fallback_provider else None)
        # The wrapper keeps the stream's interface (iteration and closing), not its type.
        return _UpstreamReportingStream(stream)  # type: ignore[return-value]


def _routed(
    params: dict[str, Any], provider: OpenRouterProviderPreferences
) -> dict[str, Any]:  # Any: the SDK's keyword arguments.
    """The same request, sent only to `provider`."""
    extra_body = {
        **params.get("extra_body", {}),
        "provider": provider.model_dump(exclude_none=True),
    }
    return {**params, "extra_body": extra_body}


class _UpstreamReportingStream:
    """A completion stream that reports which upstream provider OpenRouter routed it to."""

    def __init__(self, stream: CompletionStream) -> None:
        self._stream = stream

    def __aiter__(self) -> AsyncIterator[ChatCompletionChunk]:
        return self._chunks()

    async def _chunks(self) -> AsyncIterator[ChatCompletionChunk]:
        reported = False
        async for chunk in self._stream:
            upstream = (chunk.model_extra or {}).get("provider")
            if not reported and isinstance(upstream, str):
                report_llm_upstream(upstream)
                reported = True
            yield chunk

    async def close(self) -> None:
        await self._stream.close()


def openrouter_model_factory(settings: LanguageModelSettings) -> Callable[[str], AIService]:
    api_key = settings.api_key.get_secret_value()
    model = settings.model or DEFAULT_MODEL
    routing = DEFAULT_ROUTE if model == DEFAULT_MODEL else ANY_PROVIDER_WITHOUT_DATA_COLLECTION

    def create(system_prompt: str) -> AIService:
        model_settings = OpenRouterLLMSettings(
            system_instruction=system_prompt, model=model, provider=routing
        )
        # The plain value: the behaviour fingerprint reads these settings as text.
        effort = settings.reasoning_effort.value
        model_settings.extra = {"extra_body": {"reasoning": {"effort": effort}}}
        return TimeBoundOpenRouterLLMService(
            api_key=api_key,
            settings=model_settings,
            request_timeout_seconds=settings.request_timeout_seconds,
            stall_timeout_seconds=settings.stall_timeout_seconds,
            fallback=FALLBACK_ROUTE if routing is DEFAULT_ROUTE else None,
        )

    return create

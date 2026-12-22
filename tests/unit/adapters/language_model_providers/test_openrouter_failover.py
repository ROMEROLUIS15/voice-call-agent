"""The service's model goes to the fallback providers when Together sends nothing in time."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any, cast

from openai.types.chat import ChatCompletionChunk
from pipecat.processors.aggregators.llm_context import LLMContext
from pydantic import SecretStr

from voice_call_agent.adapters.language_model_providers.openrouter_model import (
    TimeBoundOpenRouterLLMService,
    openrouter_model_factory,
)
from voice_call_agent.settings.sections import LanguageModelProvider, LanguageModelSettings

FALLBACKS = ["coreweave", "digitalocean"]
ANSWER = ChatCompletionChunk.model_validate(
    {
        "id": "c",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "m",
        "choices": [{"index": 0, "delta": {"content": "Hola"}}],
    }
)


class _Stream:
    def __init__(self, delay_s: float) -> None:
        self._delay_s = delay_s

    async def __aiter__(self) -> AsyncIterator[ChatCompletionChunk]:
        await asyncio.sleep(self._delay_s)
        yield ANSWER

    async def close(self) -> None:
        pass


class _Completions:
    """Together stalls on every request; the fallbacks answer at once."""

    def __init__(self) -> None:
        self.providers: list[list[str]] = []

    async def create(self, **params: Any) -> _Stream:  # Any: the SDK's keyword arguments.
        provider = params["extra_body"]["provider"]["order"]
        self.providers.append(provider)
        return _Stream(1.0 if provider[0] == "together" else 0.0)


class _Client:
    def __init__(self) -> None:
        self.completions = _Completions()
        self.chat = self


def _service(model: str | None = None, timeout_s: float = 0.05) -> TimeBoundOpenRouterLLMService:
    settings = LanguageModelSettings(
        provider=LanguageModelProvider.OPENROUTER,
        api_key=SecretStr("key"),
        model=model,
        request_timeout_seconds=10.0,
        stall_timeout_seconds=timeout_s,
    )
    service = openrouter_model_factory(settings)("Eres la recepcionista.")
    assert isinstance(service, TimeBoundOpenRouterLLMService)
    return service


async def _ask(service: TimeBoundOpenRouterLLMService) -> list[ChatCompletionChunk]:
    context = LLMContext(messages=[{"role": "user", "content": "Hola"}])
    stream = await service.get_chat_completions(context)
    return [chunk async for chunk in stream]


async def test_a_stalled_request_is_sent_again_to_the_fallbacks_only() -> None:
    service = _service()
    client = _Client()
    service._client = cast(Any, client)  # Any: a fake standing in for the SDK client.
    assert await _ask(service) == [ANSWER]
    assert client.completions.providers == [["together", *FALLBACKS], FALLBACKS]


async def test_after_two_stalls_the_call_asks_the_fallbacks_directly() -> None:
    service = _service()
    client = _Client()
    service._client = cast(Any, client)  # Any: a fake standing in for the SDK client.
    for _ in range(3):
        await _ask(service)
    assert client.completions.providers[-1] == FALLBACKS
    assert client.completions.providers.count(["together", *FALLBACKS]) == 2


async def test_another_model_keeps_its_routing_without_a_deadline() -> None:
    service = _service(model="qwen/qwen3.8-27b")
    calls: list[dict[str, Any]] = []  # Any: the SDK's keyword arguments.

    class _Slow:
        async def create(self, **params: Any) -> _Stream:  # Any: the SDK's keyword arguments.
            calls.append(params)
            return _Stream(0.1)

    client = _Client()
    client.completions = cast(Any, _Slow())  # Any: a fake standing in for the SDK client.
    service._client = cast(Any, client)  # Any: a fake standing in for the SDK client.
    assert await _ask(service) == [ANSWER]
    assert len(calls) == 1
    assert "order" not in calls[0]["extra_body"]["provider"]

"""A model request that shows no sign of life within a deadline goes to the fallback provider.

An upstream provider sometimes accepts a request and then sends nothing for seconds (6 to 10 s in
the practice calls of 2026-11-19), while the caller waits in silence. Until the first sign of
life nothing has reached the caller, so the request can be closed and sent again elsewhere
without undoing anything; after it, the stream is kept whatever happens (manifest §10).
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress
from typing import Protocol

from openai.types.chat import ChatCompletionChunk

from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode

STALLS_BEFORE_SWITCHING = 2
"""Stalls of the primary provider after which the rest of the call goes to the fallback."""


class CompletionStream(Protocol):
    """What Pipecat needs from a completion stream: iterate it, then close it."""

    def __aiter__(self) -> AsyncIterator[ChatCompletionChunk]: ...

    async def close(self) -> None: ...


StreamOpener = Callable[[], Awaitable[CompletionStream]]


def shows_life(chunk: ChatCompletionChunk) -> bool:
    """Whether a chunk carries answer text, reasoning or a tool call; a role alone does not."""
    for choice in chunk.choices:
        delta = choice.delta
        if delta.content or delta.tool_calls:
            return True
        extra = delta.model_extra or {}
        if any(extra.get(key) for key in ("reasoning", "reasoning_content", "reasoning_details")):
            return True
    return False


class FirstTokenGuard:
    """Holds a call's model requests to a deadline for their first sign of life."""

    def __init__(self, deadline_s: float) -> None:
        self._deadline_s = deadline_s
        self._stalls = 0

    @property
    def prefers_fallback(self) -> bool:
        """Whether the primary stalled often enough in this call to skip it."""
        return self._stalls >= STALLS_BEFORE_SWITCHING

    async def open(self, primary: StreamOpener, fallback: StreamOpener | None) -> CompletionStream:
        """The primary's stream once it shows life, or the fallback's when it does not in time."""
        if fallback is None:
            return await primary()
        stream: CompletionStream | None = None
        try:
            async with asyncio.timeout(self._deadline_s):
                stream = await primary()
                chunks = stream.__aiter__()
                seen: list[ChatCompletionChunk] = []
                while True:
                    try:
                        chunk = await anext(chunks)
                    except StopAsyncIteration:  # not an error: it ended before a sign of life
                        return _Replayed(stream, seen, None)
                    seen.append(chunk)
                    if shows_life(chunk):
                        return _Replayed(stream, seen, chunks)
        except TimeoutError:
            if stream is not None:
                with suppress(Exception):  # The stalled stream is abandoned either way.
                    await stream.close()
            self._stalls += 1
            report_error(ErrorCode.LLM_STALLED)
            return await fallback()


class _Replayed:
    """A stream whose first chunks were already read: they come first, then the rest."""

    def __init__(
        self,
        stream: CompletionStream,
        seen: list[ChatCompletionChunk],
        rest: AsyncIterator[ChatCompletionChunk] | None,
    ) -> None:
        self._stream = stream
        self._seen = seen
        self._rest = rest

    def __aiter__(self) -> AsyncIterator[ChatCompletionChunk]:
        return self._chunks()

    async def _chunks(self) -> AsyncIterator[ChatCompletionChunk]:
        for chunk in self._seen:
            yield chunk
        if self._rest is not None:
            async for chunk in self._rest:
                yield chunk

    async def close(self) -> None:
        await self._stream.close()

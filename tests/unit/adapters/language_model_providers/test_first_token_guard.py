"""A model request that shows no sign of life in time is sent to the fallback provider."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

from openai.types.chat import ChatCompletionChunk

from voice_call_agent.adapters.language_model_providers.first_token_guard import (
    FirstTokenGuard,
)
from voice_call_agent.observability.error_reporting import errors_recorded_by
from voice_call_agent.observability.error_taxonomy import ErrorCode, ErrorSpec

DEADLINE_S = 0.05


class _Recorder:
    call_id = "CA1"

    def __init__(self) -> None:
        self.codes: list[ErrorCode] = []

    def record_error(self, spec: ErrorSpec) -> None:
        self.codes.append(spec.code)


def _chunk(**delta: object) -> ChatCompletionChunk:
    return ChatCompletionChunk.model_validate(
        {
            "id": "c",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "m",
            "choices": [{"index": 0, "delta": delta}],
        }
    )


ROLE_ONLY = _chunk(role="assistant", content="")
ANSWER = _chunk(content="Hola")
REASONING = _chunk(reasoning="pienso")
TOOL_CALL = _chunk(tool_calls=[{"index": 0, "id": "t", "function": {"name": "f", "arguments": ""}}])


class _Stream:
    """Yields its chunks, each after its delay; records whether it was closed."""

    def __init__(self, *timed: tuple[float, ChatCompletionChunk]) -> None:
        self._timed = timed
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[ChatCompletionChunk]:
        for delay, chunk in self._timed:
            await asyncio.sleep(delay)
            yield chunk

    async def close(self) -> None:
        self.closed = True


def _opener(stream: _Stream, opened: list[str], name: str) -> Callable[[], Awaitable[_Stream]]:
    async def open_stream() -> _Stream:
        opened.append(name)
        return stream

    return open_stream


async def _read(stream: object) -> list[ChatCompletionChunk]:
    return [chunk async for chunk in stream]  # type: ignore[attr-defined]


async def test_a_request_that_answers_in_time_stays_on_the_primary_with_every_chunk() -> None:
    opened: list[str] = []
    primary = _Stream((0, ROLE_ONLY), (0, ANSWER), (0, ANSWER))
    fallback = _Stream((0, ANSWER))
    guard = FirstTokenGuard(deadline_s=DEADLINE_S)
    stream = await guard.open(
        _opener(primary, opened, "primary"), _opener(fallback, opened, "fallback")
    )
    assert await _read(stream) == [ROLE_ONLY, ANSWER, ANSWER]
    assert opened == ["primary"]
    assert not guard.prefers_fallback


async def test_reasoning_and_tool_calls_are_signs_of_life() -> None:
    for first in (REASONING, TOOL_CALL):
        opened: list[str] = []
        guard = FirstTokenGuard(deadline_s=DEADLINE_S)
        stream = await guard.open(
            _opener(_Stream((0, first), (0.2, ANSWER)), opened, "primary"),
            _opener(_Stream((0, ANSWER)), opened, "fallback"),
        )
        assert await _read(stream) == [first, ANSWER]
        assert opened == ["primary"]


async def test_a_stalled_request_is_closed_and_sent_to_the_fallback() -> None:
    opened: list[str] = []
    recorder = _Recorder()
    primary = _Stream((1.0, ANSWER))
    fallback = _Stream((0, ANSWER))
    guard = FirstTokenGuard(deadline_s=DEADLINE_S)
    with errors_recorded_by(recorder):
        stream = await guard.open(
            _opener(primary, opened, "primary"), _opener(fallback, opened, "fallback")
        )
    assert await _read(stream) == [ANSWER]
    assert opened == ["primary", "fallback"]
    assert primary.closed
    assert recorder.codes == [ErrorCode.LLM_STALLED]


async def test_empty_chunks_do_not_hold_off_the_deadline() -> None:
    # A provider that keeps the stream alive with role-only chunks still stalls.
    opened: list[str] = []
    primary = _Stream((0, ROLE_ONLY), (0.02, ROLE_ONLY), (0.02, ROLE_ONLY), (1.0, ANSWER))
    guard = FirstTokenGuard(deadline_s=DEADLINE_S)
    stream = await guard.open(
        _opener(primary, opened, "primary"), _opener(_Stream((0, ANSWER)), opened, "fallback")
    )
    assert await _read(stream) == [ANSWER]
    assert opened == ["primary", "fallback"]


async def test_after_two_stalls_the_call_prefers_the_fallback() -> None:
    guard = FirstTokenGuard(deadline_s=DEADLINE_S)
    for expected in (False, True):
        opened: list[str] = []
        await guard.open(
            _opener(_Stream((1.0, ANSWER)), opened, "primary"),
            _opener(_Stream((0, ANSWER)), opened, "fallback"),
        )
        assert guard.prefers_fallback is expected


async def test_without_a_fallback_a_slow_request_is_left_alone() -> None:
    opened: list[str] = []
    primary = _Stream((0.1, ANSWER))
    guard = FirstTokenGuard(deadline_s=DEADLINE_S)
    stream = await guard.open(_opener(primary, opened, "primary"), None)
    assert await _read(stream) == [ANSWER]
    assert opened == ["primary"]
    assert not primary.closed

"""The model's connection is opened when the service starts, before the first caller turn."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from typing import Any, cast

import pytest
from loguru import logger
from pipecat.clocks.system_clock import SystemClock
from pipecat.frames.frames import CancelFrame, EndFrame, StartFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameProcessorSetup
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.utils.asyncio.task_manager import TaskManager

from tests.settings_factory import make_service_settings
from voice_call_agent.adapters.language_model_providers import early_connection
from voice_call_agent.adapters.language_model_providers.provider_selection import (
    language_model_factory,
)
from voice_call_agent.settings.sections import LanguageModelProvider

PROVIDERS = [
    LanguageModelProvider.OPENROUTER,
    LanguageModelProvider.GROQ,
    LanguageModelProvider.OPENAI,
]
GIVE_UP_SECONDS = 2.0


class FakeProvider:
    """A local HTTP server that keeps connections alive and counts them."""

    def __init__(self) -> None:
        self.connections = 0
        self.requests: list[str] = []
        self.get_status = "404 Not Found"
        self.answers_get = asyncio.Event()
        self.answers_get.set()
        self.got_get = asyncio.Event()
        self.url = ""
        self._writers: list[asyncio.StreamWriter] = []

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._writers.append(writer)
        while head := await _read_head(reader):
            method, path = head.split(" ", 2)[:2]
            await reader.readexactly(_body_length(head))
            self.requests.append(f"{method} {path}")
            if method == "GET":
                self.got_get.set()
                await self.answers_get.wait()
                writer.write(_response(self.get_status, "application/json", "{}"))
            else:
                writer.write(_response("200 OK", "text/event-stream", _completion()))

    def close(self) -> None:
        self.answers_get.set()
        for writer in self._writers:
            writer.close()


async def _read_head(reader: asyncio.StreamReader) -> str:
    try:
        return (await reader.readuntil(b"\r\n\r\n")).decode()
    except (asyncio.IncompleteReadError, ConnectionError):  # not an error: the client left
        return ""


def _body_length(head: str) -> int:
    for line in head.split("\r\n"):
        name, _, value = line.partition(":")
        if name.lower() == "content-length":
            return int(value)
    return 0


def _response(status: str, content_type: str, body: str) -> bytes:
    head = f"HTTP/1.1 {status}\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}"
    return f"{head}\r\n\r\n{body}".encode()


def _completion() -> str:
    chunk = {
        "id": "completion-1",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "a-model",
        "choices": [{"index": 0, "delta": {"content": "Hola"}}],
    }
    return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"


@pytest.fixture
async def provider_server() -> AsyncIterator[FakeProvider]:
    fake = FakeProvider()
    server = await asyncio.start_server(fake.serve, "127.0.0.1", 0)
    fake.url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/api/v1/"
    yield fake
    fake.close()
    server.close()


@pytest.fixture
def log_lines() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lines.append, level="INFO", format="{level} {message}")
    yield lines
    logger.remove(sink)


@pytest.fixture(params=PROVIDERS, ids=lambda name: name.value)
def provider(request: pytest.FixtureRequest) -> LanguageModelProvider:
    chosen: LanguageModelProvider = request.param
    return chosen


async def _service(
    provider: LanguageModelProvider, url: str
) -> tuple[OpenAILLMService, TaskManager]:
    settings = make_service_settings(
        llm_provider=provider, groq_api_key="groq-key", openai_api_key="openai-key"
    ).language_model()
    service = language_model_factory(settings)("prompt")
    assert isinstance(service, OpenAILLMService)
    service._client.base_url = url
    tasks = TaskManager()
    setup = FrameProcessorSetup(
        clock=SystemClock(),  # type: ignore[no-untyped-call]  # Pipecat's, unannotated.
        task_manager=tasks,
        pipeline_worker=cast(Any, None),  # Any: the service never reaches for its worker.
    )
    await service.setup(setup)
    return service, tasks


def _early_tasks(tasks: TaskManager) -> list[asyncio.Task[object]]:
    return [task for task in tasks.current_tasks() if "open_connection" in task.get_name()]


async def _wait_for_early_request(tasks: TaskManager) -> None:
    async with asyncio.timeout(GIVE_UP_SECONDS):
        await asyncio.gather(*_early_tasks(tasks))


async def _ask(service: OpenAILLMService) -> str:
    context = LLMContext(messages=[{"role": "user", "content": "Hola"}])
    async with asyncio.timeout(GIVE_UP_SECONDS):
        stream = await service.get_chat_completions(context)
        return "".join([chunk.choices[0].delta.content or "" async for chunk in stream])


async def _clean_up(service: OpenAILLMService) -> None:
    await service.cleanup()  # type: ignore[no-untyped-call]  # Pipecat's, unannotated.


async def _finish(service: OpenAILLMService) -> None:
    await service.stop(EndFrame())
    await _clean_up(service)


async def test_the_first_completion_reuses_the_connection_opened_at_start(
    provider: LanguageModelProvider, provider_server: FakeProvider, log_lines: list[str]
) -> None:
    service, tasks = await _service(provider, provider_server.url)

    await service.start(StartFrame())
    await _wait_for_early_request(tasks)

    assert provider_server.requests == ["GET /api/v1/"]
    assert await _ask(service) == "Hola"
    assert provider_server.requests == ["GET /api/v1/", "POST /api/v1/chat/completions"]
    assert provider_server.connections == 1
    assert not [line for line in log_lines if "early" in line]  # A 404 is an open connection.
    await _finish(service)


@pytest.mark.parametrize("status", ["200 OK", "401 Unauthorized", "503 Service Unavailable"])
async def test_any_http_status_leaves_the_connection_open(
    status: str, provider_server: FakeProvider
) -> None:
    provider_server.get_status = status
    service, tasks = await _service(LanguageModelProvider.OPENROUTER, provider_server.url)

    await service.start(StartFrame())
    await _wait_for_early_request(tasks)
    await _ask(service)

    assert provider_server.requests == ["GET /api/v1/", "POST /api/v1/chat/completions"]
    assert provider_server.connections == 1
    await _finish(service)


async def test_start_and_a_completion_do_not_wait_for_the_early_request(
    provider: LanguageModelProvider, provider_server: FakeProvider
) -> None:
    provider_server.answers_get.clear()
    service, tasks = await _service(provider, provider_server.url)

    async with asyncio.timeout(GIVE_UP_SECONDS):
        await service.start(StartFrame())
        await provider_server.got_get.wait()

    assert await _ask(service) == "Hola"
    assert _early_tasks(tasks)  # Still unanswered: the completion opened its own connection.
    assert provider_server.connections == 2
    await _finish(service)


@pytest.mark.parametrize("ending", ["stop", "cancel", "cleanup"])
async def test_ending_the_call_leaves_no_pending_task(
    ending: str, provider: LanguageModelProvider, provider_server: FakeProvider
) -> None:
    provider_server.answers_get.clear()
    service, tasks = await _service(provider, provider_server.url)
    async with asyncio.timeout(GIVE_UP_SECONDS):
        await service.start(StartFrame())
        await provider_server.got_get.wait()
        if ending == "stop":
            await service.stop(EndFrame())
        elif ending == "cancel":
            await service.cancel(CancelFrame())
        else:
            await _clean_up(service)

    assert _early_tasks(tasks) == []
    await _clean_up(service)
    assert list(tasks.current_tasks()) == []


async def test_a_refused_connection_changes_nothing(
    provider: LanguageModelProvider, provider_server: FakeProvider, log_lines: list[str]
) -> None:
    closed = await asyncio.start_server(lambda *_: None, "127.0.0.1", 0)
    refused_url = f"http://127.0.0.1:{closed.sockets[0].getsockname()[1]}/api/v1/"
    closed.close()
    await closed.wait_closed()
    service, tasks = await _service(provider, refused_url)

    await service.start(StartFrame())
    await _wait_for_early_request(tasks)

    assert next(line for line in log_lines if "APIConnectionError" in line).startswith("INFO ")
    service._client.base_url = provider_server.url
    assert await _ask(service) == "Hola"
    await _finish(service)


async def test_a_timeout_changes_nothing(
    provider_server: FakeProvider, log_lines: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(early_connection, "EARLY_REQUEST_TIMEOUT_SECONDS", 0.05)
    provider_server.answers_get.clear()
    service, tasks = await _service(LanguageModelProvider.OPENROUTER, provider_server.url)

    await service.start(StartFrame())
    await _wait_for_early_request(tasks)

    assert provider_server.requests == ["GET /api/v1/"]  # No retry.
    assert next(line for line in log_lines if "APITimeoutError" in line).startswith("INFO ")
    assert await _ask(service) == "Hola"
    await _finish(service)

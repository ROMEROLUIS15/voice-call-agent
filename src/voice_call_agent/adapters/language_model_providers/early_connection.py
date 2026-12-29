"""Opens the model's connection while the greeting plays, for the OpenAI-compatible providers.

Each call builds its own service and HTTP client, so its first model request would pay for DNS,
TCP and TLS in the middle of the caller's first turn (manifest §10, 2026-12-29). When the service
starts, one free `GET` of the API's base path goes through the client the completions use, and
Pipecat's pool keeps the connection for them. It carries no call data and generates no tokens.
"""

import asyncio

from loguru import logger
from openai import APIStatusError, OpenAIError
from pipecat.frames.frames import CancelFrame, EndFrame, StartFrame
from pipecat.services.openai.llm import OpenAILLMService

EARLY_REQUEST_TIMEOUT_SECONDS = 3.0
"""Past this the connection is of no use to the first turn."""


class EarlyConnectingLLMService(OpenAILLMService):
    """`OpenAILLMService` that opens its connection at start, without delaying anything."""

    _early_connection: asyncio.Task[None] | None = None

    async def start(self, frame: StartFrame) -> None:
        await super().start(frame)
        self._early_connection = self.create_task(self._open_connection(), "open_connection")

    async def stop(self, frame: EndFrame) -> None:
        await self._drop_early_connection()
        await super().stop(frame)

    async def cancel(self, frame: CancelFrame) -> None:
        await self._drop_early_connection()
        await super().cancel(frame)

    async def cleanup(self) -> None:
        await self._drop_early_connection()
        await super().cleanup()  # type: ignore[no-untyped-call]  # Pipecat's, unannotated.

    async def _open_connection(self) -> None:
        try:
            await self._client.get(
                "/",
                cast_to=str,
                options={"max_retries": 0, "timeout": EARLY_REQUEST_TIMEOUT_SECONDS},
            )
        except APIStatusError:  # not an error: any answer means the connection is open
            return
        except OpenAIError as error:  # not an error: the first request opens its own connection
            logger.info("{}: early model connection failed ({})", self, type(error).__name__)

    async def _drop_early_connection(self) -> None:
        task, self._early_connection = self._early_connection, None
        if task is not None and not task.done():
            await self.cancel_task(task)

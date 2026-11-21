import json
import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from loguru import logger

from voice_call_agent.observability.log_configuration import configure_logging
from voice_call_agent.settings.sections import LogFormat, LogSettings


@pytest.fixture
def restore_standard_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    # The sink pointed at this test's captured stderr, which closes with the test.
    logger.remove()
    logger.add(sys.stderr)


@pytest.mark.usefixtures("restore_standard_logging")
def test_standard_logging_is_emitted_as_json(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(LogSettings(level="INFO", output_format=LogFormat.JSON))
    logging.getLogger("uvicorn.error").info("server started")

    # Other components may log concurrently; look only at this record.
    records = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.strip()]
    [record] = [r for r in records if r["record"]["message"] == "server started"]
    assert record["record"]["extra"]["source_logger"] == "uvicorn.error"


@pytest.mark.usefixtures("restore_standard_logging")
def test_records_below_the_level_are_dropped(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(LogSettings(level="WARNING", output_format=LogFormat.TEXT))
    logging.getLogger("aiortc").info("ice candidate")
    assert "ice candidate" not in capsys.readouterr().err


@pytest.mark.usefixtures("restore_standard_logging")
def test_the_development_log_file_keeps_its_own_level(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "service.log"
    configure_logging(
        LogSettings(
            level="WARNING", output_format=LogFormat.TEXT, file_path=path, file_level="DEBUG"
        )
    )
    logger.debug("node set")
    logger.complete()  # The file is written from a background thread.
    logger.remove()
    assert "node set" in path.read_text(encoding="utf-8")


@pytest.mark.usefixtures("restore_standard_logging")
def test_a_credential_never_reaches_a_sink(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "service.log"
    configure_logging(
        LogSettings(level="DEBUG", output_format=LogFormat.TEXT, file_path=path, file_level="DEBUG")
    )
    # The websockets client logs each request header at DEBUG, the speech provider's key included.
    logging.getLogger("websockets.client").debug("> Authorization: Token abc123")
    logging.getLogger("websockets").debug("> %s: %s", "Authorization", "Token abc123")
    logging.getLogger("a.library").info("headers {'Authorization': 'Bearer abc123'}")
    logger.debug("> Authorization: Basic abc123")
    logger.complete()  # The file is written from a background thread.
    logger.remove()
    written = path.read_text(encoding="utf-8") + capsys.readouterr().err
    assert "abc123" not in written
    assert "'source_logger': 'websockets" not in written  # Its debug lines are never built.
    assert "'Authorization': 'Bearer <redacted>'" in written  # The record stays, its key does not.

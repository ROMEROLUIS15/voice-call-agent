"""Structured logging for the service and the libraries it runs (loguru; JSON by default)."""

import logging
import sys
from typing import TYPE_CHECKING

from loguru import logger

from voice_call_agent.observability.personal_data_redaction import redact_credentials
from voice_call_agent.settings.sections import LogFormat, LogSettings

if TYPE_CHECKING:
    from loguru import Record

_TEXT_FORMAT = "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name} | {message} | {extra}"

_QUIET_BELOW_INFO = ("websockets",)
"""Libraries whose debug records carry credentials: the websockets client (and its protocol)
logs every request header at DEBUG, the speech provider's `Authorization` key included. They are
never built below INFO, whatever the sinks' level."""


class StandardLoggingBridge(logging.Handler):
    """Forwards records of the standard `logging` module (uvicorn, aiortc) to loguru."""

    def emit(self, record: logging.LogRecord) -> None:
        level: str | int
        try:
            level = logger.level(record.levelname).name
        except ValueError:  # not an error: loguru has no level named like this record's
            level = record.levelno
        logger.bind(source_logger=record.name).opt(exception=record.exc_info).log(
            level, record.getMessage()
        )


def configure_logging(settings: LogSettings) -> None:
    """Install the log sinks. Called once by the entrypoint, never at import time.

    In development, `file_path` adds a text copy of the log at its own level, for reading a
    practice call back afterwards; written from a background thread (`enqueue`), never on the
    event loop, and rotated.

    Every record goes through `redact_credentials` before any sink, and the libraries that log
    request headers below INFO are kept at INFO (`_QUIET_BELOW_INFO`).

    `diagnose=False` keeps loguru from printing variable values in tracebacks, which could
    otherwise expose secrets or personal data.
    """
    logger.remove()
    logger.configure(patcher=_without_credentials)
    serialize = settings.output_format is LogFormat.JSON
    logger.add(
        sys.stderr,
        level=settings.level.upper(),
        serialize=serialize,
        format="{message}" if serialize else _TEXT_FORMAT,
        backtrace=False,
        diagnose=False,
    )
    if settings.file_path is not None:
        settings.file_path.parent.mkdir(parents=True, exist_ok=True)
        logger.add(
            settings.file_path,
            level=settings.file_level.upper(),
            format=_TEXT_FORMAT,
            encoding="utf-8",
            rotation="20 MB",
            retention=3,
            enqueue=True,
            backtrace=False,
            diagnose=False,
        )
    logging.basicConfig(handlers=[StandardLoggingBridge()], level=0, force=True)
    for name in _QUIET_BELOW_INFO:
        logging.getLogger(name).setLevel(logging.INFO)


def _without_credentials(record: "Record") -> None:
    """Every record, before any sink: a credential printed in a header line never reaches one."""
    record["message"] = redact_credentials(record["message"])

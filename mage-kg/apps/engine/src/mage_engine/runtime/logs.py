"""Engine logging: stdout plus a rotating `logs/engine.log`, with the token redacted everywhere.

Redaction is the second layer. The first is that nothing logs the token: uvicorn's access log
(which would record `?token=`) is off (ADR 0013).
"""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Literal

_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_MAX_BYTES = 5 * 1024 * 1024
_BACKUPS = 3
_REDACTED = "***"


def _render(record: logging.LogRecord) -> str:
    try:
        return record.getMessage()
    except Exception:  # args that do not match the placeholders, or an unprintable message
        try:
            return f"{record.msg} {record.args!r}"
        except Exception:
            return "<unprintable log message>"


class TokenRedactingFilter(logging.Filter):
    """Render the record's message (and any traceback) with the token replaced by `***`."""

    def __init__(self, token: str) -> None:
        super().__init__()
        self._token = token
        self._formatter = logging.Formatter()

    def filter(self, record: logging.LogRecord) -> bool:
        """Never raises: the filter sits on every handler, so an error would reach the caller."""
        record.msg = self._redact(_render(record))
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = self._formatter.formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self._redact(record.exc_text)
        if record.stack_info:
            record.stack_info = self._redact(record.stack_info)
        return True

    def _redact(self, text: str) -> str:
        return text.replace(self._token, _REDACTED)


def configure_logging(
    log_file: Path, level: Literal["debug", "info", "warning", "error"], token: str
) -> None:
    """Make the root logger write to stdout and `log_file` only, both redacting `token`."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for handler in root.handlers[:]:
        root.removeHandler(handler)
        handler.close()
    handlers: list[logging.Handler] = [
        logging.StreamHandler(sys.stdout),
        RotatingFileHandler(log_file, maxBytes=_MAX_BYTES, backupCount=_BACKUPS, encoding="utf-8"),
    ]
    for handler in handlers:
        handler.addFilter(TokenRedactingFilter(token))
        handler.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(handler)
    root.setLevel(level.upper())

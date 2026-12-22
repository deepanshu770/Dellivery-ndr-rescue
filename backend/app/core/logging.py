"""Structured PII-safe JSON logger."""

import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.core.config import get_settings
from app.core.security import sanitize_log_value, scrub_pii_text


class PiiSafeJsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON with PII and credentials redacted."""

    _STANDARD_ATTRS = frozenset(
        {
            "args",
            "asctime",
            "created",
            "exc_info",
            "exc_text",
            "filename",
            "funcName",
            "levelname",
            "levelno",
            "lineno",
            "module",
            "msecs",
            "message",
            "msg",
            "name",
            "pathname",
            "process",
            "processName",
            "relativeCreated",
            "stack_info",
            "thread",
            "threadName",
            "taskName",
        }
    )

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": scrub_pii_text(record.getMessage()),
        }
        extras = {
            k: v for k, v in record.__dict__.items() if k not in self._STANDARD_ATTRS and not k.startswith("_")
        }
        if extras:
            payload["context"] = sanitize_log_value(extras)
        if record.exc_info:
            payload["exception"] = scrub_pii_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, default=str)


def get_logger(name: str) -> logging.Logger:
    """Return a configured PII-safe structured logger."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(PiiSafeJsonFormatter())
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(get_settings().log_level.upper())
    return logger

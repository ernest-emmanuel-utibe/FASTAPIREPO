"""
Structured JSON logger with request context injection.
Outputs machine-parseable logs for log aggregators (Datadog, ELK, Loki).
"""

import json
import logging
import sys
import time
import traceback
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

# Per-request context stored in a context variable (thread/async safe)
_request_ctx: ContextVar[dict] = ContextVar("request_ctx", default={})


def set_request_context(**kwargs: Any) -> None:
    """Attach key/value pairs to the current request's log context."""
    ctx = dict(_request_ctx.get())
    ctx.update(kwargs)
    _request_ctx.set(ctx)


def get_request_context() -> dict:
    return dict(_request_ctx.get())


def clear_request_context() -> None:
    _request_ctx.set({})


class JSONFormatter(logging.Formatter):
    """Formats every log record as a single-line JSON object."""

    LEVEL_MAP = {
        logging.DEBUG: "debug",
        logging.INFO: "info",
        logging.WARNING: "warning",
        logging.ERROR: "error",
        logging.CRITICAL: "critical",
    }

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": self.LEVEL_MAP.get(record.levelno, "unknown"),
            "logger": record.name,
            "message": record.getMessage(),
        }

        # Merge per-request context
        payload.update(_request_ctx.get())

        # Attach exception info
        if record.exc_info:
            payload["exception"] = {
                "type": record.exc_info[0].__name__ if record.exc_info[0] else None,
                "message": str(record.exc_info[1]),
                "traceback": traceback.format_exception(*record.exc_info),
            }

        # Pass-through any extra fields added via logger.info("msg", extra={...})
        skip = {
            "args", "created", "exc_info", "exc_text", "filename", "funcName",
            "levelname", "levelno", "lineno", "message", "module", "msecs",
            "msg", "name", "pathname", "process", "processName",
            "relativeCreated", "stack_info", "thread", "threadName",
        }
        for key, value in record.__dict__.items():
            if key not in skip and not key.startswith("_"):
                payload[key] = value

        return json.dumps(payload, default=str)


def setup_logging(level: str = "INFO", log_file: str | None = None) -> None:
    """Configure root logger with JSON formatting to stdout (and optionally a file)."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Remove any default handlers
    root.handlers.clear()

    fmt = JSONFormatter()

    # Stdout handler
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setFormatter(fmt)
    root.addHandler(stdout_handler)

    # Optional rotating file handler
    if log_file:
        from logging.handlers import RotatingFileHandler
        file_handler = RotatingFileHandler(
            log_file, maxBytes=10 * 1024 * 1024, backupCount=5
        )
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)

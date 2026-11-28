"""
Structured logging + lightweight request context.

Every request gets a request id that is:
  * echoed back in the ``X-Request-ID`` response header,
  * attached to every log record emitted while handling it,
  * surfaced in the ``/health`` response for correlation with traces.

Logs are human-readable in development and single-line JSON in production so
they can be shipped to Loki/CloudWatch/Datadog without a custom parser.
"""

import contextvars
import json
import logging
import sys
import time
import uuid
from typing import Any, Dict, Optional

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


def set_request_id(value: Optional[str] = None) -> str:
    rid = value or uuid.uuid4().hex[:16]
    request_id_var.set(rid)
    return rid


def get_request_id() -> str:
    return request_id_var.get()


class _RequestIdFilter(logging.Filter):
    """Injects the current request id into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:  # pragma: no cover - trivial
        record.request_id = get_request_id()
        return True


class JsonFormatter(logging.Formatter):
    """Minimal dependency-free JSON log formatter."""

    _RESERVED = {
        "name", "msg", "args", "levelname", "levelno", "pathname", "filename", "module",
        "exc_info", "exc_text", "stack_info", "lineno", "funcName", "created", "msecs",
        "relativeCreated", "thread", "threadName", "processName", "process", "taskName",
        "request_id", "message", "asctime",
    }

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)

        for key, value in record.__dict__.items():
            if key not in self._RESERVED and not key.startswith("_"):
                try:
                    json.dumps(value)
                    payload[key] = value
                except (TypeError, ValueError):
                    payload[key] = str(value)

        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


class TextFormatter(logging.Formatter):
    """Compact, colour-free dev formatter with request correlation."""

    def format(self, record: logging.LogRecord) -> str:
        rid = getattr(record, "request_id", "-")
        base = f"{self.formatTime(record, '%H:%M:%S')} {record.levelname:<7} [{rid}] {record.name}: {record.getMessage()}"
        if record.exc_info:
            base = f"{base}\n{self.formatException(record.exc_info)}"
        return base


_CONFIGURED = False


def configure_logging(level: str = "INFO", json_logs: bool = False) -> None:
    """Idempotently configure root logging. Safe to call from app lifespan or tests."""
    global _CONFIGURED

    root = logging.getLogger()
    root.setLevel(level.upper())

    if _CONFIGURED:
        return

    # Remove pre-existing handlers so repeated imports/tests don't duplicate lines.
    for handler in list(root.handlers):
        root.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_RequestIdFilter())
    handler.setFormatter(JsonFormatter() if json_logs else TextFormatter())

    root.addHandler(handler)
    _CONFIGURED = True

    # Third-party noise reduction
    for noisy in ("uvicorn.access", "httpx", "httpcore", "urllib3", "firebase_admin"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    logging.getLogger("uvicorn.error").setLevel(level.upper())

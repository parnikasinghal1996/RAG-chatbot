"""Phase 0: structured JSON logging that refuses raw user text.

Use ``log_event`` for everything. Field names that could carry what a user typed
(``message``, ``query``, ``question``, ``text``, ``prompt``, ``input``) are rejected, so a raw
question cannot reach the logs by accident. Logs go to stderr so stdout stays clean for CLIs.

Phase 6: while a web request is being answered, ``request_id`` holds a random id that every line
logged for it carries (ARCHITECTURE section 8). It is not derived from the client in any way.
"""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

LOGGER_NAME = "hdfc_mf_faq"
BANNED_KEYS = frozenset({"message", "query", "question", "text", "prompt", "input"})
RESERVED_KEYS = frozenset({"ts", "level", "event", "request_id"})

# Set by the web app around one request; every ``log_event`` made in that context carries it.
request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


class _StderrHandler(logging.StreamHandler):
    """Writes to the current ``sys.stderr`` so redirection and test capture both work."""

    def __init__(self) -> None:
        super().__init__()

    @property
    def stream(self):  # type: ignore[override]
        return sys.stderr

    @stream.setter
    def stream(self, value: Any) -> None:
        pass


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        payload.update(getattr(record, "fields", {}))
        return json.dumps(payload, ensure_ascii=False, default=str)


def get_logger() -> logging.Logger:
    """Return the application logger, configuring it once."""
    logger = logging.getLogger(LOGGER_NAME)
    if not logger.handlers:
        handler = _StderrHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def _check_fields(fields: Any, path: str = "") -> None:
    if isinstance(fields, dict):
        for key, value in fields.items():
            if isinstance(key, str) and key.lower() in BANNED_KEYS:
                raise ValueError(
                    f"log field {path + key!r} may carry raw user text and is not allowed"
                )
            _check_fields(value, f"{path}{key}.")
    elif isinstance(fields, list | tuple):
        for item in fields:
            _check_fields(item, path)


def log_event(name: str, **fields: Any) -> None:
    """Emit one INFO JSON log line: ``{"ts", "level", "event": name, **fields}``."""
    _check_fields(fields)
    clash = RESERVED_KEYS & fields.keys()
    if clash:
        raise ValueError(f"log field(s) {sorted(clash)} are reserved")
    current = request_id.get()
    if current is not None:
        fields = {"request_id": current, **fields}
    get_logger().info(name, extra={"fields": fields})

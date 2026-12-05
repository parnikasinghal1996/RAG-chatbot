"""Phase 6: what crosses the HTTP boundary (ARCHITECTURE sections 4 and 5.6).

``ChatRequest`` is the one thing a browser sends. Its message is cleaned before anything reads it
(control characters out, whitespace trimmed) and must then be 1 to ``MAX_QUERY_CHARS`` characters;
anything else is a 422 that does not repeat what was sent. ``ChatResponse`` is the contract from
``common.models``, re-exported so the API has one place to import from.

The other models describe ``/api/meta`` (the copy, the link allowlist and the personal-data
patterns the page needs) and ``/api/health``.
"""

from __future__ import annotations

import unicodedata
from datetime import date
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, field_validator

from common.models import ChatResponse, SourceRef

__all__ = [
    "ChatRequest",
    "ChatResponse",
    "CorpusEntry",
    "HealthResponse",
    "MetaResponse",
    "PiiPatternOut",
    "PiiReply",
    "UiTexts",
    "chat_request_model",
    "clean_message",
]

DEFAULT_MAX_CHARS = 300  # MAX_QUERY_CHARS' default; the app builds its own model from the setting


def clean_message(text: str) -> str:
    """Remove control characters and trim the ends.

    A control character that is also whitespace (a line break from Shift+Enter, a pasted tab)
    becomes a space, so two words never run together; any other control character is dropped.
    The pipeline collapses the whitespace that is left.
    """
    kept = []
    for char in text:
        if unicodedata.category(char) != "Cc":
            kept.append(char)
        elif char.isspace():
            kept.append(" ")
    return "".join(kept).strip()


class ChatRequest(BaseModel):
    """``{"message": "..."}``. Use ``chat_request_model`` for the configured length limit."""

    model_config = ConfigDict(extra="forbid")
    max_chars: ClassVar[int] = DEFAULT_MAX_CHARS

    message: str

    @field_validator("message", mode="before")
    @classmethod
    def _clean(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("message must be text")
        return clean_message(value)

    @field_validator("message")
    @classmethod
    def _length(cls, value: str) -> str:
        if not value:
            raise ValueError("message must not be empty")
        if len(value) > cls.max_chars:
            raise ValueError(f"message must be at most {cls.max_chars} characters")
        return value


def chat_request_model(max_chars: int) -> type[ChatRequest]:
    """``ChatRequest`` limited to ``max_chars`` characters (the ``MAX_QUERY_CHARS`` setting)."""
    limit = max_chars

    class Limited(ChatRequest):
        max_chars: ClassVar[int] = limit

    Limited.__name__ = Limited.__qualname__ = "ChatRequest"
    return Limited


# --- /api/meta ----------------------------------------------------------------------------


class CorpusEntry(BaseModel):
    """One of the five pages the assistant answers from; the page shows a source link only for
    a URL listed here."""

    source_id: str
    title: str
    url: str
    last_updated: date


class PiiPatternOut(BaseModel):
    """A personal-data pattern for the browser: ``flags`` are JavaScript's letters."""

    kind: str
    pattern: str
    flags: str


class PiiReply(BaseModel):
    """What the page shows when it blocks a message itself. ``message`` has a ``{kinds}``
    placeholder; ``kinds`` names each kind of personal data the way the server does."""

    message: str
    kinds: dict[str, str]
    source: SourceRef
    last_updated: date


class UiTexts(BaseModel):
    """The sentences the page itself needs besides the welcome copy."""

    error: str
    network_error: str
    maintenance: str
    stale_note: str


class MetaResponse(BaseModel):
    welcome: str
    examples: list[str]  # exactly three
    disclaimer: str
    last_updated_label: str  # "Last updated from sources:"
    corpus: list[CorpusEntry]
    pii_patterns: list[PiiPatternOut]
    pii_block: PiiReply
    texts: UiTexts
    max_query_chars: int


# --- /api/health --------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded", "unhealthy"]
    index_count: int
    embedding_model: str
    llm: Literal["ok", "unavailable", "disabled"]

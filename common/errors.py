"""Phase 0: domain errors (README section 5)."""

from __future__ import annotations


class AppError(Exception):
    """Base class for all domain errors."""


class SourceNotAllowed(AppError):
    """A URL outside the five-page allowlist was requested or reached."""


class FetchError(AppError):
    """A page or robots.txt could not be fetched (transport failure, bad status, redirect loop)."""


class RobotsDisallowed(FetchError):
    """robots.txt disallows fetching the requested page, so it must not be fetched."""


class ExtractionError(AppError):
    """A page could not be parsed into the expected structure."""


class GateFailed(AppError):
    """A phase exit gate failed. ``problems`` lists what is wrong."""

    def __init__(self, message: str, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.problems: list[str] = list(problems or [])


class IndexMismatch(AppError):
    """The vector index was built with a different embedding model or configuration."""


class IndexMissing(IndexMismatch):
    """There is no vector index to open (never built, or its collection is gone)."""


class LLMUnavailable(AppError):
    """The LLM could not be reached or returned an unusable response."""


class LLMRateLimited(LLMUnavailable):
    """The LLM provider is rate limiting us; one more try after a short wait may work."""


class CorpusError(AppError):
    """The processed documents needed to cite the sources are missing or not as expected."""


class StartupError(AppError):
    """The web app cannot start; the message says what to change (a key, a model id, an index)."""

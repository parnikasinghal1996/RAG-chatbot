"""Phase 5: the language model, behind a one-method interface (ARCHITECTURE 5.5).

``LLMClient.complete(system, user)`` is all the rest of the app knows. ``GroqLLM`` is the real one;
tests use ``tests.fakes.FakeLLM``. Every way a call can fail becomes ``LLMUnavailable`` (a rate
limit becomes its subclass ``LLMRateLimited``, so the caller can wait and try once more), and the
messages carry the kind of failure and the HTTP status only: never the prompt, the reply or the key.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from common.errors import LLMRateLimited, LLMUnavailable
from config.settings import Settings, get_settings

# What the settings may not override; everything else in LLM_EXTRA_PARAMS is passed through
# (so a reasoning model's controls can be set without code changes).
RESERVED_PARAMS = frozenset({"model", "messages", "stream", "n"})
DEFAULT_PARAMS: dict[str, Any] = {"temperature": 0, "max_completion_tokens": 200}
MODELS_SHOWN = 25  # how many available model ids an error message lists


@runtime_checkable
class LLMClient(Protocol):
    def complete(self, system: str, user: str) -> str: ...


def _describe(exc: BaseException) -> str:
    """What went wrong, safe to log: the class of failure and the HTTP status, nothing else."""
    status = getattr(exc, "status_code", None)
    return f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "")


def _as_llm_error(exc: BaseException, action: str) -> LLMUnavailable:
    import groq

    if isinstance(exc, groq.RateLimitError):
        return LLMRateLimited(f"{action}: rate limited (HTTP 429)")
    if isinstance(exc, groq.APITimeoutError):
        return LLMUnavailable(f"{action}: timed out")
    if isinstance(exc, groq.APIConnectionError):
        return LLMUnavailable(f"{action}: could not connect to Groq")
    return LLMUnavailable(f"{action}: {_describe(exc)}")


class GroqLLM:
    """Chat completions on Groq. The client is built on first use, so having no key is an error
    when the model is first needed (and the app can run on the fallback), not at start-up."""

    def __init__(self, settings: Settings | None = None, client: Any = None) -> None:
        self._settings = settings or get_settings()
        reserved = sorted(RESERVED_PARAMS & self._settings.llm_extra_params.keys())
        if reserved:
            raise ValueError(f"LLM_EXTRA_PARAMS may not set {', '.join(reserved)}")
        self._params = {**DEFAULT_PARAMS, **self._settings.llm_extra_params}
        self._client = client

    @property
    def model(self) -> str:
        return self._settings.groq_model

    def _get_client(self) -> Any:
        if self._client is None:
            key = self._settings.groq_api_key
            if key is None:
                raise LLMUnavailable("GROQ_API_KEY is not set")
            from groq import Groq

            self._client = Groq(
                api_key=key.get_secret_value(),
                timeout=self._settings.llm_timeout_s,
                max_retries=0,  # the caller decides whether to try again
            )
        return self._client

    def complete(self, system: str, user: str) -> str:
        client = self._get_client()
        try:
            response = client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                **self._params,
            )
        except LLMUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - every failure is the same to the caller
            raise _as_llm_error(exc, "Groq request") from None
        choices = getattr(response, "choices", None) or []
        if not choices:
            return ""
        return getattr(getattr(choices[0], "message", None), "content", None) or ""

    def check_model(self) -> tuple[str, ...]:
        """Confirm the configured model is available to this key; return every available id.

        Raises ``LLMUnavailable`` with a message that says what to change if it is not.
        """
        client = self._get_client()
        try:
            listed = client.models.list()
        except LLMUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            error = _as_llm_error(exc, "could not list Groq models")
            if getattr(exc, "status_code", None) in (401, 403):
                error = LLMUnavailable(
                    f"Groq rejected the API key ({_describe(exc)}); check GROQ_API_KEY"
                )
            raise error from None
        available = tuple(sorted(model.id for model in getattr(listed, "data", None) or []))
        if self.model not in available:
            shown = ", ".join(available[:MODELS_SHOWN]) or "none"
            extra = len(available) - MODELS_SHOWN
            more = f" and {extra} more" if extra > 0 else ""
            raise LLMUnavailable(
                f"model {self.model!r} is not available to this API key. "
                f"Set GROQ_MODEL to one of: {shown}{more}"
            )
        return available


def build_llm(settings: Settings | None = None) -> GroqLLM | None:
    """The real model when a key is configured, else None (the app then answers from facts only)."""
    settings = settings or get_settings()
    return GroqLLM(settings) if settings.groq_api_key is not None else None

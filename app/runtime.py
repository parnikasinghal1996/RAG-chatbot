"""Phase 6: what the web app needs, built once at start-up (ARCHITECTURE 5.6, 9 and 11).

``build_runtime`` loads the corpus info, checks the language model, opens and warms the index and
joins them into a ``Pipeline``. It decides, once and in one place, what is fatal and what is not:

- No usable index (never built, or empty): the app starts anyway, with ``pipeline=None``, reports
  ``unhealthy`` and shows a maintenance message, so a rebuild in progress is not a crash loop.
- An index built for a different model or chunk config, a missing embedding model, missing
  processed pages: ``StartupError`` with what to run. Serving from a mismatched index would give
  wrong answers without any sign of it.
- The language model: with ``ALLOW_NO_LLM=false`` (the default) a missing key or a model id the
  key cannot use is a ``StartupError``; with ``true`` the app runs on the stored facts alone and
  reports the model as ``disabled``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from app.pipeline import Pipeline
from common.corpus import CorpusInfo, load_corpus_info
from common.errors import (
    AppError,
    CorpusError,
    IndexMismatch,
    IndexMissing,
    LLMUnavailable,
    StartupError,
)
from common.logging import log_event
from common.models import ChatResponse
from common.offline import enforce_offline
from config.settings import Settings, get_settings
from rag.compose import Composer, make_composer
from rag.llm import LLMClient, build_llm
from rag.retrieve import Retriever

NO_LLM_HINT = "Fix that, or set ALLOW_NO_LLM=true to answer from the stored facts only."
_FROM_SETTINGS: Any = object()  # "build the model client from the settings", unlike None


class Answering(Protocol):
    def answer(self, message: str) -> ChatResponse: ...


class TrackedLLM:
    """Wraps the model client and remembers whether its last call worked (for ``/api/health``).

    A reply that the checks reject is not a failure of the model; only ``LLMUnavailable`` is.
    """

    def __init__(self, inner: LLMClient) -> None:
        self.inner = inner
        self.last_call_ok = True

    def complete(self, system: str, user: str) -> str:
        try:
            reply = self.inner.complete(system, user)
        except LLMUnavailable:
            self.last_call_ok = False
            raise
        self.last_call_ok = True
        return reply


@dataclass
class Runtime:
    settings: Settings
    corpus: Mapping[str, CorpusInfo]
    composer: Composer
    pipeline: Answering | None  # None: there is no usable index, so nothing can be answered
    index_count: Callable[[], int] = lambda: 0  # noqa: E731
    llm_state: Callable[[], str] = lambda: "disabled"  # noqa: E731  ok | unavailable | disabled
    problem: str | None = None  # why there is no pipeline: for the log, never shown to a user

    def health(self) -> dict[str, Any]:
        """``status`` is ok (everything works), degraded (it answers, but without the language
        model) or unhealthy (it cannot answer at all)."""
        try:
            count = int(self.index_count())
        except Exception:  # noqa: BLE001 - an index that cannot be read is an unhealthy one
            count = 0
        llm = self.llm_state()
        if self.pipeline is None or count == 0:
            status = "unhealthy"
        else:
            status = "ok" if llm == "ok" else "degraded"
        return {
            "status": status,
            "index_count": count,
            "embedding_model": self.settings.embed_model,
            "llm": llm,
        }


def _check_llm(settings: Settings, llm: LLMClient | None) -> TrackedLLM | None:
    """The model client to use, or None for facts only. Raises ``StartupError`` unless allowed."""
    if llm is None:
        if not settings.allow_no_llm:
            raise StartupError(
                "GROQ_API_KEY is not set. Add it to .env, or set ALLOW_NO_LLM=true "
                "(`make serve NO_LLM=1` does) to answer from the stored facts only."
            )
        log_event("app.llm_disabled", reason="no_key")
        return None
    check = getattr(llm, "check_model", None)  # a test double may have nothing to check
    if check is not None:
        try:
            check()
        except LLMUnavailable as exc:  # the message names the failure and never a key or prompt
            if not settings.allow_no_llm:
                raise StartupError(f"{exc}. {NO_LLM_HINT}") from exc
            log_event("app.llm_disabled", reason="check_failed", detail=str(exc))
            return None
    return TrackedLLM(llm)


def _open_index(settings: Settings, retriever: Retriever) -> str | None:
    """Warm the retriever. Returns why there is no index, or None when it is ready."""
    try:
        retriever.warm()
    except IndexMissing as exc:
        return str(exc)
    except IndexMismatch as exc:
        raise StartupError(str(exc)) from exc
    except (OSError, AppError) as exc:  # no embedding model folder, a model that does not fit
        raise StartupError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - e.g. a damaged Chroma folder
        raise StartupError(
            f"cannot open the index in {settings.chroma_path} ({type(exc).__name__}); "
            "run `make embed` to rebuild it"
        ) from exc
    if retriever.count() == 0:
        return f"the index in {settings.chroma_path} is empty; run `make embed`"
    return None


def build_runtime(
    settings: Settings | None = None,
    *,
    retriever: Retriever | None = None,
    llm: LLMClient | None = _FROM_SETTINGS,
) -> Runtime:
    """Everything the app serves from. ``retriever`` and ``llm`` can be given (tests do)."""
    settings = settings or get_settings()
    enforce_offline()  # before any Hugging Face library is imported: nothing is fetched at runtime
    try:
        corpus = load_corpus_info()
    except CorpusError as exc:
        raise StartupError(f"{exc}. Run `make load` to load the pages.") from exc

    tracked = _check_llm(settings, build_llm(settings) if llm is _FROM_SETTINGS else llm)
    retriever = retriever or Retriever(settings=settings)
    problem = _open_index(settings, retriever)

    def llm_state() -> str:
        if tracked is None:
            return "disabled"
        return "ok" if tracked.last_call_ok else "unavailable"

    pipeline = None if problem else Pipeline(retriever, tracked, settings, corpus)
    runtime = Runtime(
        settings=settings,
        corpus=corpus,
        composer=pipeline.composer if pipeline else make_composer(corpus),
        pipeline=pipeline,
        index_count=retriever.count,
        llm_state=llm_state,
        problem=problem,
    )
    health = runtime.health()
    log_event(
        "app.started", status=health["status"], llm=health["llm"], index=health["index_count"]
    )
    if problem:
        log_event("app.no_index", detail=problem)
    return runtime

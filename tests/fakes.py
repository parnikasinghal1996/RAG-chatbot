"""Test doubles and builders for Phase 5. Every value here is SYNTHETIC: never real fund data."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from common.corpus import CorpusInfo
from common.models import (
    ChatResponse,
    Chunk,
    ChunkMeta,
    QueryPrep,
    RetrievalResult,
    RetrievedChunk,
    SourceRef,
)
from config.aliases import load_aliases
from ingest.sources import SOURCES

SCRAPED = date(2026, 12, 4)


class FakeLLM:
    """Answers from a script: each call takes the next item, a string (the reply) or an
    exception (raised). Once the script runs out it repeats ``default``. Every call is recorded."""

    def __init__(self, *script: str | BaseException, default: str | BaseException = "") -> None:
        self.script = list(script)
        self.default = default
        self.calls: list[tuple[str, str]] = []  # (system, user) for each call

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        item = self.script.pop(0) if self.script else self.default
        if isinstance(item, BaseException):
            raise item
        return item


class CheckedLLM(FakeLLM):
    """A ``FakeLLM`` that also answers the start-up check (``check_model``), as ``GroqLLM`` does:
    it returns the model ids, or raises ``check_error`` (a ``LLMUnavailable``) if there is one."""

    def __init__(
        self,
        *script: str | BaseException,
        models: Sequence[str] = ("synthetic-model",),
        check_error: BaseException | None = None,
        default: str | BaseException = "",
    ) -> None:
        super().__init__(*script, default=default)
        self.models = tuple(models)
        self.check_error = check_error
        self.checks = 0

    def check_model(self) -> tuple[str, ...]:
        self.checks += 1
        if self.check_error is not None:
            raise self.check_error
        return self.models


class FakePipeline:
    """Stands in for ``Pipeline`` in API tests: each call takes the next item of the script, a
    ``ChatResponse`` (returned) or an exception (raised), then repeats ``default``. Every message
    it is given is recorded."""

    def __init__(
        self,
        *script: ChatResponse | BaseException,
        default: ChatResponse | BaseException | None = None,
    ) -> None:
        self.script = list(script)
        self.default = default or canned_answer()
        self.messages: list[str] = []

    def answer(self, message: str) -> ChatResponse:
        self.messages.append(message)
        item = self.script.pop(0) if self.script else self.default
        if isinstance(item, BaseException):
            raise item
        return item


def canned_answer(text: str = "The expense ratio is 9.99%.", source_id: str = "hdfc-mid-cap"):
    """A valid ``answer`` reply citing one of the five pages (a synthetic figure)."""
    source = SOURCES[source_id]
    return ChatResponse(
        type="answer",
        message=text,
        source=SourceRef(title=source.display_name, url=source.url),
        last_updated=SCRAPED,
    )


def make_corpus(scraped: date = SCRAPED, factsheet: dict[str, str] | None = None):
    """CorpusInfo for the five allowlisted pages (their real URLs, a synthetic date)."""
    factsheet = factsheet or {}
    return {
        source.id: CorpusInfo(
            source_id=source.id,
            title=source.display_name,
            url=source.url,
            scraped_at=scraped,
            page_type=source.page_type,
            factsheet_url=factsheet.get(source.id),
        )
        for source in SOURCES.values()
    }


def _meta(source_id: str, kind: str, section: str, key: str = "", value: str = "") -> ChunkMeta:
    source = SOURCES[source_id]
    return ChunkMeta(
        source_id=source_id,
        source_url=source.url,
        scheme_name=source.display_name,
        page_type=source.page_type,
        category=source.category,
        kind=kind,
        section=section,
        fact_key=key,
        fact_value=value,
        scraped_at=SCRAPED.isoformat(),
        token_count=20,
    )


def fact_chunk(source_id: str, key: str, value: str) -> Chunk:
    """A fact chunk as Phase 2 writes it: "<scheme> | <Label>: <value>."."""
    source = SOURCES[source_id]
    label = load_aliases().fact_spec(key, source.page_type).label
    return Chunk(
        chunk_id=f"{source_id}:fact:{key}",
        text=f"{source.display_name} | {label}: {value}.",
        metadata=_meta(source_id, "fact", label, key, value),
    )


def section_chunk(source_id: str, title: str, body: str, n: int = 0) -> Chunk:
    source = SOURCES[source_id]
    slug = title.lower().replace(" ", "-")
    return Chunk(
        chunk_id=f"{source_id}:section:{slug}:{n}",
        text=f"{source.display_name} | {title}: {body}",
        metadata=_meta(source_id, "section", title),
    )


def hit(chunk: Chunk, score: float = 0.9) -> RetrievedChunk:
    return RetrievedChunk(chunk=chunk, score=score)


def make_prep(
    normalized: str = "question",
    *,
    scheme_ids: Sequence[str] = (),
    fact_keys: Sequence[str] = (),
    amc_mentioned: bool = False,
    definitional: bool = False,
    clarify: str | None = None,
) -> QueryPrep:
    return QueryPrep(
        normalized=normalized,
        expanded=normalized,
        scheme_ids=list(scheme_ids),
        amc_mentioned=amc_mentioned,
        fact_keys=list(fact_keys),
        definitional=definitional,
        clarify=clarify,
    )


def make_retrieval(
    chunks: Sequence[Chunk],
    prep: QueryPrep | None = None,
    *,
    confident: bool = True,
    source_id: str | None = None,
    missing: Sequence[str] = (),
) -> RetrievalResult:
    hits = [hit(chunk, 0.9 - 0.01 * rank) for rank, chunk in enumerate(chunks)]
    return RetrievalResult(
        chunks=hits,
        top_score=hits[0].score if hits else 0.0,
        confident=confident and bool(hits),
        source_id=hits[0].chunk.metadata.source_id if hits else source_id,
        prep=prep or make_prep(),
        missing_facts=list(missing),
    )

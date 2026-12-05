"""Phase 0: shared data contracts (ARCHITECTURE section 4 plus README refinements 1-3).

Every phase reads and writes these models, so a change here is a change to the interface
between phases. All models forbid unknown fields to catch typos early.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DISCLAIMER = "Facts-only. No investment advice."

FACT_KEYS: list[str] = [
    "expense_ratio",
    "exit_load",
    "min_sip",
    "min_lumpsum",
    "lock_in",
    "riskometer",
    "benchmark",
    "fund_manager",
    "aum",
    "launch_date",  # not populated for schemes: the source pages contradict themselves (Phase 1)
]
# Facts that only exist on the AMC overview page. "aum" there means the AMC's total AUM.
AMC_FACT_KEYS: list[str] = [
    "aum",
    "incorporation_date",
    "sponsor",
    "trustee",
    "managing_director",
    "ceo",
    "cio",
    "compliance_officer",
    "investor_service_officer",
    "address",
]
REQUIRED_FACTS: dict[str, list[str]] = {
    "scheme": ["expense_ratio", "exit_load", "min_sip", "riskometer", "benchmark"],
    "amc": ["aum"],
}
ELSS_EXTRA_REQUIRED: list[str] = ["lock_in"]  # applies when source_id == "hdfc-elss"
# Glossary sections ("Understand terms: Exit load") are titled with this prefix by Phase 1, and
# Phase 4 recognises them by it. One constant keeps the two from drifting apart.
GLOSSARY_PREFIX = "Understand terms:"

ResponseType = Literal["answer", "refusal", "not_found", "clarify", "pii_blocked", "error"]
PageType = Literal["scheme", "amc"]
Extractor = Literal["next_data", "dom", "playwright_dom"]
IntentKind = Literal["pii", "advice", "performance", "out_of_scope", "factual"]
ClarifyReason = Literal["multiple_schemes", "no_scheme"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Phase 1 output ---------------------------------------------------------------------


class Section(Contract):
    title: str
    text: str


class ProcessedDoc(Contract):
    source_id: str
    source_url: str
    page_type: PageType
    scheme_name: str  # for the AMC page this holds the AMC name
    category: str = ""
    scraped_at: date
    extractor: Extractor
    facts: dict[str, str] = Field(default_factory=dict)
    provenance: dict[str, str] = Field(default_factory=dict)
    sections: list[Section] = Field(default_factory=list)
    factsheet_url: str | None = None
    dropped: list[str] = Field(default_factory=list)


# --- Phase 2 output ---------------------------------------------------------------------


class ChunkMeta(Contract):
    """Scalar values only: ChromaDB metadata cannot hold lists, dicts or None."""

    source_id: str
    source_url: str
    scheme_name: str
    page_type: str
    category: str
    kind: Literal["fact", "section"]
    section: str
    fact_key: str = ""
    fact_value: str = ""
    scraped_at: str
    token_count: int


class Chunk(Contract):
    chunk_id: str
    text: str
    metadata: ChunkMeta


# --- Phase 4 ----------------------------------------------------------------------------


class RetrievedChunk(Contract):
    chunk: Chunk
    score: float  # cosine similarity, 1 - chroma distance


class QueryPrep(Contract):
    """What ``rag.query_prep.prepare`` understood about a question (a pure function of its text)."""

    normalized: str  # lowercase plain words: what the alias phrases are matched against
    expanded: str  # text that gets embedded
    scheme_ids: list[str]  # schemes named, in order of appearance, without repeats
    amc_mentioned: bool  # the fund house itself is named ("HDFC Mutual Fund")
    fact_keys: list[str]  # facts asked for, in order of appearance, without repeats
    definitional: bool  # asks what a term means, and names no scheme or fund house
    clarify: ClarifyReason | None  # set when the question cannot be answered without a follow-up


class RetrievalResult(Contract):
    """The evidence for one question. ``chunks`` all come from the one page the answer cites.

    Facts that were asked for come first (in the order asked), then the rest, best first.
    ``missing_facts`` names facts that were asked for but are not on that page; a question whose
    every requested fact is missing returns no chunks, so nothing else can be passed off as the
    answer.
    """

    chunks: list[RetrievedChunk]
    top_score: float  # best similarity among ``chunks``; 0.0 when there are none
    confident: bool  # there is evidence and top_score reaches the threshold
    source_id: str | None  # the page the answer cites; set even when no chunk is returned
    prep: QueryPrep
    missing_facts: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_source_and_honest_confidence(self) -> RetrievalResult:
        sources = {item.chunk.metadata.source_id for item in self.chunks}
        if len(sources) > 1:
            raise ValueError(f"chunks must come from one source, got {sorted(sources)}")
        if sources and self.source_id not in sources:
            raise ValueError(f"source_id {self.source_id!r} is not the source of the chunks")
        if self.confident and not self.chunks:
            raise ValueError("a confident result needs at least one chunk")
        unknown = [key for key in self.missing_facts if key not in {*FACT_KEYS, *AMC_FACT_KEYS}]
        if unknown:
            raise ValueError(f"missing_facts has unknown fact keys: {unknown}")
        return self


# --- Phase 5 / 6 ------------------------------------------------------------------------


class Intent(Contract):
    kind: IntentKind
    rule_id: str = ""


class SourceRef(Contract):
    title: str
    url: str


class ChatResponse(Contract):
    type: ResponseType
    message: str
    source: SourceRef | None
    last_updated: date | None
    disclaimer: str = DISCLAIMER
    debug: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _one_source_unless_error(self) -> ChatResponse:
        # PRD: every answer carries one source link. Only a transport-level error may omit it.
        if self.type != "error" and self.source is None:
            raise ValueError(f"a '{self.type}' response must carry exactly one source")
        return self

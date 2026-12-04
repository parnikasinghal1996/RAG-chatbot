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
    normalized: str
    expanded: str  # text that gets embedded
    scheme_ids: list[str]
    amc_mentioned: bool
    fact_keys: list[str]
    definitional: bool
    clarify: ClarifyReason | None


class RetrievalResult(Contract):
    chunks: list[RetrievedChunk]  # all from one source, best first
    top_score: float
    confident: bool
    source_id: str | None
    prep: QueryPrep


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

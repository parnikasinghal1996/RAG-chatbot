"""Phase 0: data contracts round-trip and enforce their invariants."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

import pytest
from pydantic import BaseModel, ValidationError

from common import models
from common.models import (
    DISCLAIMER,
    ELSS_EXTRA_REQUIRED,
    FACT_KEYS,
    REQUIRED_FACTS,
    ChatResponse,
    Chunk,
    ChunkMeta,
    Contract,
    Intent,
    ProcessedDoc,
    QueryPrep,
    RetrievalResult,
    RetrievedChunk,
    Section,
    SourceRef,
)

# --- builders (SYNTHETIC values: obviously fake, never real fund data) --------------------


def meta_kwargs(**overrides) -> dict:
    base = {
        "source_id": "test-fund",
        "source_url": "https://example.test/fund",
        "scheme_name": "Test Fund",
        "page_type": "scheme",
        "category": "Test Cap",
        "kind": "fact",
        "section": "Expense ratio",
        "fact_key": "expense_ratio",
        "fact_value": "9.99%",
        "scraped_at": "2026-12-04",
        "token_count": 31,
    }
    return base | overrides


def make_meta() -> ChunkMeta:
    return ChunkMeta(**meta_kwargs())


def make_chunk() -> Chunk:
    return Chunk(
        chunk_id="test-fund:fact:expense_ratio",
        text="Test Fund | Expense ratio: 9.99%.",
        metadata=make_meta(),
    )


def make_prep() -> QueryPrep:
    return QueryPrep(
        normalized="expense ratio of test fund",
        expanded="Test Fund Expense ratio expense ratio of test fund",
        scheme_ids=["test-fund"],
        amc_mentioned=False,
        fact_keys=["expense_ratio"],
        definitional=False,
        clarify=None,
    )


def make_doc() -> ProcessedDoc:
    return ProcessedDoc(
        source_id="test-fund",
        source_url="https://example.test/fund",
        page_type="scheme",
        scheme_name="Test Fund",
        category="Test Cap",
        scraped_at=date(2026, 12, 4),
        extractor="next_data",
        facts={"expense_ratio": "9.99%"},
        provenance={"expense_ratio": "next_data:props.pageProps.x"},
        sections=[Section(title="About", text="Synthetic text.")],
        factsheet_url=None,
        dropped=["returns_table"],
    )


def make_response() -> ChatResponse:
    return ChatResponse(
        type="answer",
        message="The expense ratio of Test Fund is 9.99%.",
        source=SourceRef(title="Test Fund", url="https://example.test/fund"),
        last_updated=date(2026, 12, 4),
        debug={"top_score": 0.61, "llm_used": True},
    )


FACTORIES: dict[type[BaseModel], Callable[[], BaseModel]] = {
    Section: lambda: Section(title="About", text="Synthetic text."),
    ProcessedDoc: make_doc,
    ChunkMeta: make_meta,
    Chunk: make_chunk,
    RetrievedChunk: lambda: RetrievedChunk(chunk=make_chunk(), score=0.72),
    QueryPrep: make_prep,
    RetrievalResult: lambda: RetrievalResult(
        chunks=[RetrievedChunk(chunk=make_chunk(), score=0.72)],
        top_score=0.72,
        confident=True,
        source_id="test-fund",
        prep=make_prep(),
    ),
    Intent: lambda: Intent(kind="factual", rule_id="default"),
    SourceRef: lambda: SourceRef(title="Test Fund", url="https://example.test/fund"),
    ChatResponse: make_response,
}


# --- round trips --------------------------------------------------------------------------


def test_every_contract_has_a_round_trip_case():
    contracts = {
        obj
        for obj in vars(models).values()
        if isinstance(obj, type) and issubclass(obj, Contract) and obj is not Contract
    }
    assert contracts == set(FACTORIES), "add a factory for every new contract model"


@pytest.mark.parametrize("cls", list(FACTORIES), ids=lambda c: c.__name__)
def test_round_trip(cls: type[BaseModel]):
    original = FACTORIES[cls]()
    assert cls.model_validate_json(original.model_dump_json()) == original
    assert cls.model_validate(original.model_dump()) == original
    assert cls.model_json_schema()  # schema generation works


def test_scraped_at_parses_from_iso_string():
    doc = make_doc().model_dump(mode="json")
    assert doc["scraped_at"] == "2026-12-04"
    assert ProcessedDoc.model_validate(doc).scraped_at == date(2026, 12, 4)


# --- ChunkMeta is scalar-only (Chroma restriction) ----------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        {"section": ["a", "b"]},
        {"section": {"a": 1}},
        {"section": 5},
        {"category": None},
        {"fact_key": None},
        {"fact_value": None},
        {"token_count": "many"},
        {"token_count": [1]},
        {"kind": "other"},
        {"unexpected_field": 1},
    ],
)
def test_chunk_meta_rejects_non_scalar_or_unknown(bad: dict):
    with pytest.raises(ValidationError):
        ChunkMeta(**meta_kwargs(**bad))


def test_chunk_meta_allows_empty_strings_for_section_chunks():
    meta = ChunkMeta(**meta_kwargs(kind="section", fact_key="", fact_value=""))
    assert meta.fact_key == "" and meta.fact_value == ""
    assert all(isinstance(v, str | int) for v in meta.model_dump().values())


# --- ChatResponse -------------------------------------------------------------------------


def test_chat_response_rejects_unknown_type():
    with pytest.raises(ValidationError):
        ChatResponse(type="advice", message="x", source=None, last_updated=None)


@pytest.mark.parametrize("kind", ["answer", "refusal", "not_found", "clarify", "pii_blocked"])
def test_chat_response_requires_one_source_unless_error(kind: str):
    with pytest.raises(ValidationError):
        ChatResponse(type=kind, message="x", source=None, last_updated=None)
    ok = ChatResponse(
        type=kind,
        message="x",
        source=SourceRef(title="t", url="https://example.test/"),
        last_updated=None,
    )
    assert ok.source is not None


def test_chat_response_error_may_omit_source():
    resp = ChatResponse(
        type="error", message="Something went wrong.", source=None, last_updated=None
    )
    assert resp.source is None


def test_disclaimer_default_is_exact():
    assert DISCLAIMER == "Facts-only. No investment advice."
    assert make_response().disclaimer == DISCLAIMER


# --- other contracts ----------------------------------------------------------------------


def test_extra_fields_are_forbidden_everywhere():
    with pytest.raises(ValidationError):
        SourceRef(title="t", url="u", surprise=1)
    with pytest.raises(ValidationError):
        Intent(kind="factual", extra="x")


def test_invalid_literals_rejected():
    with pytest.raises(ValidationError):
        Intent(kind="chitchat")
    with pytest.raises(ValidationError):
        QueryPrep(**(make_prep().model_dump() | {"clarify": "maybe"}))
    with pytest.raises(ValidationError):
        ProcessedDoc(**(make_doc().model_dump() | {"page_type": "fund"}))
    with pytest.raises(ValidationError):
        ProcessedDoc(**(make_doc().model_dump() | {"extractor": "regex"}))


def test_fact_constants_are_consistent():
    assert len(FACT_KEYS) == len(set(FACT_KEYS))
    assert set(ELSS_EXTRA_REQUIRED) <= set(FACT_KEYS)
    for required in REQUIRED_FACTS.values():
        assert set(required) <= set(FACT_KEYS)
    assert set(REQUIRED_FACTS) == {"scheme", "amc"}
    assert "lock_in" in ELSS_EXTRA_REQUIRED


# --- RetrievalResult invariants ---------------------------------------------------------


def make_result(**overrides) -> RetrievalResult:
    fields = {
        "chunks": [RetrievedChunk(chunk=make_chunk(), score=0.72)],
        "top_score": 0.72,
        "confident": True,
        "source_id": "test-fund",
        "prep": make_prep(),
    } | overrides
    return RetrievalResult(**fields)


def chunk_from(source_id: str) -> RetrievedChunk:
    chunk = make_chunk().model_copy(
        update={"metadata": ChunkMeta(**meta_kwargs(source_id=source_id))}
    )
    return RetrievedChunk(chunk=chunk, score=0.5)


def test_missing_facts_default_to_none_missing():
    assert make_result().missing_facts == []


def test_a_result_may_name_the_page_it_cites_without_carrying_any_chunk():
    result = make_result(chunks=[], top_score=0.0, confident=False, missing_facts=["launch_date"])
    assert result.source_id == "test-fund" and result.missing_facts == ["launch_date"]


def test_chunks_from_two_sources_are_rejected():
    with pytest.raises(ValidationError, match="one source"):
        make_result(chunks=[chunk_from("test-fund"), chunk_from("other-fund")])


def test_source_id_must_be_the_source_of_the_chunks():
    with pytest.raises(ValidationError, match="not the source of the chunks"):
        make_result(source_id="other-fund")
    with pytest.raises(ValidationError, match="not the source of the chunks"):
        make_result(source_id=None)


def test_a_confident_result_needs_evidence():
    with pytest.raises(ValidationError, match="at least one chunk"):
        make_result(chunks=[], top_score=0.0, confident=True)


@pytest.mark.parametrize("key", ["lock_in", "ceo", "launch_date"])
def test_missing_facts_accepts_every_known_fact_key(key: str):
    assert make_result(missing_facts=[key]).missing_facts == [key]


def test_missing_facts_rejects_made_up_keys():
    with pytest.raises(ValidationError, match="unknown fact keys"):
        make_result(missing_facts=["nav"])


def test_the_glossary_prefix_matches_what_the_extractor_writes():
    from common.models import GLOSSARY_PREFIX

    assert GLOSSARY_PREFIX == "Understand terms:"  # the title format Phase 1 has always used

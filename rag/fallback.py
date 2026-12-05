"""Phase 5: answers built by code, never by a model (ARCHITECTURE 5.5).

When the LLM is down, rate limited, or gives an answer that fails validation, a question about a
fact is still answered correctly: the fact's value comes straight from its chunk's metadata and is
put into a fixed sentence. A question about what a term means is answered with the glossary
entry's own text, truncated. Anything else has no deterministic answer and is "not found".
"""

from __future__ import annotations

import re

from common.models import GLOSSARY_PREFIX, QueryPrep, RetrievedChunk
from common.text import split_sentences

MAX_SENTENCES = 3

# One sentence per fact. {scheme} is the page's name ("HDFC Mid Cap Fund Direct Growth", or
# "HDFC Mutual Fund" for the AMC page) and {value} the fact exactly as stored, after cleaning.
FACT_TEMPLATES: dict[str, str] = {
    "expense_ratio": "The expense ratio of {scheme} is {value}.",
    "exit_load": "The exit load of {scheme} is {value}.",
    "min_sip": "The minimum SIP amount for {scheme} is {value}.",
    "min_lumpsum": "The minimum lumpsum investment in {scheme} is {value}.",
    "lock_in": "The lock-in period of {scheme} is {value}.",
    "riskometer": "The riskometer rating of {scheme} is {value}.",
    "benchmark": "The benchmark of {scheme} is {value}.",
    "fund_manager": "The fund manager(s) of {scheme}: {value}.",
    "aum": "The fund size (AUM) of {scheme} is {value}.",
    "incorporation_date": "{scheme} was incorporated on {value}.",
    "sponsor": "The sponsor of {scheme} is {value}.",
    "trustee": "The trustee of {scheme} is {value}.",
    "managing_director": "The managing director of {scheme} is {value}.",
    "ceo": "The CEO of {scheme} is {value}.",
    "cio": "The CIO of {scheme}: {value}.",
    "compliance_officer": "The compliance officer of {scheme} is {value}.",
    "investor_service_officer": "The investor service officer of {scheme} is {value}.",
    "address": "The address of {scheme} is {value}.",
}
# "aum" means the fund house's total on the AMC page.
AMC_TEMPLATES: dict[str, str] = {
    "aum": "The total AUM of {scheme} is {value} (as of the end of the last quarter).",
}

_LEADING_EXIT_LOAD = re.compile(r"^exit load of\s+", re.IGNORECASE)
_ROLE_IN_BRACKETS = re.compile(r"\s*\((?:chief executive officer|ceo)\)\s*$", re.IGNORECASE)


def clean_fact_value(key: str, value: str) -> str:
    """The fact as it reads inside a sentence: no leading "Exit load of", no repeated role."""
    cleaned = value.strip()
    if key == "exit_load":
        cleaned = _LEADING_EXIT_LOAD.sub("", cleaned)
    elif key == "ceo":
        cleaned = _ROLE_IN_BRACKETS.sub("", cleaned)
    return cleaned.rstrip(". ").strip()


def _sentence(hit: RetrievedChunk) -> str | None:
    meta = hit.chunk.metadata
    if meta.kind != "fact" or not meta.fact_value:
        return None
    templates = AMC_TEMPLATES if meta.page_type == "amc" else {}
    template = templates.get(meta.fact_key) or FACT_TEMPLATES.get(meta.fact_key)
    if template is None:
        return None
    value = clean_fact_value(meta.fact_key, meta.fact_value)
    return template.format(scheme=meta.scheme_name, value=value)


def fact_answer(prep: QueryPrep, chunks: list[RetrievedChunk]) -> str | None:
    """One sentence per fact asked for, in the order asked (at most three), or None."""
    by_key = {
        hit.chunk.metadata.fact_key: hit
        for hit in reversed(chunks)  # reversed, so the best-ranked chunk of a key wins
        if hit.chunk.metadata.kind == "fact"
    }
    sentences = [
        sentence
        for key in prep.fact_keys
        if key in by_key and (sentence := _sentence(by_key[key])) is not None
    ]
    return " ".join(sentences[:MAX_SENTENCES]) or None


def glossary_entry(chunks: list[RetrievedChunk]) -> tuple[str, str] | None:
    """(term, definition) of the first chunk if it is a glossary entry, else None."""
    if not chunks:
        return None
    meta = chunks[0].chunk.metadata
    if meta.kind != "section" or not meta.section.startswith(GLOSSARY_PREFIX):
        return None
    term = meta.section[len(GLOSSARY_PREFIX) :].strip()
    _, _, definition = chunks[0].chunk.text.partition(f"{meta.section}: ")
    return (term, definition.strip()) if term and definition.strip() else None


def glossary_answer(chunks: list[RetrievedChunk]) -> str | None:
    """The glossary entry quoted ("Exit load: A fee payable ..."), cut to three sentences."""
    entry = glossary_entry(chunks)
    if entry is None:
        return None
    term, definition = entry
    return f"{term}: {' '.join(split_sentences(definition)[:MAX_SENTENCES])}"


def fallback_answer(prep: QueryPrep, chunks: list[RetrievedChunk]) -> str | None:
    """The deterministic answer for ``prep`` from ``chunks``, or None if there is none."""
    if prep.definitional:
        return glossary_answer(chunks)
    return fact_answer(prep, chunks)

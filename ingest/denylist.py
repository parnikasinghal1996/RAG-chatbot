"""Phase 1: performance and comparison content never enters the corpus.

"No performance claims" is enforced here, at ingestion, so the assistant cannot quote what was
never indexed. Three layers:

1. ``DENIED_JSON_NODES``: known page-JSON nodes that carry returns, rankings or comparisons.
   They are never read (except one named scalar, the riskometer) and are listed in ``dropped``.
2. ``is_performance_text``: applied to section titles, FAQ questions and answers, glossary
   terms and narrative paragraphs.
3. ``mentions_hard_performance_terms``: a strict subset (CAGR, XIRR) checked against section
   *bodies* by the load gate. It is deliberately narrow: tax text legitimately says "returns".
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# JSON keys (scheme pages) holding returns, rankings, comparisons or generated verdicts.
DENIED_JSON_NODES: dict[str, str] = {
    "stats": "fund/category returns and rank",
    "return_stats": "returns, ratios and rank (only the riskometer scalar is read)",
    "sip_return": "SIP returns",
    "simple_return": "absolute returns",
    "peerComparison": "peer comparison table",
    "analysis": "generated pros/cons comparing returns to the category",
    "meta_desc": "SEO text quoting a three-year return",
}

_PERFORMANCE = re.compile(
    r"\breturns?\b|\bcagr\b|\bxirr\b|\bannuali[sz]ed\b|\bperformance\b|\bperformed\b"
    r"|\boutperform\w*|\bunderperform\w*|\brank(?:s|ed|ing|ings)?\b|\balpha\b|\bbeta\b"
    r"|\bsharpe\b|\bsortino\b|\bstandard deviation\b|\bpeers?\b|\bsimilar funds\b"
    r"|\btrack record\b|\btrailing\b",
    re.IGNORECASE,
)
_HARD_TERMS = re.compile(r"\bcagr\b|\bxirr\b", re.IGNORECASE)


def is_performance_text(text: str) -> bool:
    """True if ``text`` talks about returns, performance, ranking or peer comparison."""
    return bool(_PERFORMANCE.search(text or ""))


def mentions_hard_performance_terms(text: str) -> bool:
    """True if ``text`` contains CAGR or XIRR. Used by the load gate on section bodies."""
    return bool(_HARD_TERMS.search(text or ""))


def denied_nodes_present(node: dict) -> list[str]:
    """Names of denylisted JSON keys that are present (and non-empty) in ``node``."""
    return sorted(key for key in DENIED_JSON_NODES if node.get(key))


def keep_paragraphs(paragraphs: Iterable[str]) -> tuple[list[str], list[str]]:
    """Split paragraphs into (kept, dropped) using ``is_performance_text``."""
    kept: list[str] = []
    dropped: list[str] = []
    for paragraph in paragraphs:
        (dropped if is_performance_text(paragraph) else kept).append(paragraph)
    return kept, dropped

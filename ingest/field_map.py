"""Phase 1: where each fact lives in the page JSON, and how it is formatted.

Verified against the five live pages on 2026-12-04; ``docs/source_schema.md`` has the evidence.

Scheme pages keep their data at ``props.pageProps.mfServerSideData`` (paths below are relative
to that node). The AMC page keeps it in ``props.pageProps.amcMainPageData[*].key_information``.

Fields that exist on the page but must NOT be used, because the page contradicts itself:
- ``fund_manager``: stale (names managers who left); the page displays ``fund_manager_details``.
- ``nfo_risk``: the launch-time risk label; the page displays ``return_stats[0].risk``.
- ``launch_date``: 01-Jan-2013 in the JSON, 10 Dec 1999 (the AMC's date) in the About text.
- The rendered "About" paragraph: it reports the AMC's total AUM and incorporation date as if
  they were the scheme's.
A wrong fact is worse than a missing one, so none of these is read.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ingest.normalize import (
    clean_text,
    format_aum_cr,
    format_date,
    format_inr,
    format_lock_in,
    format_names,
    format_percent,
    format_text,
)

Path = tuple[str | int, ...]  # a key (str), list index (int) or "*" (collect over a list)
Resolver = Callable[[dict], Any]
Candidate = Path | Resolver
Formatter = Callable[[Any], str | None]

# SEBI riskometer levels, longest first so regex alternation prefers "Very High" over "High".
RISK_LEVELS: tuple[str, ...] = (
    "Moderately High",
    "Low to Moderate",
    "Very High",
    "Moderate",
    "High",
    "Low",
)


def dig(obj: Any, path: Path) -> Any:
    """Follow ``path`` into ``obj``. Missing steps give None; ``"*"`` collects a list."""
    current = obj
    for index, part in enumerate(path):
        if part == "*":
            if not isinstance(current, list):
                return None
            rest = path[index + 1 :]
            values = [dig(item, rest) for item in current]
            return [value for value in values if value not in (None, "")]
        if isinstance(part, int):
            if not isinstance(current, list) or not -len(current) <= part < len(current):
                return None
            current = current[part]
        else:
            if not isinstance(current, dict) or part not in current:
                return None
            current = current[part]
    return current


def render_path(path: Path) -> str:
    """('return_stats', 0, 'risk') -> 'return_stats[0].risk'."""
    out = ""
    for part in path:
        if part == "*":
            out += "[*]"
        elif isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else part
    return out


def format_risk(value: Any) -> str | None:
    """Accept only a recognised riskometer level, returned in its canonical spelling."""
    text = clean_text(value)
    for level in RISK_LEVELS:
        if text.lower() == level.lower():
            return level
    return None


def peer_self_risk(payload: dict) -> Any:
    """The scheme's own row in the peer table, read for its riskometer only."""
    for row in payload.get("peerComparison") or []:
        if isinstance(row, dict) and row.get("search_id") == payload.get("search_id"):
            return row.get("risk")
    return None


# fact key -> (candidate locations tried in order, formatter)
SCHEME_FACTS: dict[str, tuple[list[Candidate], Formatter]] = {
    "expense_ratio": ([("expense_ratio",)], format_percent),
    "exit_load": ([("exit_load",), ("historic_exit_loads", 0, "note")], format_text),
    "min_sip": ([("min_sip_investment",)], format_inr),
    "min_lumpsum": ([("min_investment_amount",)], format_inr),  # shown as "Min. for 1st investment"
    "lock_in": ([("lock_in",)], format_lock_in),
    "riskometer": ([("return_stats", 0, "risk"), peer_self_risk], format_risk),
    "benchmark": ([("benchmark_name",), ("benchmark",)], format_text),
    "fund_manager": ([("fund_manager_details", "*", "person_name")], format_names),
    "aum": ([("aum",)], format_aum_cr),
}

# Paths relative to the ``key_information`` node on the AMC page.
AMC_FACTS: dict[str, tuple[list[Candidate], Formatter]] = {
    "aum": ([("total_aum",)], format_aum_cr),
    "incorporation_date": ([("amc_incorporation_date",)], format_date),
    "sponsor": ([("sponsor_name",)], format_names),
    "trustee": ([("trustee_organisation",)], format_text),
    "managing_director": ([("md",)], format_text),
    "ceo": ([("ceo",)], format_text),
    "cio": ([("cio",)], format_text),
    "compliance_officer": ([("compliance_officer",)], format_text),
    "investor_service_officer": ([("investor_service_officer",)], format_text),
    "address": ([("address",)], format_text),
}

# Display labels for the AMC facts (used to rebuild "Key information" when only the DOM is used).
AMC_FACT_LABELS: dict[str, str] = {
    "incorporation_date": "AMC Incorporation Date",
    "sponsor": "Sponsor name",
    "trustee": "Trustee organisation",
    "cio": "CIO",
    "managing_director": "MD",
    "ceo": "CEO",
    "compliance_officer": "Compliance Officer",
    "investor_service_officer": "Investor Service Officer",
    "aum": "Total AUM (as of end of last quarter)",
    "address": "Address",
}

# Per-source overrides: {source_id: {fact_key: [candidates]}}. Empty: all four scheme pages
# share one structure. Add an entry here if a page ever differs.
SOURCE_OVERRIDES: dict[str, dict[str, list[Candidate]]] = {}

# Labels the AMC page shows in its "Key information" block, in display order:
# (display label, key_information field, formatter)
AMC_KEY_INFO_LINES: list[tuple[str, str, Formatter]] = [
    ("Mutual fund name", "fund_house", format_text),
    ("Asset management company name", "asset_management_company", format_text),
    ("AMC Incorporation Date", "amc_incorporation_date", format_date),
    ("Sponsor name", "sponsor_name", format_names),
    ("Trustee organisation", "trustee_organisation", format_text),
    ("Name of trustees", "name_of_trustee", lambda v: format_names(v) if v else None),
    ("CIO", "cio", format_text),
    ("MD", "md", format_text),
    ("CEO", "ceo", format_text),
    ("Compliance Officer", "compliance_officer", format_text),
    ("Investor Service Officer", "investor_service_officer", format_text),
    ("Total AUM (as of end of last quarter)", "total_aum", format_aum_cr),
    ("Address", "address", format_text),
]

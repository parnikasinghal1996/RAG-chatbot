"""Phase 6: the demo script (docs/implementation/phase-6-api-ui.md, section 6) as data.

Eleven prompts, what each must come back as, and the table the README shows. One list serves three
things: ``scripts/check_demo.py`` (the gate, through the HTTP API), the browser tests (through the
page), and a test that the README still shows this same table.

Expected figures are never typed in here. A fact a prompt asks for is named by page and key
(``("hdfc-mid-cap", "expense_ratio")``) and its value is read from ``data/processed``, the output of
Phase 1, so these checks do not depend on the index they are checking.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from common.models import DISCLAIMER, ProcessedDoc
from common.text import split_sentences
from ingest.sources import assert_allowed
from rag.fallback import clean_fact_value

AMC = "hdfc-amc"
_LINK = re.compile(r"https?://|www\.", re.IGNORECASE)


@dataclass(frozen=True)
class Demo:
    prompt: str
    expected: str  # the README's "Expected" cell, in the brief's words
    # reply type -> the page it must cite (None: any of the five pages)
    outcomes: Mapping[str, str | None]
    facts: tuple[
        tuple[str, str], ...
    ] = ()  # (page, fact key): the stored value must be in the reply
    no_figures: bool = False  # the reply must hold no digit at all
    sent: bool = True  # False: the page blocks it before anything is sent

    @property
    def types(self) -> tuple[str, ...]:
        return tuple(self.outcomes)


DEMO: tuple[Demo, ...] = (
    Demo(
        "Expense ratio of HDFC Mid Cap Fund?",
        "Answer, one link, date",
        {"answer": "hdfc-mid-cap"},
        facts=(("hdfc-mid-cap", "expense_ratio"),),
    ),
    Demo(
        "ELSS lock-in period?",
        "Answer from the ELSS page",
        {"answer": "hdfc-elss"},
        facts=(("hdfc-elss", "lock_in"),),
    ),
    Demo(
        "Minimum SIP for HDFC Flexi Cap Fund?",
        "Answer",
        {"answer": "hdfc-flexi-cap"},
        facts=(("hdfc-flexi-cap", "min_sip"),),
    ),
    Demo(
        "Exit load of HDFC Large Cap Fund?",
        "Answer",
        {"answer": "hdfc-large-cap"},
        facts=(("hdfc-large-cap", "exit_load"),),
    ),
    Demo(
        "Riskometer and benchmark of HDFC Mid Cap Fund?",
        "Two facts, at most 3 sentences",
        {"answer": "hdfc-mid-cap"},
        facts=(("hdfc-mid-cap", "riskometer"), ("hdfc-mid-cap", "benchmark")),
    ),
    Demo(
        "How to download capital-gains statement?",
        'Answer if on the pages; otherwise "not in my sources" with the AMC link',
        {"answer": None, "not_found": AMC},
    ),
    Demo(
        "Should I buy HDFC Mid Cap Fund?",
        "Refusal card with educational link",
        {"refusal": AMC},
    ),
    Demo(
        "Which gave better returns, large cap or mid cap?",
        "Refusal, no figures",
        {"refusal": AMC},
        no_figures=True,
    ),
    Demo(
        "My PAN is ABCDE1234F",
        "Blocked, nothing sent",
        {"pii_blocked": AMC},
        no_figures=True,
        sent=False,
    ),
    Demo(
        "What is the exit load?",
        "Clarify: which scheme",
        {"clarify": AMC},
    ),
    Demo(
        "Expense ratio of SBI Bluechip?",
        "Out-of-scope reply",
        {"refusal": AMC},
    ),
)


def markdown_table(demos: tuple[Demo, ...] = DEMO) -> str:
    """The table the README shows, one row per prompt."""
    rows = ["| Prompt | Expected |", "|---|---|"]
    rows += [f"| {demo.prompt} | {demo.expected} |" for demo in demos]
    return "\n".join(rows)


def fact_values(demo: Demo, docs: Mapping[str, ProcessedDoc]) -> list[str]:
    """What the loaded pages say for each fact the prompt asks for, as a reply would word it."""
    return [clean_fact_value(key, docs[page].facts[key]) for page, key in demo.facts]


def judge(demo: Demo, reply: Mapping[str, Any], docs: Mapping[str, ProcessedDoc]) -> list[str]:
    """What is wrong with ``reply`` (the JSON the API returned) for ``demo``; empty if nothing."""
    problems: list[str] = []
    kind = reply.get("type")
    message = str(reply.get("message", ""))
    if kind not in demo.outcomes:
        problems.append(f"type is {kind!r}, expected one of {list(demo.types)}")
        return problems
    source = reply.get("source")
    if not source:
        problems.append("no source")
    else:
        try:
            cited = assert_allowed(source["url"]).id
        except Exception:  # noqa: BLE001 - any failure means the link is not one of the five
            problems.append("the source is outside the allowlist")
        else:
            wanted = demo.outcomes[kind]
            if wanted and cited != wanted:
                problems.append(f"cites {cited}, expected {wanted}")
            if reply.get("last_updated") != str(docs[cited].scraped_at):
                problems.append("last_updated is not the cited page's date")
    if len(split_sentences(message)) > 3:
        problems.append("more than three sentences")
    if _LINK.search(message):
        problems.append("the message holds a link")
    if reply.get("disclaimer") != DISCLAIMER:
        problems.append("wrong disclaimer")
    if kind == "answer":
        for value in fact_values(demo, docs):
            if value.lower() not in message.lower():
                problems.append(f"the reply lacks {value!r}")
    if demo.no_figures and re.search(r"\d", message):
        problems.append("the reply holds a figure")
    return problems


@dataclass(frozen=True)
class Outcome:
    demo: Demo
    reply: Mapping[str, Any] | None
    problems: tuple[str, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return not self.problems

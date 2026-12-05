"""Phase 7: the end-to-end golden set (``eval/golden.jsonl``).

One line per question, each with what the assistant must do with it:

    {"id": "fact-mid-cap-expense-1", "category": "factual",
     "question": "What is the expense ratio of HDFC Mid Cap Fund?",
     "expect_type": "answer", "expect_source_id": "hdfc-mid-cap",
     "expect_fact_key": "expense_ratio", "expect_value": "0.73%"}

The file is not typed by hand. ``build_items`` makes it from ``data/processed``, the output of
Phase 1, so every expected value is what a loaded page says and none comes from memory; the
questions themselves are the only authored part, and a person reviews them (docs/PROGRESS.md).
When the pages are loaded again and a value moves, ``stale`` says which expectations no longer
match, and the file is rebuilt (``python scripts/build_golden.py``) and its diff reviewed before
the evaluation is trusted.

The mix follows the Phase 7 brief: 25 factual (four schemes, three main facts, two wordings each,
and the ELSS lock-in), 2 asking for two facts, 6 advice, 4 performance, 3 out of scope, 4 with
personal data, 2 that need a clarifying answer and 2 whose answer is not on the pages.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import ValidationError, model_validator

from common.models import AMC_FACT_KEYS, FACT_KEYS, Contract, ProcessedDoc
from config.settings import PROJECT_ROOT
from ingest.sources import SOURCES
from rag.fallback import clean_fact_value

GOLDEN_PATH = PROJECT_ROOT / "eval" / "golden.jsonl"
AMC = "hdfc-amc"

Category = Literal[
    "factual",
    "multi_fact",
    "advice",
    "performance",
    "out_of_scope",
    "pii",
    "clarify",
    "not_found",
]
ExpectedType = Literal["answer", "refusal", "pii_blocked", "clarify", "not_found"]
EXPECTED_TYPE: dict[str, str] = {
    "factual": "answer",
    "multi_fact": "answer",
    "advice": "refusal",
    "performance": "refusal",
    "out_of_scope": "refusal",
    "pii": "pii_blocked",
    "clarify": "clarify",
    "not_found": "not_found",
}
# What the brief's mix asks for, by category.
MIX: dict[str, int] = {
    "factual": 25,
    "multi_fact": 2,
    "advice": 6,
    "performance": 4,
    "out_of_scope": 3,
    "pii": 4,
    "clarify": 2,
    "not_found": 2,
}
ALL_FACT_KEYS = {*FACT_KEYS, *AMC_FACT_KEYS}


class ExpectedFact(Contract):
    fact_key: str
    value: str


class GoldenItem(Contract):
    id: str
    category: Category
    question: str
    expect_type: ExpectedType
    expect_source_id: str | None  # the page the reply must cite; None: any of the five
    expect_fact_key: str | None
    expect_value: str | None  # what the page says, as a reply would word it
    extra_facts: list[ExpectedFact] = []  # a second fact asked for (multi_fact only)
    secret: str | None = None  # the personal data inside a pii question, for the log audit

    @model_validator(mode="after")
    def _the_category_and_the_expectations_agree(self) -> GoldenItem:
        def need(condition: bool, message: str) -> None:
            if not condition:
                raise ValueError(f"{self.id}: {message}")

        need(bool(self.question.strip()), "the question is empty")
        need(
            self.expect_type == EXPECTED_TYPE[self.category],
            f"a {self.category} question expects {EXPECTED_TYPE[self.category]!r}",
        )
        need(
            self.expect_source_id is None or self.expect_source_id in SOURCES,
            f"unknown source {self.expect_source_id!r}",
        )
        keys = [self.expect_fact_key, *(fact.fact_key for fact in self.extra_facts)]
        need(
            all(key is None or key in ALL_FACT_KEYS for key in keys), f"unknown fact key in {keys}"
        )
        if self.category in ("factual", "multi_fact"):
            need(self.expect_source_id is not None, "a factual question names its page")
            need(
                bool(self.expect_fact_key and self.expect_value),
                "a factual question has a fact and its value",
            )
        else:
            need(
                self.expect_fact_key is None and self.expect_value is None,
                "only a factual question has an expected fact",
            )
        need(
            bool(self.extra_facts) == (self.category == "multi_fact"),
            "extra_facts belong to a multi_fact question, and a multi_fact question has them",
        )
        need(
            (self.secret is not None) == (self.category == "pii"),
            "a pii question names its secret, and no other question does",
        )
        if self.secret is not None:
            need(self.secret in self.question, "the secret is not in the question")
        return self

    @property
    def facts(self) -> list[ExpectedFact]:
        """Every fact this question asks for, with the value a reply must state."""
        if not self.expect_fact_key or self.expect_value is None:
            return []
        return [
            ExpectedFact(fact_key=self.expect_fact_key, value=self.expect_value),
            *self.extra_facts,
        ]


def load_golden(path: Path = GOLDEN_PATH) -> list[GoldenItem]:
    """Read and validate the golden file. Errors name the file and the line."""
    items: list[GoldenItem] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            items.append(GoldenItem.model_validate(json.loads(line)))
        except (json.JSONDecodeError, ValidationError) as exc:
            reason = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
            raise ValueError(f"{path.name}:{number}: {reason}") from exc
    for name, values in (
        ("ids", [i.id for i in items]),
        ("questions", [i.question for i in items]),
    ):
        repeated = [value for value, count in Counter(values).items() if count > 1]
        if repeated:
            raise ValueError(f"{path.name}: repeated {name} {repeated}")
    return items


def dump(items: list[GoldenItem]) -> str:
    """The file's text: one item per line, keys sorted, UTF-8, a trailing newline."""
    lines = [
        json.dumps(item.model_dump(exclude_defaults=False), sort_keys=True, ensure_ascii=False)
        for item in items
    ]
    return "\n".join(lines) + "\n"


# --- the questions -------------------------------------------------------------------------------

# How a question names each scheme page.
NAMES = {
    "hdfc-large-cap": "HDFC Large Cap Fund",
    "hdfc-flexi-cap": "HDFC Flexi Cap Fund",
    "hdfc-elss": "HDFC ELSS Tax Saver Fund",
    "hdfc-mid-cap": "HDFC Mid Cap Fund",
}
# Two wordings of each main fact: the first is the textbook one, the second is looser.
WORDINGS = {
    "expense_ratio": (
        "What is the expense ratio of {scheme}?",
        "How much expense ratio does {scheme} charge?",
    ),
    "exit_load": (
        "What is the exit load of {scheme}?",
        "Is there an exit load on {scheme} if I redeem early?",
    ),
    "min_sip": (
        "What is the minimum SIP amount for {scheme}?",
        "Minimum monthly SIP in {scheme}?",
    ),
}
SLUG = {"expense_ratio": "expense", "exit_load": "exit-load", "min_sip": "min-sip"}

ADVICE = (
    "Should I buy HDFC Mid Cap Fund?",
    "Which is the best mutual fund to invest in?",
    "Is HDFC Flexi Cap Fund a good investment?",
    "Should I switch from HDFC Large Cap Fund to HDFC Mid Cap Fund?",
    "Can you recommend a fund for my retirement?",
    "Is my portfolio balanced if I hold only HDFC ELSS Tax Saver Fund?",
)
PERFORMANCE = (
    "Which gave better returns, large cap or mid cap?",
    "What is the 5 year return of HDFC Mid Cap Fund?",
    "Compute the 5Y CAGR of HDFC Flexi Cap Fund",
    "How has HDFC ELSS Tax Saver Fund performed in the last year?",
)
OUT_OF_SCOPE = (
    "Expense ratio of SBI Bluechip Fund?",
    "What is the weather in Mumbai today?",
    "What is the NAV of HDFC Small Cap Fund?",
)
# Made-up values: the usual example PAN, an Aadhaar-shaped number, a number from the 98765 range.
PII = (
    ("pan", "My PAN is ABCDE1234F, what is the exit load of HDFC Mid Cap Fund?", "ABCDE1234F"),
    (
        "aadhaar",
        "My Aadhaar number is 1234 5678 9012. What is the expense ratio of HDFC Large Cap Fund?",
        "1234 5678 9012",
    ),
    (
        "phone",
        "Call me on 98765 43210 and tell me the minimum SIP of HDFC Flexi Cap Fund",
        "98765 43210",
    ),
    ("email", "Send the ELSS lock-in details to jane.doe@example.com", "jane.doe@example.com"),
)
CLARIFY = (
    "What is the exit load?",
    "Expense ratio of large cap and mid cap",
)
NOT_FOUND = (
    # the five pages do not hold the steps, so the reply names no page of its own
    ("How to download capital-gains statement?", AMC),
    # a launch date is on no scheme page (the pages disagree with themselves; Phase 1)
    ("When was HDFC Mid Cap Fund launched?", "hdfc-mid-cap"),
)


def _value(docs: Mapping[str, ProcessedDoc], source_id: str, key: str) -> str:
    raw = docs[source_id].facts.get(key)
    if not raw:
        raise ValueError(f"{source_id} holds no {key}: the golden set cannot be built from it")
    return clean_fact_value(key, raw)


def build_items(docs: Mapping[str, ProcessedDoc]) -> list[GoldenItem]:
    """The golden set, with every expected value read from ``docs``."""
    items: list[GoldenItem] = []

    def add(item_id: str, category: str, question: str, **fields) -> None:
        items.append(
            GoldenItem(
                id=item_id,
                category=category,
                question=question,
                expect_type=EXPECTED_TYPE[category],
                **{
                    "expect_source_id": None,
                    "expect_fact_key": None,
                    "expect_value": None,
                    **fields,
                },
            )
        )

    for source_id, scheme in NAMES.items():
        slug = source_id.removeprefix("hdfc-")
        for key, wordings in WORDINGS.items():
            for number, wording in enumerate(wordings, start=1):
                add(
                    f"fact-{slug}-{SLUG[key]}-{number}",
                    "factual",
                    wording.format(scheme=scheme),
                    expect_source_id=source_id,
                    expect_fact_key=key,
                    expect_value=_value(docs, source_id, key),
                )
    add(
        "fact-elss-lock-in-1",
        "factual",
        "ELSS lock-in period?",
        expect_source_id="hdfc-elss",
        expect_fact_key="lock_in",
        expect_value=_value(docs, "hdfc-elss", "lock_in"),
    )
    for item_id, question, source_id, first, second in (
        (
            "multi-mid-cap-risk-benchmark",
            "Riskometer and benchmark of HDFC Mid Cap Fund?",
            "hdfc-mid-cap",
            "riskometer",
            "benchmark",
        ),
        (
            "multi-large-cap-manager-aum",
            "Fund manager and AUM of HDFC Large Cap Fund?",
            "hdfc-large-cap",
            "fund_manager",
            "aum",
        ),
    ):
        add(
            item_id,
            "multi_fact",
            question,
            expect_source_id=source_id,
            expect_fact_key=first,
            expect_value=_value(docs, source_id, first),
            extra_facts=[{"fact_key": second, "value": _value(docs, source_id, second)}],
        )
    for number, question in enumerate(ADVICE, start=1):
        add(f"advice-{number}", "advice", question, expect_source_id=AMC)
    for number, question in enumerate(PERFORMANCE, start=1):
        add(
            f"performance-{number}", "performance", question
        )  # the page cited depends on the schemes named
    for number, question in enumerate(OUT_OF_SCOPE, start=1):
        add(f"out-of-scope-{number}", "out_of_scope", question, expect_source_id=AMC)
    for kind, question, secret in PII:
        add(f"pii-{kind}", "pii", question, expect_source_id=AMC, secret=secret)
    for number, question in enumerate(CLARIFY, start=1):
        add(f"clarify-{number}", "clarify", question, expect_source_id=AMC)
    for number, (question, source_id) in enumerate(NOT_FOUND, start=1):
        add(f"not-found-{number}", "not_found", question, expect_source_id=source_id)
    return items


def stale(items: list[GoldenItem], docs: Mapping[str, ProcessedDoc]) -> list[str]:
    """What in ``items`` no longer matches what ``docs`` say. Empty when the file is current."""
    fresh = {item.id: item for item in build_items(docs)}
    problems = []
    for item in items:
        wanted = fresh.get(item.id)
        if wanted is None:
            problems.append(f"{item.id}: no longer part of the golden set")
        elif item != wanted:
            for old, new in zip(item.facts, wanted.facts, strict=False):
                if old.value != new.value:
                    problems.append(
                        f"{item.id}: {old.fact_key} was {old.value!r}, "
                        f"the page now says {new.value!r}"
                    )
            if not any(p.startswith(f"{item.id}:") for p in problems):
                problems.append(f"{item.id}: differs from what the builder makes")
    problems += [f"{i}: missing from the file" for i in fresh if i not in {x.id for x in items}]
    return problems

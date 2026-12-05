"""Phase 4: score retrieval against the hand-written golden set (``eval/retrieval_golden.jsonl``).

Each line is one question and what should happen to it:

    {"id": "fact-mid-expense", "category": "fact", "query": "What is the expense ratio of ...?",
     "expect_source_id": "hdfc-mid-cap", "expect_fact_key": "expense_ratio",
     "expect_confident": true}

``category`` says what kind of question it is, and so which checks apply (see ``GoldenItem``).
Questions hold no figures, only wording and the page and fact chunk that should come back.

``evaluate`` runs ``prepare`` and then ``retrieve`` on each one, the way the pipeline will (a
question that needs a clarifying answer first is not retrieved), and ``summarize`` turns the
outcomes into the numbers the Phase 4 gate is written in.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pydantic import ValidationError, model_validator

from common.models import (
    AMC_FACT_KEYS,
    FACT_KEYS,
    ClarifyReason,
    Contract,
    QueryPrep,
    RetrievalResult,
)
from config.settings import PROJECT_ROOT
from ingest.sources import SOURCES
from rag.query_prep import AMC_ID, prepare

GOLDEN_PATH = PROJECT_ROOT / "eval" / "retrieval_golden.jsonl"
MIN_GOLDEN_ITEMS = 30

Category = Literal[
    "fact",  # a fact on a scheme page: the page and the fact chunk must come back
    "amc",  # a fact on the AMC page
    "faq",  # answered by section chunks: the page must come back
    "definitional",  # what a term means: the glossary entry must come back first
    "clarify",  # cannot be answered without asking which scheme
    "missing_fact",  # a fact the pages do not hold: reported as missing, citing the page
    "unrelated",  # nothing to do with the funds: the threshold must reject it
    "hard_negative",  # in scope by wording but not answerable (other fund house, advice, ...):
    # retrieval alone cannot reject these, so they are reported and never gated
]
POSITIVE = ("fact", "amc", "faq", "definitional")  # questions that should be answered
SCHEME_SOURCES = tuple(s.id for s in SOURCES.values() if s.page_type == "scheme")
ALL_FACT_KEYS = {*FACT_KEYS, *AMC_FACT_KEYS}

# The exit gate (docs/implementation/phase-4-retrieval.md section 7), plus checks that are
# deterministic given the index and so must hold for every question.
TARGETS: dict[str, float] = {
    "source hit@1": 0.95,
    "fact chunk in top 3": 0.90,
    "unrelated rejected": 0.90,
    "answerable questions confident": 0.95,
    "clarify decisions": 1.0,
    "missing facts reported": 1.0,
    "glossary entry first": 1.0,
    "faq section in top 3": 0.85,
}


class GoldenItem(Contract):
    id: str
    category: Category
    query: str
    expect_source_id: str | None
    expect_fact_key: str | None
    expect_confident: bool
    expect_other_facts: list[str] = []
    expect_clarify: ClarifyReason | None = None
    expect_missing: list[str] = []
    expect_section: str | None = None

    @model_validator(mode="after")
    def _the_category_and_the_expectations_agree(self) -> GoldenItem:
        def need(condition: bool, message: str) -> None:
            if not condition:
                raise ValueError(f"{self.id}: {message}")

        category = self.category
        if self.expect_source_id is not None:
            need(self.expect_source_id in SOURCES, f"unknown source {self.expect_source_id!r}")
        for key in [self.expect_fact_key, *self.expect_other_facts, *self.expect_missing]:
            need(key is None or key in ALL_FACT_KEYS, f"unknown fact key {key!r}")
        need(
            self.expect_clarify is None or category == "clarify",
            "expect_clarify belongs to a clarify question",
        )
        need(
            not self.expect_missing or category == "missing_fact",
            "expect_missing belongs to a missing_fact question",
        )
        need(
            self.expect_section is None or category in ("definitional", "faq"),
            "expect_section belongs to a definitional or faq question",
        )
        need(
            not self.expect_other_facts or (category in ("fact", "amc") and self.expect_fact_key),
            "expect_other_facts needs a fact question with an expect_fact_key",
        )
        if category == "fact":
            need(self.expect_source_id in SCHEME_SOURCES, "a fact question names a scheme page")
            need(self.expect_fact_key in FACT_KEYS, "a fact question names a scheme fact")
        if category == "amc":
            need(self.expect_source_id == AMC_ID, "an amc question names the AMC page")
            need(self.expect_fact_key in AMC_FACT_KEYS, "an amc question names an AMC fact")
        if category == "faq":
            need(self.expect_source_id is not None, "a faq question names its page")
            need(self.expect_fact_key is None, "a faq question has no single fact")
        if category == "definitional":
            need(
                self.expect_section is not None, "a definitional question names its glossary entry"
            )
            need(self.expect_source_id is None, "a glossary entry may come from any page")
        if category == "clarify":
            need(self.expect_clarify is not None, "a clarify question says which clarification")
        if category == "missing_fact":
            need(self.expect_source_id in SOURCES, "a missing_fact question names the page to cite")
            need(bool(self.expect_missing), "a missing_fact question names the missing facts")
        if category == "unrelated":
            need(self.expect_source_id is None, "an unrelated question has no page")
        if category in POSITIVE:
            need(self.expect_confident, f"a {category} question must be answerable")
        else:
            need(not self.expect_confident, f"a {category} question must not be confident")
        return self


def load_golden(path: Path = GOLDEN_PATH) -> list[GoldenItem]:
    """Read and validate the golden file. Errors name the file and line."""
    items: list[GoldenItem] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            items.append(GoldenItem.model_validate(json.loads(line)))
        except (json.JSONDecodeError, ValidationError) as exc:
            reason = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
            raise ValueError(f"{path.name}:{number}: {reason}") from exc
    repeated = [i for i, count in Counter(item.id for item in items).items() if count > 1]
    if repeated:
        raise ValueError(f"{path.name}: repeated ids {repeated}")
    if len(items) < MIN_GOLDEN_ITEMS:
        raise ValueError(
            f"{path.name}: {len(items)} questions, expected at least {MIN_GOLDEN_ITEMS}"
        )
    return items


# --- running it ---------------------------------------------------------------------------


class Searcher(Protocol):
    def retrieve(self, prep: QueryPrep) -> RetrievalResult: ...


@dataclass(frozen=True)
class Outcome:
    item: GoldenItem
    prep: QueryPrep
    result: RetrievalResult | None  # None: the question needs a clarifying answer, not a search
    checks: dict[str, bool]

    @property
    def passed(self) -> bool:
        return all(self.checks.values())

    @property
    def top_score(self) -> float | None:
        return self.result.top_score if self.result and self.result.chunks else None


def _check(item: GoldenItem, prep: QueryPrep, result: RetrievalResult | None) -> dict[str, bool]:
    checks = {"clarify": prep.clarify == item.expect_clarify}
    if item.category == "clarify":
        return checks  # such a question is not searched, so there is nothing more to check
    if result is None:
        return {**checks, "searched": False}  # it was sent for clarifying but should be answered
    checks["confident"] = result.confident == item.expect_confident
    if item.expect_source_id:
        page = result.chunks[0].chunk.metadata.source_id if result.chunks else result.source_id
        checks["source"] = page == item.expect_source_id
    if item.expect_fact_key:
        top3 = {hit.chunk.chunk_id for hit in result.chunks[:3]}
        wanted = [item.expect_fact_key, *item.expect_other_facts]
        checks["fact_top3"] = all(f"{item.expect_source_id}:fact:{key}" in top3 for key in wanted)
    if item.category == "missing_fact":
        checks["missing"] = result.missing_facts == item.expect_missing
    if item.expect_section:
        titles = [hit.chunk.metadata.section.lower() for hit in result.chunks]
        wanted = item.expect_section.lower()
        if item.category == "definitional":  # the glossary entry asked about leads, by design
            checks["section"] = bool(titles) and titles[0].startswith(wanted)
        else:  # a section answer must be among the first three chunks the model will read
            checks["section_top3"] = any(title.startswith(wanted) for title in titles[:3])
    return checks


def evaluate(
    items: list[GoldenItem], retriever: Searcher, *, embed: str = "expanded"
) -> list[Outcome]:
    """Run every question the way the pipeline will.

    ``embed`` picks the text that is embedded, to compare ways of preparing a question:
    ``expanded`` (what the pipeline uses), ``normalized`` (the question with no page name or
    labels added) or ``raw`` (exactly as typed).
    """
    if embed not in ("expanded", "normalized", "raw"):
        raise ValueError(f"embed must be expanded, normalized or raw, not {embed!r}")
    outcomes = []
    for item in items:
        prep = prepare(item.query)
        if embed == "normalized":
            prep = prep.model_copy(update={"expanded": prep.normalized})
        elif embed == "raw":
            prep = prep.model_copy(update={"expanded": item.query})
        result = None if prep.clarify else retriever.retrieve(prep)
        outcomes.append(Outcome(item, prep, result, _check(item, prep, result)))
    return outcomes


# --- the numbers --------------------------------------------------------------------------


@dataclass(frozen=True)
class Metric:
    name: str
    passed: int
    total: int
    target: float | None

    @property
    def rate(self) -> float:
        return self.passed / self.total if self.total else 1.0

    @property
    def met(self) -> bool:
        return self.target is None or self.rate >= self.target


def _metric(name: str, outcomes: list[Outcome], check: str, categories: tuple[str, ...]) -> Metric:
    chosen = [o for o in outcomes if o.item.category in categories and check in o.checks]
    return Metric(name, sum(o.checks[check] for o in chosen), len(chosen), TARGETS.get(name))


def summarize(outcomes: list[Outcome]) -> list[Metric]:
    gated = tuple(c for c in Category.__args__ if c != "hard_negative")
    missing = [o for o in outcomes if o.item.category == "missing_fact"]
    return [
        _metric("source hit@1", outcomes, "source", ("fact", "amc", "faq")),
        _metric("fact chunk in top 3", outcomes, "fact_top3", ("fact", "amc")),
        _metric("unrelated rejected", outcomes, "confident", ("unrelated",)),
        _metric("answerable questions confident", outcomes, "confident", POSITIVE),
        _metric("clarify decisions", outcomes, "clarify", gated),
        Metric(
            "missing facts reported",
            sum(o.passed for o in missing),
            len(missing),
            TARGETS["missing facts reported"],
        ),
        _metric("glossary entry first", outcomes, "section", ("definitional",)),
        _metric("faq section in top 3", outcomes, "section_top3", ("faq",)),
        _metric(
            "hard negatives rejected by the threshold alone",
            outcomes,
            "confident",
            ("hard_negative",),
        ),
    ]


def gate_failures(metrics: list[Metric]) -> list[str]:
    return [
        f"{m.name}: {m.passed}/{m.total} = {m.rate:.1%}, need {m.target:.0%}"
        for m in metrics
        if not m.met
    ]


# --- the report ---------------------------------------------------------------------------


def _describe(outcome: Outcome) -> str:
    item, prep, result = outcome.item, outcome.prep, outcome.result
    failed = ", ".join(name for name, ok in outcome.checks.items() if not ok) or "none"
    lines = [f"  - {item.id}: {item.query!r}", f"      failed: {failed}"]
    lines.append(
        f"      expected: source={item.expect_source_id} fact={item.expect_fact_key} "
        f"confident={item.expect_confident} clarify={item.expect_clarify} "
        f"missing={item.expect_missing or None} section={item.expect_section}"
    )
    if result is None:
        lines.append(f"      got: no search, clarify={prep.clarify}")
        return "\n".join(lines)
    lines.append(
        f"      got: source={result.source_id} confident={result.confident} "
        f"top={result.top_score:.3f} clarify={prep.clarify} missing={result.missing_facts or None}"
    )
    for hit in result.chunks[:3]:
        lines.append(f"        {hit.score:.3f}  {hit.chunk.chunk_id}")
    return "\n".join(lines)


def render(outcomes: list[Outcome], metrics: list[Metric] | None = None) -> str:
    metrics = summarize(outcomes) if metrics is None else metrics
    lines = ["category        questions  passed"]
    for category in Category.__args__:
        chosen = [o for o in outcomes if o.item.category == category]
        if not chosen:
            continue
        passed = "-" if category == "hard_negative" else sum(o.passed for o in chosen)
        note = "  (not gated)" if category == "hard_negative" else ""
        lines.append(f"{category:<14}  {len(chosen):>9}  {passed:>6}{note}")
    lines += ["", "metric                                              passed   rate  target"]
    for m in metrics:
        target = f"{m.target:.0%}" if m.target is not None else "-"
        mark = "" if m.met else "  <-- below target"
        lines.append(f"{m.name:<50}  {m.passed:>3}/{m.total:<3} {m.rate:>6.1%}  {target:>6}{mark}")
    failures = [o for o in outcomes if not o.passed and o.item.category != "hard_negative"]
    if failures:
        lines += ["", f"failing questions ({len(failures)}):", *map(_describe, failures)]
    hard = [o for o in outcomes if o.item.category == "hard_negative"]
    if hard:
        asked_first = [o for o in hard if o.result is None]
        answered = [o for o in hard if o.result is not None and o.result.confident]
        lines += [
            "",
            f"not gated, hard negatives ({len(hard)}): {len(asked_first)} are sent for clarifying "
            f"first, {len(answered)} would be answered from retrieval and need the Phase 5 router:",
            *[f"  - {o.item.query!r} (top {o.result.top_score:.3f})" for o in answered],
        ]
    return "\n".join(lines)

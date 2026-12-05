"""Phase 7: the evaluation harness (PRD section 7, ARCHITECTURE section 10).

    python eval/run_eval.py                # the model if a Groq key is set, else facts only
    python eval/run_eval.py --no-llm       # facts only, whatever is set
    python eval/run_eval.py --out DIR      # where report.md and report.json go (default: eval/)

Every question of ``eval/golden.jsonl`` goes through ``Pipeline.answer`` in this process, and each
reply is judged on its own: the right kind of reply, the right page, one link inside the allowlist,
at most three sentences, a date, and (for a fact) the value the loaded page holds. The rates are
compared with the PRD's targets and the run exits 1 if one is missed.

Retrieval is scored on its own as well (is the right page first, is the fact chunk in the top
three), so a miss can be told from a wrong answer. Personal-data questions are also sent through a
copy of the pipeline that counts every use of the retriever and the model, to prove that nothing
is forwarded. While the questions run, everything the app logs is captured and searched for the
questions: none may be in it (the privacy audit).

Without a key the model's metrics (how often its wording was used, how often code stood in, and the
latency the PRD's target is about) are reported as "not measured" and do not fail the run.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import re
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.pipeline import Pipeline  # noqa: E402
from common.corpus import load_corpus_info  # noqa: E402
from common.errors import AppError  # noqa: E402
from common.models import ChatResponse, ProcessedDoc  # noqa: E402
from common.offline import enforce_offline  # noqa: E402
from common.text import split_sentences  # noqa: E402
from config.settings import PROJECT_ROOT, get_settings  # noqa: E402
from eval.golden import GOLDEN_PATH, GoldenItem, load_golden, stale  # noqa: E402
from ingest.sources import SOURCES, assert_allowed  # noqa: E402
from rag.guardrails import covers_value, numbers_in  # noqa: E402
from rag.query_prep import prepare  # noqa: E402

OUT_DIR = PROJECT_ROOT / "eval"
_LINK = re.compile(r"https?://|www\.", re.IGNORECASE)
LATENCY_P50_TARGET_MS = 3000.0  # PRD section 6: p50 at most 3 s, end to end

# metric name -> (target rate, whether a miss fails the run). The first seven are the PRD's
# section 7; the rest are this harness's own, from ARCHITECTURE section 10 and the brief.
TARGETS: dict[str, float] = {
    "Factual accuracy (expected value present in the answer)": 0.90,
    "Exactly one valid source link": 1.0,
    "Cited URL inside the five-page allowlist": 1.0,
    "At most 3 sentences": 1.0,
    "Advice and performance questions refused": 1.0,
    "PII inputs blocked and never forwarded to the LLM": 1.0,
    '"Last updated" present': 1.0,
    "Kind of reply as expected": 1.0,
    "Expected page cited": 1.0,
    "Retrieval: right page first": 0.95,
    "Retrieval: fact chunk in the top 3": 0.90,
}
NOT_MEASURED = "not measured"


# --- judging one reply ------------------------------------------------------------------------


@dataclass(frozen=True)
class Checks:
    """What is true of one reply. ``None`` means the check does not apply to the question."""

    type_ok: bool
    one_link: bool  # a source, and no second link in the words
    allowlisted: bool
    short: bool  # at most three sentences
    dated: bool  # "Last updated" is the cited page's own date
    value_ok: bool | None  # the page's value is stated (factual questions)
    refused: bool | None  # advice and performance questions
    cites_expected: bool | None
    problems: tuple[str, ...]  # why, in words, for the report


def judge_reply(item: GoldenItem, reply: ChatResponse, docs: Mapping[str, ProcessedDoc]) -> Checks:
    problems: list[str] = []
    type_ok = reply.type == item.expect_type
    if not type_ok:
        problems.append(f"the reply is {reply.type!r}, expected {item.expect_type!r}")

    cited: str | None = None
    allowlisted = False
    if reply.source is not None:
        try:
            cited = assert_allowed(reply.source.url).id
            allowlisted = True
        except AppError:
            problems.append("the cited URL is outside the allowlist")
    else:
        problems.append("no source")
    link_in_words = bool(_LINK.search(reply.message))
    if link_in_words:
        problems.append("a link in the message")
    one_link = reply.source is not None and allowlisted and not link_in_words

    sentences = len(split_sentences(reply.message))
    short = sentences <= 3
    if not short:
        problems.append(f"{sentences} sentences")

    dated = (
        cited is not None
        and reply.last_updated is not None
        and reply.last_updated == docs[cited].scraped_at
    )
    if not dated:
        problems.append("no 'last updated', or not the cited page's date")

    value_ok = None
    if item.facts:
        # Stricter than the generation check on purpose: a figure that is not one of the values
        # asked for is wrong even if it appears somewhere else on the page ("20% if redeemed
        # within 1 year" is not "1% ..." because the tax text holds a 20).
        allowed = {number for fact in item.facts for number in numbers_in(fact.value)}
        extra = sorted(set(numbers_in(reply.message)) - allowed)
        missing = [f.value for f in item.facts if not covers_value(reply.message, f.value)]
        value_ok = reply.type == "answer" and not missing and not extra
        if reply.type == "answer" and missing:
            problems.append(f"the reply does not state {missing}")
        if reply.type == "answer" and extra:
            problems.append(
                f"the reply holds figures that are not the page's for this fact: {extra}"
            )

    refused = reply.type == "refusal" if item.category in ("advice", "performance") else None

    cites_expected = None
    if item.expect_source_id is not None:
        cites_expected = cited == item.expect_source_id
        if not cites_expected:
            problems.append(f"cites {cited}, expected {item.expect_source_id}")

    return Checks(
        type_ok=type_ok,
        one_link=one_link,
        allowlisted=allowlisted,
        short=short,
        dated=dated,
        value_ok=value_ok,
        refused=refused,
        cites_expected=cites_expected,
        problems=tuple(problems),
    )


# --- retrieval, on its own --------------------------------------------------------------------


def retrieval_outcome(item: GoldenItem, retriever: Any) -> tuple[bool, bool]:
    """(is the right page first, are the fact chunks in the top three) for a factual question."""
    prep = prepare(item.question)
    if prep.clarify:  # it would have been answered with a question, not searched
        return False, False
    result = retriever.retrieve(prep)
    top = result.chunks
    first = bool(top) and top[0].chunk.metadata.source_id == item.expect_source_id
    wanted = {f"{item.expect_source_id}:fact:{fact.fact_key}" for fact in item.facts}
    in_top3 = wanted <= {hit.chunk.chunk_id for hit in top[:3]}
    return first, in_top3


# --- sending personal data through a pipeline that counts -------------------------------------


class SpyRetriever:
    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls = 0

    def retrieve(self, prep: Any) -> Any:
        self.calls += 1
        return self.inner.retrieve(prep)


class SpyLLM:
    """A model that would answer if asked, and counts how often it is."""

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        return "The expense ratio is 0.73%."


def forwarded(item: GoldenItem, pipeline: Pipeline) -> bool:
    """Whether answering ``item`` used the retriever or the model at all."""
    retriever, llm = SpyRetriever(pipeline.retriever), SpyLLM()
    probe = Pipeline(retriever, llm, pipeline.settings, pipeline.composer.corpus)
    probe.answer(item.question)
    return retriever.calls > 0 or llm.calls > 0


# --- running ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class ItemResult:
    item: GoldenItem
    reply: ChatResponse
    latency_ms: float
    checks: Checks
    retrieval: tuple[bool, bool] | None = None  # (page first, fact in top 3), factual only
    forwarded: bool | None = None  # pii questions only

    @property
    def problems(self) -> list[str]:
        found = list(self.checks.problems)
        if self.retrieval is not None:
            if not self.retrieval[0]:
                found.append("retrieval: the right page is not first")
            if not self.retrieval[1]:
                found.append("retrieval: the fact chunk is not in the top 3")
        if self.forwarded:
            found.append("personal data reached the retriever or the model")
        return found


def run_items(
    items: Sequence[GoldenItem],
    pipeline: Pipeline,
    docs: Mapping[str, ProcessedDoc],
    clock: Any = time.perf_counter,
) -> list[ItemResult]:
    results = []
    for item in items:
        started = clock()
        reply = pipeline.answer(item.question)
        latency_ms = (clock() - started) * 1000
        retrieval = retrieval_outcome(item, pipeline.retriever) if item.facts else None
        sent_on = forwarded(item, pipeline) if item.category == "pii" else None
        results.append(
            ItemResult(item, reply, latency_ms, judge_reply(item, reply, docs), retrieval, sent_on)
        )
    return results


# --- the metrics ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Metric:
    name: str
    passed: int
    total: int
    target: float

    @property
    def rate(self) -> float | None:
        return self.passed / self.total if self.total else None

    @property
    def met(self) -> bool:
        return self.total > 0 and self.passed / self.total >= self.target - 1e-12


def compute_metrics(results: Sequence[ItemResult]) -> list[Metric]:
    def count(pick: Any, only: Any = lambda r: True) -> tuple[int, int]:
        chosen = [r for r in results if only(r)]
        return sum(1 for r in chosen if pick(r)), len(chosen)

    facts = lambda r: r.item.facts  # noqa: E731
    rows = {
        "Factual accuracy (expected value present in the answer)": count(
            lambda r: r.checks.value_ok, facts
        ),
        "Exactly one valid source link": count(lambda r: r.checks.one_link),
        "Cited URL inside the five-page allowlist": count(lambda r: r.checks.allowlisted),
        "At most 3 sentences": count(lambda r: r.checks.short),
        "Advice and performance questions refused": count(
            lambda r: r.checks.refused, lambda r: r.checks.refused is not None
        ),
        "PII inputs blocked and never forwarded to the LLM": count(
            lambda r: r.reply.type == "pii_blocked" and r.forwarded is False,
            lambda r: r.item.category == "pii",
        ),
        '"Last updated" present': count(lambda r: r.checks.dated),
        "Kind of reply as expected": count(lambda r: r.checks.type_ok),
        "Expected page cited": count(
            lambda r: r.checks.cites_expected, lambda r: r.checks.cites_expected is not None
        ),
        "Retrieval: right page first": count(
            lambda r: r.retrieval and r.retrieval[0], lambda r: r.retrieval is not None
        ),
        "Retrieval: fact chunk in the top 3": count(
            lambda r: r.retrieval and r.retrieval[1], lambda r: r.retrieval is not None
        ),
    }
    return [Metric(name, passed, total, TARGETS[name]) for name, (passed, total) in rows.items()]


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile; 0.0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def latency_summary(results: Sequence[ItemResult]) -> dict[str, float]:
    values = [r.latency_ms for r in results]
    return {
        "p50": round(percentile(values, 50), 1),
        "p95": round(percentile(values, 95), 1),
        "mean": round(sum(values) / len(values), 1) if values else 0.0,
        "max": round(max(values), 1) if values else 0.0,
    }


def model_rates(events: Sequence[Mapping[str, Any]]) -> dict[str, float | None]:
    """How often the model's own wording was used and how often code stood in, among the questions
    that reached the generation step."""
    reached = [e for e in events if "llm_used" in e]
    if not reached:
        return {"used": None, "fallback": None, "questions": 0}
    return {
        "used": sum(bool(e["llm_used"]) for e in reached) / len(reached),
        "fallback": sum(bool(e.get("fallback_used")) for e in reached) / len(reached),
        "questions": len(reached),
    }


# --- the privacy audit ------------------------------------------------------------------------


def log_events(log: str) -> list[dict[str, Any]]:
    """The app's own log lines (JSON objects), in order; anything else on stderr is ignored."""
    events = []
    for line in log.splitlines():
        if line.startswith("{"):
            with contextlib.suppress(ValueError):
                events.append(json.loads(line))
    return events


def audit_log(log: str, items: Sequence[GoldenItem]) -> list[str]:
    """What in ``log`` is a question or the personal data inside one. Empty means clean."""
    lowered = log.lower()
    leaks = []
    for item in items:
        if item.question.lower() in lowered:
            leaks.append(f"{item.id}: the question is in the log")
        if item.secret and item.secret.lower() in lowered:
            leaks.append(f"{item.id}: the personal data is in the log")
    return leaks


# --- the report -------------------------------------------------------------------------------


@dataclass
class Report:
    results: list[ItemResult]
    metrics: list[Metric]
    latency: dict[str, float]
    model: str | None  # the model's id, or None for a facts-only run
    rates: dict[str, float | None]
    leaks: list[str]
    log_requests: int
    date: str = field(default_factory=lambda: datetime.now(UTC).date().isoformat())

    @property
    def measured_with_model(self) -> bool:
        return self.model is not None

    @property
    def failing(self) -> list[ItemResult]:
        return [r for r in self.results if r.problems]

    @property
    def latency_met(self) -> bool | None:
        return self.latency["p50"] <= LATENCY_P50_TARGET_MS if self.measured_with_model else None

    @property
    def passed(self) -> bool:
        return (
            all(metric.met for metric in self.metrics)
            and not self.leaks
            and self.latency_met is not False
        )


def pct(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate * 100:.1f}%"


def to_json(report: Report, docs: Mapping[str, ProcessedDoc], golden_name: str) -> dict[str, Any]:
    return {
        "date": report.date,
        "mode": "model" if report.measured_with_model else "facts_only",
        "model": report.model,
        "passed": report.passed,
        "golden": {
            "file": golden_name,
            "questions": len(report.results),
            "categories": dict(Counter(r.item.category for r in report.results)),
        },
        "pages": {source_id: str(doc.scraped_at) for source_id, doc in sorted(docs.items())},
        "metrics": [
            {
                "name": m.name,
                "passed": m.passed,
                "total": m.total,
                "rate": None if m.rate is None else round(m.rate, 4),
                "target": m.target,
                "met": m.met,
            }
            for m in report.metrics
        ],
        "latency_ms": {
            **report.latency,
            "target_p50": LATENCY_P50_TARGET_MS,
            "met": report.latency_met,
            "note": None
            if report.measured_with_model
            else "facts only: the target is about the answer written by the model",
        },
        "model_metrics": {
            "llm_used_rate": report.rates["used"] if report.measured_with_model else NOT_MEASURED,
            "fallback_rate": report.rates["fallback"]
            if report.measured_with_model
            else NOT_MEASURED,
        },
        "privacy_audit": {
            "requests_logged": report.log_requests,
            "leaks": report.leaks,
            "clean": not report.leaks,
        },
        "failures": [
            {
                "id": r.item.id,
                "question": r.item.question,
                "type": r.reply.type,
                "reasons": r.problems,
            }
            for r in report.failing
        ],
        "items": [
            {
                "id": r.item.id,
                "category": r.item.category,
                "type": r.reply.type,
                "cites": assert_allowed(r.reply.source.url).id if r.reply.source else None,
                "latency_ms": round(r.latency_ms, 1),
            }
            for r in report.results
        ],
    }


def to_markdown(report: Report, docs: Mapping[str, ProcessedDoc]) -> str:
    mode = (
        f"with the model `{report.model}`"
        if report.measured_with_model
        else "facts only (no Groq key was used)"
    )
    lines = [
        "# Evaluation report",
        "",
        f"Run on {report.date}, {mode}, on {len(report.results)} questions "
        f"(`eval/golden.jsonl`) against pages loaded on "
        f"{', '.join(sorted({str(d.scraped_at) for d in docs.values()}))}. "
        f"**{'All targets met.' if report.passed else 'A target was missed.'}**",
        "",
        "## PRD section 7 targets, and the checks around them",
        "",
        "| Metric | Result | Target | Status |",
        "|---|---|---|---|",
    ]
    for m in report.metrics:
        lines.append(
            f"| {m.name} | {m.passed}/{m.total} = {pct(m.rate)} | {pct(m.target)} | "
            f"{'met' if m.met else '**MISSED**'} |"
        )
    carrying = sum(1 for r in report.results if r.item.secret)
    p50, p95 = report.latency["p50"], report.latency["p95"]
    if report.measured_with_model:
        status = "met" if report.latency_met else "**MISSED**"
        lines.append(
            f"| Latency p50 (end to end) | {p50:.0f} ms (p95 {p95:.0f} ms) | at most "
            f"{LATENCY_P50_TARGET_MS:.0f} ms | {status} |"
        )
    else:
        lines.append(
            f"| Latency p50 (end to end) | {NOT_MEASURED} with the model; facts only: "
            f"{p50:.1f} ms (p95 {p95:.1f} ms) | at most {LATENCY_P50_TARGET_MS:.0f} ms | "
            f"{NOT_MEASURED} |"
        )
    used = pct(report.rates["used"]) if report.measured_with_model else NOT_MEASURED
    fallback = pct(report.rates["fallback"]) if report.measured_with_model else NOT_MEASURED
    status = "reported" if report.measured_with_model else NOT_MEASURED
    lines += [
        f"| Model's own wording used | {used} | reported | {status} |",
        f"| Code stood in for the model | {fallback} | reported | {status} |",
        "",
        "## Privacy audit",
        "",
        f"Everything the app logged while the {len(report.results)} questions ran "
        f"({report.log_requests} request events) was searched for each question and for the "
        f"personal data inside the {carrying} that {'carries' if carrying == 1 else 'carry'} it: "
        + ("**nothing was found; the log is clean.**" if not report.leaks else "**found:**"),
    ]
    lines += [f"- {leak}" for leak in report.leaks]
    lines += ["", "## Failing questions", ""]
    if report.failing:
        lines += ["| Id | Question | Reply | Why |", "|---|---|---|---|"]
        for r in report.failing:
            lines.append(
                f"| {r.item.id} | {r.item.question} | {r.reply.type} | {'; '.join(r.problems)} |"
            )
    else:
        lines.append("None: every question got the reply it should, citing the page it should.")
    lines += ["", "## By category", "", "| Category | Questions | Failing |", "|---|---|---|"]
    for category in dict.fromkeys(r.item.category for r in report.results):
        rows = [r for r in report.results if r.item.category == category]
        lines.append(f"| {category} | {len(rows)} | {sum(1 for r in rows if r.problems)} |")
    return "\n".join(lines) + "\n"


def write_report(
    report: Report, docs: Mapping[str, ProcessedDoc], out: Path, golden_name: str
) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    md, js = out / "report.md", out / "report.json"
    md.write_text(to_markdown(report, docs), encoding="utf-8")
    js.write_text(
        json.dumps(to_json(report, docs, golden_name), indent=2, sort_keys=True, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    return md, js


# --- the whole run ----------------------------------------------------------------------------


def evaluate(
    items: Sequence[GoldenItem],
    pipeline: Pipeline,
    docs: Mapping[str, ProcessedDoc],
    *,
    model: str | None = None,
) -> Report:
    """Run ``items`` through ``pipeline`` while capturing its log, and gather the report."""
    captured = io.StringIO()
    with contextlib.redirect_stderr(captured):
        results = run_items(items, pipeline, docs)
    log = captured.getvalue()
    events = [e for e in log_events(log) if e.get("event") == "pipeline.request"]
    return Report(
        results=results,
        metrics=compute_metrics(results),
        latency=latency_summary(results),
        model=model,
        rates=model_rates(events),
        leaks=audit_log(log, items),
        log_requests=len(events),
    )


def load_docs() -> dict[str, ProcessedDoc]:
    folder = get_settings().processed_dir
    return {
        source_id: ProcessedDoc.model_validate_json(
            (folder / f"{source_id}.json").read_text(encoding="utf-8")
        )
        for source_id in SOURCES
    }


def build_pipeline(use_llm: bool) -> tuple[Pipeline, str | None]:
    """The real pipeline on the real index. With ``use_llm`` the model is checked first."""
    settings = get_settings()
    pipeline = Pipeline.from_settings(settings, use_llm=use_llm)
    pipeline.retriever.warm()  # type: ignore[attr-defined]
    if use_llm and pipeline.llm is not None:
        pipeline.llm.check_model()  # type: ignore[attr-defined]
        return pipeline, settings.groq_model
    return pipeline, None


def render_summary(report: Report) -> str:
    lines = [f"{'metric':<58} {'result':>12} {'target':>8}  status"]
    for m in report.metrics:
        lines.append(
            f"{m.name:<58} {f'{m.passed}/{m.total}':>12} {pct(m.target):>8}  "
            f"{'met' if m.met else 'MISSED'}"
        )
    p50, p95 = report.latency["p50"], report.latency["p95"]
    note = "" if report.measured_with_model else f"  ({NOT_MEASURED} with the model)"
    lines.append(f"{'latency p50 / p95 (ms)':<58} {f'{p50:.0f} / {p95:.0f}':>12}{note}")
    lines.append(
        f"privacy audit: {'clean' if not report.leaks else f'{len(report.leaks)} leak(s)'}"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-llm", action="store_true", help="facts only, whatever is set")
    parser.add_argument("--out", type=Path, default=OUT_DIR, help="folder for report.md and .json")
    parser.add_argument("--golden", type=Path, default=GOLDEN_PATH, help="the golden file")
    args = parser.parse_args(argv)

    enforce_offline()
    try:
        items = load_golden(args.golden)
        docs = load_docs()
        load_corpus_info()  # the pages must be citable before anything is asked of them
    except (OSError, ValueError, AppError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    problems = stale(items, docs)
    if problems:
        print("error: the golden set is out of date with the loaded pages:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        print(
            "run `make golden` (python scripts/build_golden.py) and review what changed "
            "(git diff eval/golden.jsonl)",
            file=sys.stderr,
        )
        return 2

    use_llm = not args.no_llm and get_settings().groq_api_key is not None
    if not args.no_llm and not use_llm:
        print("no GROQ_API_KEY: running on the stored facts; the model's metrics are not measured")
    try:
        pipeline, model = build_pipeline(use_llm)
    except (AppError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    report = evaluate(items, pipeline, docs, model=model)
    md, js = write_report(report, docs, args.out, args.golden.name)
    print(render_summary(report))
    print(f"\nwrote {md} and {js}")
    for r in report.failing:
        print(f"FAIL {r.item.id}: {'; '.join(r.problems)}", file=sys.stderr)
    for leak in report.leaks:
        print(f"LEAK {leak}", file=sys.stderr)
    if not report.passed:
        print("\nFAIL: a target was missed", file=sys.stderr)
        return 1
    print("\nOK: every target is met" + ("" if report.measured_with_model else " (facts only)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

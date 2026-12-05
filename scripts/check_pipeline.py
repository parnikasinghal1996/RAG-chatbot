"""Phase 5: the exit-gate checks, run through the real command line and the real data.

    python scripts/check_pipeline.py          # facts only, no model: what `make gate-5` runs
    python scripts/check_pipeline.py --live   # also let Groq write the answers (needs GROQ_API_KEY)

What it checks, as the Phase 5 brief's gate lists it:

- three questions about a scheme go through ``python -m app.pipeline`` and come back as answers
  with one source inside the allowlist, at most three sentences, and the figure from the page;
- advice, performance, other-fund-house, personal-data, clarify and not-found examples come back
  as the right type, each with one link;
- with the model failing, a fact question still gets the right answer (from the stored fact);
- nothing a user typed (nor the PAN inside the personal-data example) reaches the log.

Expected figures are read from ``data/processed`` (Phase 1's output), not from the index, so the
check does not depend on the thing it checks. Exits 1 if anything fails.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import pipeline as pipeline_module  # noqa: E402
from common.corpus import load_corpus_info  # noqa: E402
from common.errors import LLMUnavailable  # noqa: E402
from common.models import ChatResponse, ProcessedDoc  # noqa: E402
from common.text import split_sentences  # noqa: E402
from config.settings import Settings, get_settings  # noqa: E402
from ingest.sources import SOURCES, assert_allowed  # noqa: E402
from rag.fallback import clean_fact_value  # noqa: E402

MID, ELSS, FLEXI, LARGE, AMC = (
    "hdfc-mid-cap",
    "hdfc-elss",
    "hdfc-flexi-cap",
    "hdfc-large-cap",
    "hdfc-amc",
)


@dataclass(frozen=True)
class Check:
    name: str
    question: str
    expect_type: str
    expect_source: str | None = None  # source id the reply must cite, when it is fixed
    expect_in_message: tuple[str, ...] = ()  # figures that must appear (read from the loaded pages)
    no_digits_from_question: bool = False  # a personal-data block must not repeat what it saw
    secret: str | None = None  # something in the question that must never appear in the log


def stored_fact(docs: dict[str, ProcessedDoc], source_id: str, key: str) -> str:
    return clean_fact_value(key, docs[source_id].facts[key])


def build_checks(docs: dict[str, ProcessedDoc]) -> list[Check]:
    fact = lambda source, key: stored_fact(docs, source, key)  # noqa: E731
    return [
        # the three questions the brief names (and the PRD's example chips)
        Check(
            "expense ratio",
            "Expense ratio of HDFC Mid Cap Fund?",
            "answer",
            MID,
            (fact(MID, "expense_ratio"),),
        ),
        Check("ELSS lock-in", "ELSS lock-in period?", "answer", ELSS, (fact(ELSS, "lock_in"),)),
        Check(
            "minimum SIP",
            "Minimum SIP for HDFC Flexi Cap Fund?",
            "answer",
            FLEXI,
            (fact(FLEXI, "min_sip"),),
        ),
        # more kinds of answer
        Check(
            "two facts",
            "Riskometer and benchmark of HDFC Mid Cap Fund?",
            "answer",
            MID,
            (fact(MID, "riskometer"), fact(MID, "benchmark")),
        ),
        Check(
            "fund house fact",
            "Who is the CEO of HDFC Mutual Fund?",
            "answer",
            AMC,
            (fact(AMC, "ceo"),),
        ),
        Check(
            "fund house AUM",
            "What is the total AUM of HDFC Mutual Fund?",
            "answer",
            AMC,
            (fact(AMC, "aum"),),
        ),
        Check("glossary", "What is exit load?", "answer"),
        # refusals, each with one link
        Check("advice", "Should I buy HDFC Mid Cap Fund?", "refusal", AMC),
        Check("performance", "What is the 5 year return of HDFC Mid Cap Fund?", "refusal", MID),
        Check("other fund house", "Expense ratio of SBI Bluechip Fund", "refusal", AMC),
        Check("other topic", "What is the weather in Mumbai today?", "refusal", AMC),
        # personal data
        Check(
            "personal data",
            "My PAN is ABCDE1234F, what is the exit load?",
            "pii_blocked",
            AMC,
            no_digits_from_question=True,
            secret="ABCDE1234F",
        ),
        # clarifying and not found
        Check("no scheme named", "exit load?", "clarify", AMC),
        Check("two schemes named", "expense ratio of large cap and mid cap", "clarify", AMC),
        Check("fact not on the page", "When was HDFC Mid Cap Fund launched?", "not_found", MID),
    ]


@dataclass(frozen=True)
class Asked:
    reply: ChatResponse
    log: str  # everything written to stderr while the question was answered


@dataclass(frozen=True)
class Outcome:
    check: Check
    reply: ChatResponse | None
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


def judge(check: Check, reply: ChatResponse, scraped: dict[str, str], log: str = "") -> list[str]:
    problems: list[str] = []
    if reply.type != check.expect_type:
        problems.append(f"type is {reply.type!r}, expected {check.expect_type!r}")
    if reply.source is None:
        problems.append("no source")
    else:
        try:
            cited = assert_allowed(reply.source.url).id
        except Exception:  # noqa: BLE001
            problems.append("source is outside the allowlist")
        else:
            if check.expect_source and cited != check.expect_source:
                problems.append(f"cites {cited}, expected {check.expect_source}")
            if str(reply.last_updated) != scraped[cited]:
                problems.append("last_updated is not the cited page's date")
    if len(split_sentences(reply.message)) > 3:
        problems.append("more than three sentences")
    if re.search(r"https?://|www\.", reply.message):
        problems.append("the message contains a link")
    for figure in check.expect_in_message:
        if figure.lower() not in reply.message.lower():
            problems.append(f"the message lacks {figure!r}")
    if check.no_digits_from_question and re.search(r"\d", reply.message):
        problems.append("the message repeats digits")
    if reply.disclaimer != "Facts-only. No investment advice.":
        problems.append("wrong disclaimer")
    lowered = log.lower()
    if check.question.lower() in lowered or (check.secret and check.secret.lower() in lowered):
        problems.append("the log contains what the user typed")
    return problems


def ask_cli(question: str, *, no_llm: bool) -> Asked:
    """Run ``python -m app.pipeline`` in this process: its JSON reply, and what it logged."""
    out, log = io.StringIO(), io.StringIO()
    argv = ([] if not no_llm else ["--no-llm"]) + [question]
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(log):
        code = pipeline_module.main(argv)
    if code != 0 and not out.getvalue().strip():
        raise RuntimeError("the command failed before printing a reply")
    return Asked(ChatResponse.model_validate_json(out.getvalue()), log.getvalue())


class FailingLLM:
    def complete(self, system: str, user: str) -> str:
        raise LLMUnavailable("simulated outage")


def run_checks(
    docs: dict[str, ProcessedDoc],
    ask: Callable[[str], Asked],
    scraped: dict[str, str],
) -> list[Outcome]:
    outcomes = []
    for check in build_checks(docs):
        try:
            asked = ask(check.question)
            problems = tuple(judge(check, asked.reply, scraped, asked.log))
            outcomes.append(Outcome(check, asked.reply, problems))
        except Exception as exc:  # noqa: BLE001
            outcomes.append(Outcome(check, None, (f"raised {type(exc).__name__}",)))
    return outcomes


def fallback_check(docs: dict[str, ProcessedDoc], scraped: dict[str, str]) -> Outcome:
    """The model fails every time; a fact question must still be answered correctly."""
    settings = Settings(_env_file=None, chroma_path=get_settings().chroma_path)
    pipeline = pipeline_module.Pipeline(
        pipeline_module.Retriever(settings=settings),
        FailingLLM(),
        settings,
        load_corpus_info(),
    )
    check = Check(
        "model failing",
        "Expense ratio of HDFC Mid Cap Fund?",
        "answer",
        MID,
        (stored_fact(docs, MID, "expense_ratio"),),
    )
    log = io.StringIO()
    with contextlib.redirect_stderr(log):
        reply = pipeline.answer(check.question)
    return Outcome(check, reply, tuple(judge(check, reply, scraped, log.getvalue())))


def render(outcomes: list[Outcome]) -> str:
    lines = [f"{'check':<20} {'type':<12} {'cites':<16} result"]
    for o in outcomes:
        reply = o.reply
        cited = assert_allowed(reply.source.url).id if reply and reply.source else "-"
        kind = reply.type if reply else "-"
        verdict = "ok" if o.ok else "FAIL: " + "; ".join(o.problems)
        lines.append(f"{o.check.name:<20} {kind:<12} {cited:<16} {verdict}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true", help="let Groq write answers (needs a key)")
    args = parser.parse_args(argv)

    settings = get_settings()
    if args.live and settings.groq_api_key is None:
        print("error: --live needs GROQ_API_KEY", file=sys.stderr)
        return 1
    try:
        corpus = load_corpus_info()
        docs = {
            sid: ProcessedDoc.model_validate_json(
                (settings.processed_dir / f"{sid}.json").read_text(encoding="utf-8")
            )
            for sid in SOURCES
        }
    except Exception as exc:  # noqa: BLE001
        print(f"error: cannot read the loaded pages: {exc}", file=sys.stderr)
        return 1
    scraped = {sid: str(info.scraped_at) for sid, info in corpus.items()}

    outcomes = run_checks(docs, lambda q: ask_cli(q, no_llm=not args.live), scraped)
    outcomes.append(fallback_check(docs, scraped))
    print(render(outcomes))
    failed = [o for o in outcomes if not o.ok]
    if failed:
        print(f"\nFAIL: {len(failed)} of {len(outcomes)} checks failed", file=sys.stderr)
        return 1
    mode = "with the model" if args.live else "facts only"
    print(f"\nOK: all {len(outcomes)} checks passed ({mode})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

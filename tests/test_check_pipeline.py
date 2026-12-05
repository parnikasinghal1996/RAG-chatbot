"""Phase 5: the exit-gate script. Each way a reply can be wrong is shown to be caught."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date

import pytest

from common.corpus import load_corpus_info
from common.errors import IndexMismatch
from common.models import ChatResponse, ProcessedDoc, SourceRef
from config.settings import PROJECT_ROOT
from ingest.sources import SOURCES
from tests.fakes import make_corpus

_spec = importlib.util.spec_from_file_location(
    "check_pipeline_script", PROJECT_ROOT / "scripts" / "check_pipeline.py"
)
check = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = check
_spec.loader.exec_module(check)

MID, ELSS, AMC = "hdfc-mid-cap", "hdfc-elss", "hdfc-amc"
SCRAPED = {sid: "2026-12-04" for sid in SOURCES}


def docs() -> dict[str, ProcessedDoc]:
    return {
        sid: ProcessedDoc.model_validate_json(
            (PROJECT_ROOT / "data" / "processed" / f"{sid}.json").read_text(encoding="utf-8")
        )
        for sid in SOURCES
    }


def reply(
    kind: str = "answer",
    message: str = "The expense ratio is 0.73%.",
    source: str | None = MID,
    updated: date | None = date(2026, 12, 4),
    url: str | None = None,
    disclaimer: str = "Facts-only. No investment advice.",
) -> ChatResponse:
    ref = SourceRef(title="t", url=url or SOURCES[source].url) if source else None
    return ChatResponse(
        type=kind, message=message, source=ref, last_updated=updated, disclaimer=disclaimer
    )


CHECK = check.Check("c", "q", "answer", MID, ("0.73%",))


# --- judging one reply ---------------------------------------------------------------------


def test_a_correct_reply_has_no_problems():
    assert check.judge(CHECK, reply(), SCRAPED) == []


@pytest.mark.parametrize(
    ("bad", "expected"),
    [
        (reply(kind="refusal"), "type is 'refusal', expected 'answer'"),
        (reply(kind="error", source=None, updated=None), "no source"),
        (reply(url="https://example.com/a"), "source is outside the allowlist"),
        (reply(source=ELSS), "cites hdfc-elss, expected hdfc-mid-cap"),
        (reply(updated=date(2026, 1, 1)), "last_updated is not the cited page's date"),
        (
            reply(message="One is here. Two is here. Three is here. Four is here. 0.73%."),
            "more than three",
        ),
        (reply(message="The ratio is 0.73%. See https://groww.in/x"), "contains a link"),
        (reply(message="The ratio is 0.73%. See www.groww.in"), "contains a link"),
        (reply(message="The ratio is 9.99%."), "lacks '0.73%'"),
        (reply(disclaimer="No advice."), "wrong disclaimer"),
    ],
)
def test_each_way_a_reply_can_be_wrong_is_reported(bad: ChatResponse, expected: str):
    problems = check.judge(CHECK, bad, SCRAPED)
    assert any(expected in problem for problem in problems), problems


def test_figures_are_matched_ignoring_case():
    lenient = check.Check("c", "q", "answer", MID, ("Very High",))
    assert check.judge(lenient, reply(message="The rating is very high."), SCRAPED) == []


def test_a_personal_data_block_must_not_repeat_digits():
    block = check.Check("pii", "q", "pii_blocked", AMC, no_digits_from_question=True)
    assert check.judge(block, reply("pii_blocked", "Blocked.", AMC), SCRAPED) == []
    assert "repeats digits" in " ".join(
        check.judge(block, reply("pii_blocked", "Blocked 1234.", AMC), SCRAPED)
    )


# --- the checks themselves ----------------------------------------------------------------


def test_the_expected_figures_are_read_from_the_loaded_pages_not_from_the_index():
    changed = docs()
    changed[MID] = changed[MID].model_copy(
        update={"facts": {**changed[MID].facts, "expense_ratio": "7.77%"}}
    )
    checks = {c.name: c for c in check.build_checks(changed)}
    assert checks["expense ratio"].expect_in_message == ("7.77%",)
    real = {c.name: c for c in check.build_checks(docs())}
    assert real["expense ratio"].expect_in_message != ("7.77%",)


def test_the_gate_covers_every_kind_of_reply_the_brief_names():
    checks = check.build_checks(docs())
    kinds = {c.expect_type for c in checks}
    assert kinds == {"answer", "refusal", "pii_blocked", "clarify", "not_found"}
    names = {c.name for c in checks}
    assert {"expense ratio", "ELSS lock-in", "minimum SIP"} <= names  # the three scheme questions
    assert {
        "advice",
        "performance",
        "personal data",
        "other fund house",
        "no scheme named",
    } <= names
    assert sum(c.expect_type == "answer" and bool(c.expect_in_message) for c in checks) >= 5


def test_run_checks_passes_a_perfect_assistant_and_flags_one_that_raises_or_is_wrong():
    everything = check.build_checks(docs())

    def perfect(question: str) -> check.Asked:
        c = next(c for c in everything if c.question == question)
        source = c.expect_source or AMC
        message = " ".join(c.expect_in_message) or "Nothing to add."
        return check.Asked(reply(c.expect_type, message, source), log="{}")

    outcomes = check.run_checks(docs(), perfect, SCRAPED)
    assert len(outcomes) == len(everything) and all(o.ok for o in outcomes)

    def broken(question: str) -> check.Asked:
        if "ELSS" in question:
            raise RuntimeError("boom")
        return check.Asked(reply("answer", "wrong", MID), log="")

    results = check.run_checks(docs(), broken, SCRAPED)
    assert not any(
        o.ok for o in results if o.check.expect_type != "answer" or o.check.expect_in_message
    )
    boom = next(o for o in results if o.check.name == "ELSS lock-in")
    assert boom.reply is None and boom.problems == ("raised RuntimeError",)


def test_the_report_names_each_check_what_it_cites_and_why_one_failed():
    outcomes = check.run_checks(
        docs(), lambda q: check.Asked(reply("answer", "wrong", MID), ""), SCRAPED
    )
    text = check.render(outcomes[:2])
    assert "expense ratio" in text and "hdfc-mid-cap" in text and "FAIL: " in text
    assert check.render([check.Outcome(CHECK, reply(), ())]).splitlines()[1].endswith("ok")


# --- the command ----------------------------------------------------------------------------


def test_live_mode_needs_a_key(capsys, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(check, "get_settings", lambda: check.Settings(_env_file=None))
    assert check.main(["--live"]) == 1
    assert "--live needs GROQ_API_KEY" in capsys.readouterr().err


def test_a_command_that_dies_before_printing_is_reported_not_parsed(monkeypatch):
    monkeypatch.setattr(check.pipeline_module, "main", lambda argv: 1)
    with pytest.raises(RuntimeError, match="failed before printing"):
        check.ask_cli("anything", no_llm=True)


def test_the_failing_model_stub_always_fails():
    from common.errors import LLMUnavailable

    with pytest.raises(LLMUnavailable):
        check.FailingLLM().complete("s", "u")


def test_the_whole_gate_passes_on_the_real_pages_and_index(capsys):
    """The same run `make gate-5` makes (skipped where the index has not been built)."""
    from common.chroma import get_client, get_collection
    from config.settings import Settings
    from rag.retrieve import Retriever

    settings = Settings(_env_file=None)
    try:
        collection = get_collection(get_client(settings.chroma_path), settings.collection)
        Retriever(collection=collection, settings=settings).warm()
    except IndexMismatch as exc:
        pytest.skip(f"no usable index here: {exc}")
    assert load_corpus_info() and make_corpus()
    assert check.main([]) == 0
    out = capsys.readouterr().out
    assert "OK: all 16 checks passed (facts only)" in out and "FAIL" not in out


# --- the log -------------------------------------------------------------------------------------


def test_a_log_that_contains_the_question_is_reported():
    leaky = check.Check("c", "Expense ratio of HDFC Mid Cap Fund?", "answer", MID, ("0.73%",))
    clean = '{"event": "pipeline.request", "type": "answer", "fact_keys": ["expense_ratio"]}'
    assert check.judge(leaky, reply(), SCRAPED, log=clean) == []
    leak = '{"event": "x", "question": "expense ratio of hdfc mid cap fund?"}'
    assert "the log contains what the user typed" in check.judge(leaky, reply(), SCRAPED, log=leak)


def test_a_log_that_contains_the_secret_inside_the_question_is_reported_even_in_part():
    block = check.Check("pii", "My PAN is ABCDE1234F, ok?", "pii_blocked", AMC, secret="ABCDE1234F")
    bad = check.judge(
        block, reply("pii_blocked", "Blocked.", AMC), SCRAPED, log="pan abcde1234f seen"
    )
    assert "the log contains what the user typed" in bad


def test_the_command_is_run_with_its_log_captured_so_the_gate_output_stays_readable(capsys):
    asked = check.ask_cli("Expense ratio of HDFC Mid Cap Fund?", no_llm=True)
    assert isinstance(asked, check.Asked) and asked.reply.type in ("answer", "error")
    assert "pipeline.request" in asked.log or "error" in asked.log
    assert capsys.readouterr().err == ""  # nothing leaked to the terminal

"""Phase 4: the golden set, the scoring of it, and the two scripts built on it.

The retriever is replaced by an *oracle* that returns exactly what each golden question should
get. Against it every check must pass, which also proves the golden file agrees with ``prepare``
(each clarify expectation, for one). Degrading the oracle on one question at a time then shows
that each metric moves when it should and that the gate and the exit codes respond.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from common.chroma import get_client, get_collection
from common.errors import IndexMismatch
from common.models import AMC_FACT_KEYS, FACT_KEYS, QueryPrep, RetrievalResult, RetrievedChunk
from common.text import normalize_query
from config.settings import PROJECT_ROOT, Settings
from eval.retrieval_eval import (
    GOLDEN_PATH,
    MIN_GOLDEN_ITEMS,
    TARGETS,
    Category,
    GoldenItem,
    evaluate,
    gate_failures,
    load_golden,
    render,
    summarize,
)
from ingest.chunk import read_chunks
from rag.retrieve import Retriever
from tests.retrieval_builders import AMC, ELSS, LARGE, MID, fact, section

ITEMS = load_golden()
BY_ID = {item.id: item for item in ITEMS}


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(
        f"{name}_script", PROJECT_ROOT / "scripts" / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = load_script("check_retrieval")
tune = load_script("tune_threshold")


# --- an oracle retriever ------------------------------------------------------------------

ANSWERABLE_SCORE, UNRELATED_SCORE, HARD_SCORE = 0.8, 0.1, 0.7


def result_for(
    prep: QueryPrep, chunks: list, score: float, confident: bool, source: str | None, missing=()
) -> RetrievalResult:
    hits = [
        RetrievedChunk(chunk=chunk, score=score - 0.01 * rank) for rank, chunk in enumerate(chunks)
    ]
    return RetrievalResult(
        chunks=hits,
        top_score=hits[0].score if hits else 0.0,
        confident=confident and bool(hits),
        source_id=hits[0].chunk.metadata.source_id if hits else source,
        prep=prep,
        missing_facts=list(missing),
    )


class Oracle:
    """Returns what each golden question should get; ``degrade`` spoils chosen questions."""

    def __init__(self, degrade: dict[str, str] | None = None) -> None:
        self.degrade = degrade or {}
        self.by_text = {normalize_query(item.query): item for item in ITEMS}
        assert len(self.by_text) == len(ITEMS), "two golden questions normalise to the same text"
        self.seen: list[QueryPrep] = []
        self.warmed = False

    def warm(self) -> None:
        self.warmed = True

    def retrieve(self, prep: QueryPrep) -> RetrievalResult:
        self.seen.append(prep)
        item = self.by_text[prep.normalized]
        how = self.degrade.get(item.id)
        source = item.expect_source_id
        category = item.category
        if category == "missing_fact":
            missing = [] if how == "wrong_missing" else item.expect_missing
            return result_for(prep, [], 0.0, False, source, missing)
        if category == "unrelated":
            return result_for(
                prep, [section(AMC, "Key information")], UNRELATED_SCORE, how == "confident", None
            )
        if category == "hard_negative":
            return result_for(prep, [section(AMC, "Key information")], HARD_SCORE, True, None)
        if category == "definitional":
            chunks = [section(ELSS, item.expect_section), fact(ELSS, "exit_load")]
            if how == "wrong_section":
                chunks = [section(ELSS, "Investment objective"), *chunks]
            return result_for(prep, chunks, ANSWERABLE_SCORE, how != "not_confident", None)
        if how == "wrong_source":
            source = MID if source != MID else LARGE
        if category in ("fact", "amc"):
            keys = [item.expect_fact_key]
            if how != "second_fact_absent":
                keys += item.expect_other_facts
            chunks = [fact(source, key) for key in keys] + [section(source, "Investment objective")]
            if how == "fact_rank_4":
                filler = [section(source, f"Topic {n}") for n in range(3)]
                chunks = filler + chunks
        else:  # faq
            chunks = [section(source, item.expect_section), section(source, "Investment objective")]
            if how == "wrong_section":
                chunks = [section(source, f"Topic {n}") for n in range(4)] + chunks
        return result_for(prep, chunks, ANSWERABLE_SCORE, how != "not_confident", source)


# Every question about the large cap scheme's facts answered from the wrong page: enough to push
# source hit@1 and fact-in-top-3 below their targets.
WRONG_PAGE = {
    f"fact-large-{name}": "wrong_source"
    for name in ("expense", "exit", "sip", "lumpsum", "risk", "benchmark", "manager", "aum")
}


def run(degrade: dict[str, str] | None = None, **kwargs):
    oracle = Oracle(degrade)
    return oracle, evaluate(ITEMS, oracle, **kwargs)


def metrics(outcomes) -> dict:
    return {m.name: m for m in summarize(outcomes)}


# --- the golden file ----------------------------------------------------------------------


def test_the_golden_file_has_at_least_the_required_number_of_questions():
    assert len(ITEMS) >= MIN_GOLDEN_ITEMS >= 30
    assert len({item.id for item in ITEMS}) == len(ITEMS)


def test_every_category_is_present_in_useful_numbers():
    counts = {c: sum(item.category == c for item in ITEMS) for c in Category.__args__}
    minimum = {
        "fact": 30, "amc": 8, "faq": 10, "definitional": 5, "clarify": 6,
        "missing_fact": 4, "unrelated": 10, "hard_negative": 6,
    }  # fmt: skip
    assert all(counts[c] >= n for c, n in minimum.items()), counts


def test_all_four_schemes_and_the_amc_page_are_covered_by_fact_questions():
    covered = {item.expect_source_id for item in ITEMS if item.category in ("fact", "amc")}
    assert covered == {"hdfc-large-cap", "hdfc-flexi-cap", "hdfc-elss", "hdfc-mid-cap", AMC}


def test_every_scheme_is_asked_about_every_scheme_fact_it_has():
    asked = {(i.expect_source_id, i.expect_fact_key) for i in ITEMS if i.category == "fact"}
    for scheme in (LARGE, "hdfc-flexi-cap", ELSS, MID):
        for key in ("expense_ratio", "exit_load", "min_sip", "min_lumpsum", "riskometer",
                    "benchmark", "fund_manager", "aum"):  # fmt: skip
            assert (scheme, key) in asked, (scheme, key)
    assert (ELSS, "lock_in") in asked


def test_every_fact_is_asked_in_more_than_one_wording():
    for key in [k for k in FACT_KEYS if k != "launch_date"]:
        wordings = {
            i.query for i in ITEMS if i.expect_fact_key == key or key in i.expect_other_facts
        }
        assert len(wordings) >= 2, key
    for key in AMC_FACT_KEYS:
        assert any(i.expect_fact_key == key for i in ITEMS), key


def test_the_elss_lock_in_question_with_no_mention_of_hdfc_is_there():
    item = BY_ID["fact-elss-lockin-bare"]
    assert item.query == "ELSS lock-in?"
    assert (item.expect_source_id, item.expect_fact_key) == (ELSS, "lock_in")


def test_unrelated_questions_include_the_example_the_brief_names():
    assert any("weather" in i.query.lower() for i in ITEMS if i.category == "unrelated")


def test_questions_and_expectations_hold_no_figures():
    for item in ITEMS:
        if item.category == "hard_negative":
            continue  # the PII example has to look like a PAN to be one
        assert not re.search(r"\d", item.query.replace("80C", "")), item.query
        assert not re.search(r"\d|%|₹", " ".join(filter(None, [
            item.expect_source_id, item.expect_fact_key, item.expect_section,
        ]))), item.id  # fmt: skip


def test_the_golden_file_agrees_with_the_committed_chunks():
    """Expectations name chunks that exist (and facts that do not exist, where a fact is missing).

    Read from data/chunks.jsonl, the committed output of Phase 2, so this needs no index.
    """
    path = PROJECT_ROOT / "data" / "chunks.jsonl"
    if not path.is_file():
        pytest.skip("data/chunks.jsonl has not been built")
    chunks = read_chunks(path)
    ids = {c.chunk_id for c in chunks}
    sections = [(c.metadata.source_id, c.metadata.section.lower()) for c in chunks]
    for item in ITEMS:
        if item.category in ("fact", "amc"):
            for key in [item.expect_fact_key, *item.expect_other_facts]:
                assert f"{item.expect_source_id}:fact:{key}" in ids, item.id
        if item.category == "missing_fact":
            for key in item.expect_missing:
                assert f"{item.expect_source_id}:fact:{key}" not in ids, item.id
        if item.category == "faq":
            wanted = item.expect_section.lower()
            assert any(s == item.expect_source_id and t.startswith(wanted) for s, t in sections), (
                item.id
            )
        if item.category == "definitional":
            assert any(t == item.expect_section.lower() for _, t in sections), item.id


# --- one golden line ----------------------------------------------------------------------


def line(**overrides) -> dict:
    base = {
        "id": "fact-x",
        "category": "fact",
        "query": "q",
        "expect_source_id": MID,
        "expect_fact_key": "expense_ratio",
        "expect_confident": True,
    }
    return base | overrides


NO_PAGE_OR_FACT = {"expect_source_id": None, "expect_fact_key": None}
NOT_CONFIDENT = {"expect_confident": False}
GLOSSARY = {"category": "definitional", "expect_fact_key": None}


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"expect_source_id": "hdfc-nope"}, "unknown source"),
        ({"expect_fact_key": "nav"}, "unknown fact key"),
        ({"expect_source_id": AMC}, "a fact question names a scheme page"),
        ({"expect_fact_key": "ceo"}, "a fact question names a scheme fact"),
        ({"expect_confident": False}, "must be answerable"),
        ({"expect_other_facts": ["nope"]}, "unknown fact key"),
        ({"expect_clarify": "no_scheme"}, "belongs to a clarify question"),
        ({"expect_missing": ["lock_in"]}, "belongs to a missing_fact question"),
        ({"expect_section": "Anything"}, "belongs to a definitional or faq question"),
        ({"category": "amc"}, "an amc question names the AMC page"),
        ({"category": "amc", "expect_source_id": AMC}, "an amc question names an AMC fact"),
        ({"category": "faq"}, "a faq question has no single fact"),
        ({"category": "faq", **NO_PAGE_OR_FACT}, "names its page"),
        ({**GLOSSARY, "expect_source_id": None}, "names its glossary entry"),
        ({**GLOSSARY, "expect_section": "Understand terms: Tax"}, "may come from any page"),
        ({"category": "clarify", **NO_PAGE_OR_FACT, **NOT_CONFIDENT}, "says which clarification"),
        (
            {"category": "missing_fact", "expect_fact_key": None, **NOT_CONFIDENT},
            "names the missing facts",
        ),
        (
            {
                "category": "missing_fact",
                **NO_PAGE_OR_FACT,
                **NOT_CONFIDENT,
                "expect_missing": ["lock_in"],
            },
            "names the page to cite",
        ),
        (
            {"category": "unrelated", "expect_fact_key": None, **NOT_CONFIDENT},
            "an unrelated question has no page",
        ),
        ({"category": "unrelated", **NO_PAGE_OR_FACT}, "must not be confident"),
        ({"category": "hard_negative", **NO_PAGE_OR_FACT}, "must not be confident"),
        ({"surprise": 1}, "surprise"),
    ],
)
def test_a_golden_line_whose_category_and_expectations_disagree_is_rejected(overrides, message):
    with pytest.raises(ValueError, match=message):
        GoldenItem.model_validate(line(**overrides))


def test_a_valid_line_of_every_category_is_accepted():
    valid = [
        line(expect_other_facts=["exit_load"]),
        line(category="amc", expect_source_id=AMC, expect_fact_key="ceo"),
        line(category="faq", expect_fact_key=None, expect_section="How to Redeem"),
        line(
            **GLOSSARY,
            expect_source_id=None,
            expect_section="Understand terms: Tax",
        ),
        line(category="clarify", **NO_PAGE_OR_FACT, **NOT_CONFIDENT, expect_clarify="no_scheme"),
        line(category="unrelated", **NO_PAGE_OR_FACT, **NOT_CONFIDENT),
        line(category="hard_negative", **NO_PAGE_OR_FACT, **NOT_CONFIDENT),
        line(
            category="missing_fact",
            expect_fact_key=None,
            **NOT_CONFIDENT,
            expect_missing=["launch_date"],
        ),
    ]
    assert len([GoldenItem.model_validate(row) for row in valid]) == len(valid) == 8
    assert {row["category"] for row in valid} == set(Category.__args__)


# --- reading the file ---------------------------------------------------------------------


def write_golden(tmp_path: Path, rows: list, name: str = "golden.jsonl") -> Path:
    path = tmp_path / name
    path.write_text("".join(r if isinstance(r, str) else json.dumps(r) + "\n" for r in rows))
    return path


def many(n: int) -> list[dict]:
    return [line(id=f"fact-{i}", query=f"question {i}") for i in range(n)]


def test_load_golden_reads_a_valid_file_and_ignores_blank_lines(tmp_path: Path):
    path = write_golden(tmp_path, [*many(MIN_GOLDEN_ITEMS), "\n", "   \n"])
    assert len(load_golden(path)) == MIN_GOLDEN_ITEMS


def test_load_golden_names_the_line_of_bad_json(tmp_path: Path):
    path = write_golden(tmp_path, [*many(2), "{not json}\n", *many(MIN_GOLDEN_ITEMS)])
    with pytest.raises(ValueError, match=r"golden\.jsonl:3: "):
        load_golden(path)


def test_load_golden_names_the_line_of_an_invalid_question(tmp_path: Path):
    path = write_golden(tmp_path, [*many(4), line(id="fact-bad", expect_fact_key="nav")])
    with pytest.raises(ValueError, match=r"golden\.jsonl:5: .*unknown fact key"):
        load_golden(path)


def test_load_golden_rejects_repeated_ids(tmp_path: Path):
    path = write_golden(tmp_path, [*many(MIN_GOLDEN_ITEMS), line(id="fact-3")])
    with pytest.raises(ValueError, match=r"repeated ids \['fact-3'\]"):
        load_golden(path)


def test_load_golden_rejects_a_file_that_is_too_small_to_mean_anything(tmp_path: Path):
    with pytest.raises(ValueError, match="expected at least 30"):
        load_golden(write_golden(tmp_path, many(MIN_GOLDEN_ITEMS - 1)))


# --- running it, with an oracle -----------------------------------------------------------


def test_against_an_oracle_every_question_passes_and_the_gate_is_met():
    oracle, outcomes = run()
    failing = [(o.item.id, [k for k, ok in o.checks.items() if not ok]) for o in outcomes
               if not o.passed and o.item.category != "hard_negative"]  # fmt: skip
    assert failing == []
    assert gate_failures(summarize(outcomes)) == []
    assert all(m.rate == 1.0 for m in summarize(outcomes)[:-1])


def test_questions_that_need_a_clarifying_answer_are_never_searched():
    oracle, outcomes = run()
    asked_first = {o.item.id for o in outcomes if o.result is None}
    clarify = {i.id for i in ITEMS if i.category == "clarify"}
    assert clarify <= asked_first
    searched = {normalize_query(i.query) for i in ITEMS if i.id not in asked_first}
    assert {p.normalized for p in oracle.seen} == searched
    for outcome in outcomes:
        assert (
            outcome.prep.clarify == outcome.item.expect_clarify
            or outcome.item.category == "hard_negative"
        )


def test_the_pipeline_text_is_the_expanded_one_and_the_others_can_be_asked_for():
    for embed, expected in [
        ("expanded", lambda item, prep: prep.expanded),
        ("normalized", lambda item, prep: prep.normalized),
        ("raw", lambda item, prep: item.query),
    ]:
        oracle, outcomes = run(embed=embed)
        seen = {p.normalized: p for p in oracle.seen}
        for outcome in outcomes:
            if outcome.result is not None:
                assert seen[outcome.prep.normalized].expanded == expected(
                    outcome.item, outcome.prep
                )


def test_an_unknown_embed_mode_is_rejected():
    with pytest.raises(ValueError, match="embed must be"):
        evaluate(ITEMS, Oracle(), embed="shouting")


@pytest.mark.parametrize(
    ("degrade", "failed_check", "metric"),
    [
        (
            {"fact-large-expense": "wrong_source", "fact-mid-sip": "wrong_source"},
            "source",
            "source hit@1",
        ),
        ({"fact-large-expense": "fact_rank_4"}, "fact_top3", "fact chunk in top 3"),
        ({"unrelated-weather": "confident"}, "confident", "unrelated rejected"),
        ({"fact-large-expense": "not_confident"}, "confident", "answerable questions confident"),
        ({"definitional-exit-load": "wrong_section"}, "section", "glossary entry first"),
        ({"faq-mid-redeem": "wrong_section"}, "section_top3", "faq section in top 3"),
    ],
)
def test_each_metric_moves_when_its_check_fails(degrade, failed_check, metric):
    _, outcomes = run(degrade)
    failed = {o.item.id: o for o in outcomes if not o.passed and o.item.category != "hard_negative"}
    assert set(failed) == set(degrade)
    assert all(failed_check in [k for k, ok in o.checks.items() if not ok] for o in failed.values())
    assert metrics(outcomes)[metric].passed == metrics(outcomes)[metric].total - len(degrade)


def test_every_fact_a_question_asked_for_must_be_in_the_top_three_not_only_the_first():
    degrade = {"fact-multi-risk-benchmark": "second_fact_absent"}
    _, outcomes = run(degrade)
    (failed,) = [o for o in outcomes if not o.passed and o.item.category != "hard_negative"]
    assert failed.item.id == "fact-multi-risk-benchmark"
    assert [k for k, ok in failed.checks.items() if not ok] == [
        "fact_top3"
    ]  # source is still right
    assert (
        metrics(outcomes)["fact chunk in top 3"].passed
        == metrics(outcomes)["fact chunk in top 3"].total - 1
    )


def test_a_missing_fact_must_be_reported_exactly_or_the_gate_fails():
    _, outcomes = run({"missing_fact-mid-launched": "wrong_missing"})
    (failed,) = [o for o in outcomes if not o.passed and o.item.category != "hard_negative"]
    assert failed.item.id == "missing_fact-mid-launched"
    assert [k for k, ok in failed.checks.items() if not ok] == ["missing"]
    reported = metrics(outcomes)["missing facts reported"]
    assert (reported.passed, reported.total) == (6, 7)
    (failure,) = gate_failures(summarize(outcomes))  # this target is 100%: one slip fails the gate
    assert failure.startswith("missing facts reported: 6/7")


def test_a_failure_below_the_target_is_reported_by_the_gate_and_one_above_it_is_not():
    _, one_slip = run({"fact-large-expense": "fact_rank_4"})  # 1 of 70: still above 90%
    assert gate_failures(summarize(one_slip)) == []
    many_slips = WRONG_PAGE
    _, outcomes = run(many_slips)
    failures = gate_failures(summarize(outcomes))
    # an answer from the wrong page loses its fact chunk too, so both metrics fall short
    assert [f.split(":")[0] for f in failures] == ["source hit@1", "fact chunk in top 3"]
    assert "need 95%" in failures[0] and "need 90%" in failures[1]


def test_every_deterministic_target_is_one_hundred_percent_and_the_brief_targets_are_present():
    assert TARGETS["source hit@1"] == 0.95
    assert TARGETS["fact chunk in top 3"] == 0.90
    assert TARGETS["unrelated rejected"] == 0.90
    for name in ("clarify decisions", "missing facts reported", "glossary entry first"):
        assert TARGETS[name] == 1.0


def test_a_clarify_question_that_is_answered_instead_fails_its_clarify_check():
    # "exit load?" must be sent for clarifying; pretend the golden file expected an answer
    item = GoldenItem.model_validate(
        line(id="fact-eager", query="exit load?", expect_source_id=MID, expect_fact_key="exit_load")
    )
    (outcome,) = evaluate([item], Answers())
    assert outcome.result is None and outcome.prep.clarify == "no_scheme"
    assert outcome.checks == {"clarify": False, "searched": False} and not outcome.passed


class Answers:
    """A retriever that always finds the mid cap expense ratio."""

    def retrieve(self, prep: QueryPrep) -> RetrievalResult:
        return result_for(prep, [fact(MID, "expense_ratio")], 0.9, True, MID)


def test_a_question_expected_to_clarify_that_would_be_answered_fails():
    item = GoldenItem.model_validate(
        line(
            id="clarify-x",
            category="clarify",
            query="expense ratio of HDFC Mid Cap Fund",  # names a scheme, so it is not a clarify
            expect_source_id=None,
            expect_fact_key=None,
            expect_confident=False,
            expect_clarify="no_scheme",
        )
    )
    (outcome,) = evaluate([item], Answers())
    assert outcome.checks == {"clarify": False} and not outcome.passed


def test_top_score_is_the_best_chunk_score_or_none_when_nothing_was_returned():
    _, outcomes = run()
    by_id = {o.item.id: o for o in outcomes}
    assert by_id["fact-large-expense"].top_score == pytest.approx(ANSWERABLE_SCORE)
    assert by_id["unrelated-weather"].top_score == pytest.approx(UNRELATED_SCORE)
    assert by_id["missing_fact-mid-launched"].top_score is None  # no chunk to score
    assert by_id["clarify-exit-load"].top_score is None  # never searched


# --- the report ---------------------------------------------------------------------------


def test_the_report_shows_categories_metrics_failures_and_the_hard_negatives():
    _, outcomes = run({"fact-large-expense": "wrong_source"})
    text = render(outcomes)
    for fragment in ("category", "fact ", "hard_negative", "(not gated)", "metric", "source hit@1"):
        assert fragment in text, fragment
    assert "failing questions (1):" in text and "fact-large-expense" in text
    assert "failed: source, fact_top3" in text
    assert "expected: source=hdfc-large-cap fact=expense_ratio" in text
    assert "got: source=hdfc-mid-cap" in text
    assert "sent for clarifying first" in text and "need the Phase 5 router" in text
    assert "<-- below target" not in text  # one slip is still above every target


def test_the_report_flags_a_metric_below_its_target():
    slips = WRONG_PAGE
    _, outcomes = run(slips)
    assert "<-- below target" in render(outcomes)


def test_a_clean_run_has_no_failing_section():
    _, outcomes = run()
    assert "failing questions" not in render(outcomes)


# --- scripts/check_retrieval.py -----------------------------------------------------------


@pytest.fixture
def oracle_script(monkeypatch):
    """Make a script's `Retriever` the oracle; returns the settings it was built with."""
    made: dict = {}

    def install(module, degrade=None, warm_error=None):
        def factory(settings=None):
            made["settings"] = settings
            oracle = Oracle(degrade)
            if warm_error:
                oracle.warm = lambda: (_ for _ in ()).throw(warm_error)
            return oracle

        monkeypatch.setattr(module, "Retriever", factory)
        return made

    return install


def test_check_retrieval_passes_when_every_target_is_met(oracle_script, capsys):
    oracle_script(check)
    assert check.main([]) == 0
    out = capsys.readouterr().out
    assert "OK: every target is met" in out and "MIN_SIM=0.36" in out


def test_check_retrieval_fails_the_gate_with_the_failing_metric_named(oracle_script, capsys):
    slips = WRONG_PAGE
    oracle_script(check, slips)
    assert check.main([]) == 1
    captured = capsys.readouterr()
    assert "FAIL: source hit@1" in captured.err and "OK: every target" not in captured.out


def test_check_retrieval_no_gate_reports_without_failing(oracle_script, capsys):
    slips = WRONG_PAGE
    oracle_script(check, slips)
    assert check.main(["--no-gate"]) == 0
    assert "(gate not applied)" in capsys.readouterr().out


def test_check_retrieval_reports_an_unusable_index_and_exits_1(oracle_script, capsys):
    oracle_script(check, warm_error=IndexMismatch("index 'x' cannot be used: rebuild it"))
    assert check.main([]) == 1
    assert "error: index 'x' cannot be used" in capsys.readouterr().err


def test_check_retrieval_reports_a_bad_golden_file_and_exits_1(oracle_script, tmp_path, capsys):
    oracle_script(check)
    assert check.main(["--golden", str(write_golden(tmp_path, ["{oops}\n"]))]) == 1
    assert "error: " in capsys.readouterr().err
    assert check.main(["--golden", str(tmp_path / "missing.jsonl")]) == 1


def test_check_retrieval_can_be_pointed_at_another_index(oracle_script, tmp_path):
    made = oracle_script(check)
    assert check.main(["--chroma", str(tmp_path / "elsewhere")]) == 0
    assert made["settings"].chroma_path == tmp_path / "elsewhere"


def test_the_default_golden_file_is_the_one_in_eval():
    assert GOLDEN_PATH == PROJECT_ROOT / "eval" / "retrieval_golden.jsonl" and GOLDEN_PATH.is_file()


# --- scripts/tune_threshold.py ------------------------------------------------------------


def test_scores_are_grouped_and_questions_with_nothing_to_score_are_left_out():
    _, outcomes = run()
    groups = tune.scores_by_group(outcomes)
    answerable = [i for i in ITEMS if i.category in ("fact", "amc", "faq", "definitional")]
    assert len(groups["answerable"]) == len(answerable)  # none of those is missing or clarified
    assert len(groups["unrelated"]) == sum(i.category == "unrelated" for i in ITEMS)
    searched_hard = [o for o in outcomes if o.item.category == "hard_negative" and o.result]
    assert len(groups["hard"]) == len(searched_hard)
    assert {round(s, 2) for s, _ in groups["unrelated"]} == {UNRELATED_SCORE}


def test_the_suggestion_is_the_middle_of_the_gap_when_the_groups_are_separable():
    value, how = tune.suggest([0.82, 0.55, 0.41], [0.31, 0.20, 0.05])
    assert value == 0.36 and "midpoint" in how and "0.100" in how


def test_the_suggestion_rounds_to_two_places():
    assert tune.suggest([0.50], [0.30])[0] == 0.4
    assert tune.suggest([0.4321], [0.3109])[0] == 0.37


def test_overlapping_groups_get_the_threshold_that_classifies_most_questions_right():
    answerable = [0.9, 0.8, 0.7, 0.45, 0.30]
    unrelated = [0.35, 0.2, 0.1, 0.05]
    value, how = tune.suggest(answerable, unrelated)
    assert "overlap" in how
    right = sum(s >= value for s in answerable) + sum(s < value for s in unrelated)
    for other in tune.SWEEP:
        assert right >= sum(s >= other for s in answerable) + sum(s < other for s in unrelated)


def test_with_no_data_for_a_group_the_current_value_is_kept():
    value, how = tune.suggest([], [0.1])
    assert value == Settings(_env_file=None).min_sim and "no data" in how
    assert tune.suggest([0.9], [])[0] == value


def test_the_tuning_report_shows_the_groups_the_sweep_and_the_suggestion(oracle_script, capsys):
    oracle_script(tune)
    assert tune.main([]) == 0
    out = capsys.readouterr().out
    for fragment in ("embedding text: expanded", "answerable", "unrelated", "hard negatives",
                     "lowest answerable:", "highest unrelated:", "threshold  answerable kept",
                     "current MIN_SIM: 0.36"):  # fmt: skip
        assert fragment in out, fragment
    assert "suggested MIN_SIM: 0.45" in out  # midway between 0.1 (unrelated) and 0.8 (answerable)
    assert "0.200" in out and "0.600" in out  # the sweep's ends


def test_the_tuning_script_can_compare_ways_of_preparing_the_text(oracle_script, capsys):
    made = oracle_script(tune)
    assert tune.main(["--embed", "raw"]) == 0
    assert "embedding text: raw" in capsys.readouterr().out
    assert made  # the oracle was built


def test_the_tuning_script_reports_an_unusable_index(oracle_script, capsys):
    oracle_script(tune, warm_error=IndexMismatch("no index"))
    assert tune.main([]) == 1
    assert "error: no index" in capsys.readouterr().err


# --- the real index (skipped where it has not been built) ---------------------------------


def test_the_real_index_meets_the_phase_4_gate():
    settings = Settings(_env_file=None)
    try:
        collection = get_collection(get_client(settings.chroma_path), settings.collection)
        retriever = Retriever(collection=collection, settings=settings)
        retriever.warm()
    except IndexMismatch as exc:
        pytest.skip(f"no usable index here: {exc}")
    outcomes = evaluate(ITEMS, retriever)
    assert gate_failures(summarize(outcomes)) == [], render(outcomes)

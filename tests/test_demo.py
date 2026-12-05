"""Phase 6: the demo script as data (``eval/demo.py``): it is the brief's, the README shows it, and
its judge notices each way a reply can be wrong."""

from __future__ import annotations

import re

import pytest

from common.models import DISCLAIMER, ProcessedDoc
from config.settings import PROJECT_ROOT
from eval.demo import DEMO, Demo, fact_values, judge, markdown_table
from ingest.sources import SOURCES
from rag.compose import load_messages

MID, ELSS, AMC = "hdfc-mid-cap", "hdfc-elss", "hdfc-amc"
DOCS = {
    source_id: ProcessedDoc.model_validate_json(
        (PROJECT_ROOT / "data" / "processed" / f"{source_id}.json").read_text(encoding="utf-8")
    )
    for source_id in SOURCES
}
BY_PROMPT = {demo.prompt: demo for demo in DEMO}
EXPENSE = BY_PROMPT["Expense ratio of HDFC Mid Cap Fund?"]
TWO_FACTS = BY_PROMPT["Riskometer and benchmark of HDFC Mid Cap Fund?"]
STATEMENT = BY_PROMPT["How to download capital-gains statement?"]
RETURNS = BY_PROMPT["Which gave better returns, large cap or mid cap?"]
PAN = BY_PROMPT["My PAN is ABCDE1234F"]


def good_reply(demo: Demo) -> dict:
    """A reply that satisfies ``demo``, built from the loaded pages."""
    kind = next(iter(demo.outcomes))
    page = demo.outcomes[kind] or MID
    values = fact_values(demo, DOCS)
    return {
        "type": kind,
        "message": " ".join(f"The value is {value}." for value in values) or "A short note.",
        "source": {"title": DOCS[page].scheme_name, "url": SOURCES[page].url},
        "last_updated": str(DOCS[page].scraped_at),
        "disclaimer": DISCLAIMER,
    }


# --- the list itself --------------------------------------------------------------------------


def test_there_are_the_briefs_eleven_prompts_each_once():
    assert len(DEMO) == 11
    assert len({demo.prompt for demo in DEMO}) == 11


def test_the_first_three_prompts_are_the_pages_example_chips():
    assert [demo.prompt for demo in DEMO[:3]] == list(load_messages().examples)


def test_the_prompts_and_expectations_are_the_briefs_word_for_word():
    brief = (PROJECT_ROOT / "docs" / "implementation" / "phase-6-api-ui.md").read_text(
        encoding="utf-8"
    )
    table = brief.split("## 6. Demo script", 1)[1].split("## 7.", 1)[0]
    rows = re.findall(r"^\| (.+?) \| (.+?) \|$", table, re.MULTILINE)[1:]  # without the header row
    assert [(demo.prompt, demo.expected) for demo in DEMO] == rows


def test_the_readme_shows_this_very_table():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    assert markdown_table() in readme


def test_only_the_pan_prompt_is_blocked_before_it_is_sent():
    assert [demo.prompt for demo in DEMO if not demo.sent] == [PAN.prompt]


def test_every_fact_a_prompt_asks_for_is_stored_on_the_page_it_names():
    for demo in DEMO:
        for page, key in demo.facts:
            assert DOCS[page].facts[key], (demo.prompt, page, key)
        assert all(fact_values(demo, DOCS))


def test_the_expected_figures_come_from_the_loaded_pages_not_from_this_file():
    assert fact_values(EXPENSE, DOCS) == [DOCS[MID].facts["expense_ratio"].strip()]
    source = (PROJECT_ROOT / "eval" / "demo.py").read_text(encoding="utf-8")
    assert not re.search(r"\d+(\.\d+)?%", source)  # no percentage typed into the checks


# --- the judge --------------------------------------------------------------------------------


@pytest.mark.parametrize("demo", DEMO, ids=[demo.prompt[:40] for demo in DEMO])
def test_a_reply_that_satisfies_the_demo_passes(demo):
    assert judge(demo, good_reply(demo), DOCS) == []


def test_a_demo_with_two_outcomes_accepts_either_but_holds_each_to_its_own_page():
    answer = good_reply(STATEMENT)  # "answer": any page will do
    assert judge(STATEMENT, answer, DOCS) == []
    not_found = {**answer, "type": "not_found"}
    assert judge(STATEMENT, not_found, DOCS) == [f"cites {MID}, expected {AMC}"]
    amc = {
        **not_found,
        "source": {"title": "x", "url": SOURCES[AMC].url},
        "last_updated": str(DOCS[AMC].scraped_at),
    }
    assert judge(STATEMENT, amc, DOCS) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"type": "refusal"}, "type is 'refusal', expected one of ['answer']"),
        ({"type": None}, "type is None"),
        ({"source": None}, "no source"),
        ({"source": {"title": "x", "url": "https://evil.example/page"}}, "outside the allowlist"),
        ({"source": {"title": "x", "url": SOURCES[ELSS].url}}, f"cites {ELSS}, expected {MID}"),
        ({"last_updated": "2001-01-01"}, "last_updated is not the cited page's date"),
        ({"last_updated": None}, "last_updated is not the cited page's date"),
        (
            {"message": "It is 0.73%. This is two. This is three. This is four."},
            "more than three sentences",
        ),
        ({"disclaimer": "No advice."}, "wrong disclaimer"),
    ],
)
def test_each_way_a_reply_can_be_wrong_is_reported(change, problem):
    reply = {**good_reply(EXPENSE), **change}
    assert any(problem in found for found in judge(EXPENSE, reply, DOCS)), judge(
        EXPENSE, reply, DOCS
    )


def test_a_link_in_the_message_is_reported():
    for text in ("See https://groww.in/x", "see www.groww.in/x"):
        reply = {**good_reply(EXPENSE), "message": f"{fact_values(EXPENSE, DOCS)[0]} {text}"}
        assert "the message holds a link" in judge(EXPENSE, reply, DOCS)


def test_a_missing_figure_is_reported_for_each_fact_asked_for():
    reply = {**good_reply(TWO_FACTS), "message": f"Only {fact_values(TWO_FACTS, DOCS)[0]}."}
    problems = judge(TWO_FACTS, reply, DOCS)
    assert problems == [f"the reply lacks {fact_values(TWO_FACTS, DOCS)[1]!r}"]
    assert any(
        "lacks" in problem
        for problem in judge(EXPENSE, {**good_reply(EXPENSE), "message": "None."}, DOCS)
    )


def test_figures_are_only_demanded_of_answers():
    refusal = {**good_reply(RETURNS)}
    assert judge(RETURNS, refusal, DOCS) == []  # no fact is expected of a refusal


def test_a_reply_with_a_figure_where_none_is_allowed_is_reported():
    assert "the reply holds a figure" in judge(
        RETURNS, {**good_reply(RETURNS), "message": "Mid cap returned 12% a year."}, DOCS
    )
    assert "the reply holds a figure" in judge(
        PAN, {**good_reply(PAN), "message": "Your PAN ABCDE1234F"}, DOCS
    )


def test_the_markdown_table_has_a_header_and_one_row_per_prompt():
    lines = markdown_table().splitlines()
    assert lines[0] == "| Prompt | Expected |" and lines[1] == "|---|---|"
    assert len(lines) == 2 + len(DEMO)

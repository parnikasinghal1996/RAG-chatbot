"""Phase 7: the golden set and its builder. The file is made from the loaded pages, matches the
brief's mix, and a value that moves in the pages is noticed rather than silently re-blessed."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections import Counter

import pytest

from common.models import ProcessedDoc
from config.settings import PROJECT_ROOT
from eval.golden import (
    GOLDEN_PATH,
    MIX,
    GoldenItem,
    build_items,
    dump,
    load_golden,
    stale,
)
from ingest.sources import SOURCES
from rag.fallback import clean_fact_value
from rag.guardrails import scan_pii

_spec = importlib.util.spec_from_file_location(
    "build_golden_script", PROJECT_ROOT / "scripts" / "build_golden.py"
)
script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = script
_spec.loader.exec_module(script)

DOCS = {
    source_id: ProcessedDoc.model_validate_json(
        (PROJECT_ROOT / "data" / "processed" / f"{source_id}.json").read_text(encoding="utf-8")
    )
    for source_id in SOURCES
}
ITEMS = load_golden()


def changed_docs(source_id: str, key: str, value: str) -> dict[str, ProcessedDoc]:
    docs = dict(DOCS)
    doc = docs[source_id]
    docs[source_id] = doc.model_copy(update={"facts": {**doc.facts, key: value}})
    return docs


# --- the file ----------------------------------------------------------------------------------


def test_the_committed_file_is_exactly_what_the_builder_makes_from_the_loaded_pages():
    assert GOLDEN_PATH.read_text(encoding="utf-8") == dump(build_items(DOCS))


def test_the_mix_is_the_briefs():
    assert dict(Counter(item.category for item in ITEMS)) == MIX
    assert len(ITEMS) == 48 and sum(MIX.values()) == 48


def test_every_expected_value_is_read_from_the_loaded_pages():
    for item in ITEMS:
        for fact in item.facts:
            raw = DOCS[item.expect_source_id].facts[fact.fact_key]
            assert fact.value == clean_fact_value(fact.fact_key, raw), item.id
    values = [fact.value for item in ITEMS for fact in item.facts]
    assert values and all(values)


def test_the_two_wordings_of_each_main_fact_are_both_there_for_every_scheme():
    factual = [item for item in ITEMS if item.category == "factual"]
    pairs = Counter((item.expect_source_id, item.expect_fact_key) for item in factual)
    schemes = [s for s in SOURCES.values() if s.page_type == "scheme"]
    for scheme in schemes:
        for key in ("expense_ratio", "exit_load", "min_sip"):
            assert pairs[(scheme.id, key)] == 2, (scheme.id, key)
    assert pairs[("hdfc-elss", "lock_in")] == 1 and len(factual) == 25
    assert len({item.question for item in factual}) == 25


def test_every_category_expects_the_kind_of_reply_the_brief_gives_it():
    expected = {
        "factual": "answer",
        "multi_fact": "answer",
        "advice": "refusal",
        "performance": "refusal",
        "out_of_scope": "refusal",
        "pii": "pii_blocked",
        "clarify": "clarify",
        "not_found": "not_found",
    }
    assert all(item.expect_type == expected[item.category] for item in ITEMS)


def test_the_two_fact_questions_ask_for_two_facts_each():
    multi = [item for item in ITEMS if item.category == "multi_fact"]
    assert [len(item.facts) for item in multi] == [2, 2]


def test_ids_and_questions_are_unique():
    assert len({item.id for item in ITEMS}) == len(ITEMS)
    assert len({item.question for item in ITEMS}) == len(ITEMS)


def test_only_the_personal_data_questions_hold_personal_data():
    for item in ITEMS:
        found = scan_pii(item.question).hit
        assert found == (item.category == "pii"), (item.id, item.question)
        if item.category == "pii":
            assert item.secret and item.secret in item.question


def test_the_statement_question_is_there_because_the_pages_do_not_hold_the_steps():
    item = next(i for i in ITEMS if "capital-gains statement" in i.question)
    assert item.expect_type == "not_found" and item.expect_source_id == "hdfc-amc"


def test_a_launch_date_is_still_on_no_scheme_page():
    # the "not found" item for the launch date is only right while that stays true
    assert all(
        not DOCS[s.id].facts.get("launch_date") for s in SOURCES.values() if s.page_type == "scheme"
    )


def test_the_file_is_deterministic_text():
    text = GOLDEN_PATH.read_text(encoding="utf-8")
    assert text.endswith("\n") and not text.endswith("\n\n")
    for line in text.splitlines():
        data = json.loads(line)
        assert list(data) == sorted(data)  # keys sorted
    assert dump(ITEMS) == text and load_golden() == ITEMS


# --- reading it --------------------------------------------------------------------------------


def good(**changes) -> dict:
    item = {
        "id": "x-1",
        "category": "factual",
        "question": "What is the expense ratio of HDFC Mid Cap Fund?",
        "expect_type": "answer",
        "expect_source_id": "hdfc-mid-cap",
        "expect_fact_key": "expense_ratio",
        "expect_value": "0.73%",
    }
    return {**item, **changes}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"expect_type": "refusal"}, "a factual question expects 'answer'"),
        (
            {"category": "advice", "expect_type": "refusal"},
            "only a factual question has an expected fact",
        ),
        ({"expect_source_id": None}, "a factual question names its page"),
        ({"expect_source_id": "hdfc-nothing"}, "unknown source"),
        ({"expect_fact_key": "made_up", "expect_value": "1"}, "unknown fact key"),
        ({"expect_value": None}, "a factual question has a fact and its value"),
        (
            {"extra_facts": [{"fact_key": "aum", "value": "1"}]},
            "extra_facts belong to a multi_fact",
        ),
        ({"category": "multi_fact"}, "a multi_fact question has them"),
        ({"secret": "ABCDE1234F"}, "a pii question names its secret"),
        ({"question": "  "}, "the question is empty"),
        ({"surprise": 1}, "Extra inputs are not permitted"),
    ],
)
def test_an_item_that_contradicts_itself_is_refused(tmp_path, changes, message):
    path = tmp_path / "golden.jsonl"
    path.write_text(json.dumps(good(**changes)) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=message) as caught:
        load_golden(path)
    assert str(caught.value).startswith("golden.jsonl:1:")


def test_a_pii_item_must_hold_its_secret(tmp_path):
    item = good(
        category="pii",
        expect_type="pii_blocked",
        expect_fact_key=None,
        expect_value=None,
        secret="ABCDE1234F",
    )
    path = tmp_path / "golden.jsonl"
    path.write_text(json.dumps(item) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="the secret is not in the question"):
        load_golden(path)


def test_a_line_that_is_not_json_names_the_file_and_the_line(tmp_path):
    path = tmp_path / "golden.jsonl"
    path.write_text(json.dumps(good()) + "\n{not json}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"golden\.jsonl:2:"):
        load_golden(path)


def test_repeated_ids_and_questions_are_refused(tmp_path):
    path = tmp_path / "golden.jsonl"
    path.write_text(
        json.dumps(good()) + "\n" + json.dumps(good(question="Another?")) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="repeated ids"):
        load_golden(path)
    path.write_text(json.dumps(good()) + "\n" + json.dumps(good(id="x-2")) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="repeated questions"):
        load_golden(path)


def test_blank_lines_are_ignored(tmp_path):
    path = tmp_path / "golden.jsonl"
    path.write_text("\n" + json.dumps(good()) + "\n\n", encoding="utf-8")
    assert [item.id for item in load_golden(path)] == ["x-1"]


# --- noticing that the pages moved ---------------------------------------------------------------


def test_a_current_file_has_nothing_stale():
    assert stale(ITEMS, DOCS) == []


def test_a_value_that_moved_in_a_page_is_named_for_every_question_that_depends_on_it():
    docs = changed_docs("hdfc-mid-cap", "expense_ratio", "0.99%")
    problems = stale(ITEMS, docs)
    assert problems == [
        "fact-mid-cap-expense-1: expense_ratio was '0.73%', the page now says '0.99%'",
        "fact-mid-cap-expense-2: expense_ratio was '0.73%', the page now says '0.99%'",
    ]


def test_an_item_that_is_not_part_of_the_set_any_more_or_is_missing_is_named():
    extra = GoldenItem.model_validate(good(id="old-question", question="An old question?"))
    assert "old-question: no longer part of the golden set" in stale([*ITEMS, extra], DOCS)
    assert "advice-1: missing from the file" in stale(
        [i for i in ITEMS if i.id != "advice-1"], DOCS
    )


def test_a_question_reworded_by_hand_is_noticed_even_though_no_value_moved():
    edited = [
        i.model_copy(update={"question": "Reworded?"}) if i.id == "advice-1" else i for i in ITEMS
    ]
    assert stale(edited, DOCS) == ["advice-1: differs from what the builder makes"]


def test_a_page_with_a_missing_fact_cannot_be_turned_into_expectations():
    docs = changed_docs("hdfc-elss", "lock_in", "")
    with pytest.raises(ValueError, match="hdfc-elss holds no lock_in"):
        build_items(docs)


# --- the command ---------------------------------------------------------------------------------


def test_the_script_writes_the_file_and_then_checks_it(tmp_path, capsys):
    out = tmp_path / "golden.jsonl"
    assert script.main(["--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == GOLDEN_PATH.read_text(encoding="utf-8")
    assert "25 factual" in capsys.readouterr().out
    assert script.main(["--check", "--out", str(out)]) == 0
    assert "is current (48 questions)" in capsys.readouterr().out


def test_the_check_fails_on_a_file_that_was_edited_and_says_what_differs(tmp_path, capsys):
    out = tmp_path / "golden.jsonl"
    script.main(["--out", str(out)])
    capsys.readouterr()
    out.write_text(out.read_text(encoding="utf-8").replace("0.73%", "0.31%"), encoding="utf-8")
    assert script.main(["--check", "--out", str(out)]) == 1
    err = capsys.readouterr().err
    assert "fact-mid-cap-expense-1: expense_ratio was '0.31%'" in err and "is not current" in err


def test_the_check_fails_when_there_is_no_file(tmp_path, capsys):
    assert script.main(["--check", "--out", str(tmp_path / "missing.jsonl")]) == 1
    assert "does not exist" in capsys.readouterr().err


def test_the_check_never_writes(tmp_path):
    out = tmp_path / "golden.jsonl"
    out.write_text("old\n", encoding="utf-8")
    script.main(["--check", "--out", str(out)])
    assert out.read_text(encoding="utf-8") == "old\n"


def test_the_script_stops_with_a_message_when_a_page_cannot_be_read(monkeypatch, capsys):
    def broken():
        raise OSError("no such file")

    monkeypatch.setattr(script, "load_docs", broken)
    assert script.main(["--out", "unused.jsonl"]) == 1
    assert "cannot build the golden set" in capsys.readouterr().err


def test_the_script_refuses_a_set_that_is_not_the_briefs_mix_and_writes_nothing(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(script, "build_items", lambda docs: ITEMS[:-1])  # one question short
    out = tmp_path / "golden.jsonl"
    assert script.main(["--out", str(out)]) == 1
    assert "the mix is" in capsys.readouterr().err and not out.exists()

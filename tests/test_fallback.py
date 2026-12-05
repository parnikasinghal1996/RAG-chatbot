"""Phase 5: answers built by code from the stored fact, with no model involved."""

from __future__ import annotations

import pytest

from common.models import AMC_FACT_KEYS, FACT_KEYS, GLOSSARY_PREFIX
from common.text import split_sentences
from rag.fallback import (
    AMC_TEMPLATES,
    FACT_TEMPLATES,
    clean_fact_value,
    fact_answer,
    fallback_answer,
    glossary_answer,
)
from tests.fakes import fact_chunk, hit, make_prep, section_chunk

MID, ELSS, AMC = "hdfc-mid-cap", "hdfc-elss", "hdfc-amc"
MID_NAME = "HDFC Mid Cap Fund Direct Growth"
ELSS_NAME = "HDFC ELSS Tax Saver Fund Direct Plan Growth"
AMC_NAME = "HDFC Mutual Fund"

# (page, fact, value as stored, the sentence an answer should read as). All values are synthetic.
CASES = [
    (MID, "expense_ratio", "9.99%", f"The expense ratio of {MID_NAME} is 9.99%."),
    (
        MID,
        "exit_load",
        "Exit load of 7% if redeemed within 9 months.",
        f"The exit load of {MID_NAME} is 7% if redeemed within 9 months.",
    ),
    (ELSS, "exit_load", "Nil", f"The exit load of {ELSS_NAME} is Nil."),
    (MID, "min_sip", "₹777", f"The minimum SIP amount for {MID_NAME} is ₹777."),
    (
        MID,
        "min_lumpsum",
        "₹777",
        f"The minimum lumpsum investment in {MID_NAME} is ₹777.",
    ),
    (ELSS, "lock_in", "3 years", f"The lock-in period of {ELSS_NAME} is 3 years."),
    (MID, "riskometer", "Very High", f"The riskometer rating of {MID_NAME} is Very High."),
    (
        MID,
        "benchmark",
        "SYNTHETIC Midcap 150 Total Return Index",
        f"The benchmark of {MID_NAME} is SYNTHETIC Midcap 150 Total Return Index.",
    ),
    (
        MID,
        "fund_manager",
        "Alex Example, Sam Sample",
        f"The fund manager(s) of {MID_NAME}: Alex Example, Sam Sample.",
    ),
    (
        MID,
        "aum",
        "₹1,23,456.78 Cr",
        f"The fund size (AUM) of {MID_NAME} is ₹1,23,456.78 Cr.",
    ),
    (
        AMC,
        "aum",
        "₹9,99,999.99 Cr",
        f"The total AUM of {AMC_NAME} is ₹9,99,999.99 Cr (as of the end of the last quarter).",
    ),
    (AMC, "incorporation_date", "10 Dec 1999", f"{AMC_NAME} was incorporated on 10 Dec 1999."),
    (
        AMC,
        "sponsor",
        "Synthetic Ltd., Example Holdings",
        f"The sponsor of {AMC_NAME} is Synthetic Ltd., Example Holdings.",
    ),
    (
        AMC,
        "trustee",
        "Synthetic Trustee Company Ltd",
        f"The trustee of {AMC_NAME} is Synthetic Trustee Company Ltd.",
    ),
    (
        AMC,
        "managing_director",
        "Mr. Jane Synthetic",
        f"The managing director of {AMC_NAME} is Mr. Jane Synthetic.",
    ),
    (
        AMC,
        "ceo",
        "Jane Synthetic(Chief Executive Officer)",
        f"The CEO of {AMC_NAME} is Jane Synthetic.",
    ),
    (
        AMC,
        "cio",
        "Head – Equities: Alex Example, Head – Fixed Income: Sam Sample",
        f"The CIO of {AMC_NAME}: Head – Equities: Alex Example, Head – Fixed Income: Sam Sample.",
    ),
    (
        AMC,
        "compliance_officer",
        "Ms. Sample Name",
        f"The compliance officer of {AMC_NAME} is Ms. Sample Name.",
    ),
    (
        AMC,
        "investor_service_officer",
        "Mr. Other Name",
        f"The investor service officer of {AMC_NAME} is Mr. Other Name.",
    ),
    (
        AMC,
        "address",
        '"Synthetic House", 2nd Floor, Example Marg, Mumbai 400001',
        f'The address of {AMC_NAME} is "Synthetic House", 2nd Floor, Example Marg, Mumbai 400001.',
    ),
]


def answer_for(page: str, key: str, value: str) -> str | None:
    return fact_answer(make_prep(fact_keys=[key]), [hit(fact_chunk(page, key, value))])


@pytest.mark.parametrize(("page", "key", "value", "sentence"), CASES, ids=lambda v: str(v)[:24])
def test_each_fact_reads_as_one_sentence(page: str, key: str, value: str, sentence: str):
    result = answer_for(page, key, value)
    assert result == sentence
    assert len(split_sentences(result)) == 1  # so up to three facts always fit in three sentences


def test_every_fact_that_can_be_stored_has_a_template():
    storable = (set(FACT_KEYS) | set(AMC_FACT_KEYS)) - {"launch_date"}  # never stored (Phase 1)
    assert set(FACT_TEMPLATES) == storable
    assert set(AMC_TEMPLATES) <= storable
    assert {case[1] for case in CASES} == storable  # and each one is exercised above


def test_every_template_takes_a_scheme_and_a_value_and_nothing_else():
    for key, template in {**FACT_TEMPLATES, **AMC_TEMPLATES}.items():
        assert template.count("{scheme}") == 1 and template.count("{value}") == 1, key
        assert template.format(scheme="S", value="V")  # no other placeholder to fill
        assert template.endswith(".") or template.endswith(").")


@pytest.mark.parametrize(
    ("key", "stored", "cleaned"),
    [
        ("exit_load", "Exit load of 1% if redeemed within 1 year.", "1% if redeemed within 1 year"),
        ("exit_load", "exit load of 1%", "1%"),
        ("exit_load", "Nil", "Nil"),
        (
            "exit_load",
            "Exit load for units in excess of 12% within 1 year",
            "Exit load for units in excess of 12% within 1 year",
        ),
        ("ceo", "Jane Synthetic(Chief Executive Officer)", "Jane Synthetic"),
        ("ceo", "Jane Synthetic (CEO)", "Jane Synthetic"),
        ("ceo", "Jane Synthetic", "Jane Synthetic"),
        ("expense_ratio", "  9.99%.  ", "9.99%"),
        ("sponsor", "Synthetic Ltd.", "Synthetic Ltd"),
        ("aum", "₹1,23,456.78 Cr", "₹1,23,456.78 Cr"),
    ],
)
def test_clean_fact_value(key: str, stored: str, cleaned: str):
    assert clean_fact_value(key, stored) == cleaned


def test_a_value_is_never_changed_beyond_that_so_figures_stay_exact():
    for _, key, value, _ in CASES:
        cleaned = clean_fact_value(key, value)
        assert set(cleaned) - set(value) == set()  # nothing added, only trimmed


def test_several_facts_are_answered_in_the_order_asked_up_to_three():
    chunks = [
        hit(fact_chunk(MID, "benchmark", "SYNTHETIC Midcap 150 Total Return Index")),
        hit(fact_chunk(MID, "riskometer", "Very High")),
        hit(fact_chunk(MID, "expense_ratio", "9.99%")),
        hit(fact_chunk(MID, "min_sip", "₹777")),
    ]
    asked = ["riskometer", "benchmark", "min_sip", "expense_ratio"]
    answer = fact_answer(make_prep(fact_keys=asked), chunks)
    sentences = split_sentences(answer)
    assert len(sentences) == 3
    assert [
        ("riskometer" in s.lower(), "benchmark" in s.lower(), "SIP" in s) for s in sentences
    ] == [
        (True, False, False),
        (False, True, False),
        (False, False, True),
    ]


def test_a_fact_that_was_not_asked_for_is_not_added():
    chunks = [
        hit(fact_chunk(MID, "expense_ratio", "9.99%")),
        hit(fact_chunk(MID, "min_sip", "₹777")),
    ]
    assert "SIP" not in fact_answer(make_prep(fact_keys=["expense_ratio"]), chunks)


def test_no_answer_when_the_fact_asked_for_has_no_chunk_or_nothing_was_asked():
    chunks = [hit(fact_chunk(MID, "expense_ratio", "9.99%"))]
    assert fact_answer(make_prep(fact_keys=["lock_in"]), chunks) is None
    assert fact_answer(make_prep(fact_keys=[]), chunks) is None
    assert fact_answer(make_prep(fact_keys=["expense_ratio"]), []) is None


def test_only_fact_chunks_with_a_stored_value_are_used():
    section = section_chunk(MID, "Expense ratio", "Some section text about 9.99%.")
    empty = fact_chunk(MID, "expense_ratio", "")
    assert fact_answer(make_prep(fact_keys=["expense_ratio"]), [hit(section), hit(empty)]) is None


def test_the_best_ranked_chunk_for_a_fact_wins():
    first = fact_chunk(MID, "expense_ratio", "9.99%")
    worse = fact_chunk(MID, "expense_ratio", "1.11%")
    answer = fact_answer(make_prep(fact_keys=["expense_ratio"]), [hit(first), hit(worse)])
    assert "9.99%" in answer and "1.11%" not in answer


# --- glossary entries ---------------------------------------------------------------------------


def glossary_chunk(term: str, body: str):
    return section_chunk(MID, f"{GLOSSARY_PREFIX} {term}", body)


def test_a_glossary_entry_is_quoted_with_its_term():
    chunk = glossary_chunk(
        "Exit load", "A fee paid on leaving a fund early. It is charged by the fund house."
    )
    assert glossary_answer([hit(chunk)]) == (
        "Exit load: A fee paid on leaving a fund early. It is charged by the fund house."
    )


def test_a_long_glossary_entry_is_cut_to_three_sentences_at_a_sentence_end():
    body = "One is first. Two is second. Three is third. Four is fourth."
    answer = glossary_answer([hit(glossary_chunk("Tax", body))])
    assert answer == "Tax: One is first. Two is second. Three is third."


def test_only_a_glossary_chunk_in_first_place_is_quoted():
    entry = hit(glossary_chunk("Tax", "A tax."))
    other = hit(section_chunk(MID, "Investment objective", "Growth."))
    assert glossary_answer([other, entry]) is None
    assert glossary_answer([hit(fact_chunk(MID, "expense_ratio", "9.99%"))]) is None
    assert glossary_answer([]) is None


def test_fallback_answer_picks_the_glossary_for_a_meaning_question_and_the_fact_otherwise():
    entry = hit(glossary_chunk("Exit load", "A fee paid on leaving early."))
    fact = hit(fact_chunk(MID, "exit_load", "Exit load of 7% if redeemed within 9 months."))
    meaning = make_prep(fact_keys=["exit_load"], definitional=True)
    figure = make_prep(fact_keys=["exit_load"], scheme_ids=[MID])
    assert fallback_answer(meaning, [entry, fact]) == "Exit load: A fee paid on leaving early."
    assert fallback_answer(figure, [entry, fact]).startswith("The exit load of HDFC Mid Cap")
    assert fallback_answer(make_prep(), [entry]) is None  # no fact asked, no meaning asked

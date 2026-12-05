"""Phase 7: personal data written out one character at a time ("A B C D E 1 2 3 4 F",
"9 8 7 6 5 4 3 2 1 0") is found, ordinary amounts, years and dates are not, and the new patterns
add no flag to any question this repository already holds.

The brief suggests scanning a copy of the text with its separators removed. These patterns are the
plain ones with separators allowed between their characters instead, so the browser can run them
too (they travel in /api/meta), word boundaries stay where they were, and numbers that are merely
next to each other ("100 200 300") are never joined into one."""

from __future__ import annotations

import json
import re
import time

import pytest

from common.models import ProcessedDoc
from config.settings import PROJECT_ROOT
from eval.demo import DEMO
from eval.golden import load_golden
from rag.guardrails import (
    PII_PATTERNS,
    PLAIN_PII_PATTERNS,
    SPELLED_PII_PATTERNS,
    scan_pii,
)
from tests.test_guardrails import PII_FOUND, PII_ORDINARY


def plain_kinds(text: str) -> tuple[str, ...]:
    """What the patterns that existed before this phase find in ``text``."""
    found: list[str] = []
    for pattern in PLAIN_PII_PATTERNS:
        flags = re.IGNORECASE if "i" in pattern.flags else 0
        if pattern.kind not in found and re.search(pattern.pattern, text[:10_000], flags):
            found.append(pattern.kind)
    return tuple(found)


# --- written out one character at a time ------------------------------------------------------

SPELLED = [
    # the brief's two examples
    ("A B C D E 1 2 3 4 F", "pan"),
    ("9 8 7 6 5 4 3 2 1 0", "phone"),
    # a PAN: every character apart, any of the separators, a few of them at once
    ("a-b-c-d-e-1-2-3-4-f", "pan"),
    ("A.B.C.D.E.1.2.3.4.F", "pan"),
    ("A_B_C_D_E_1_2_3_4_F", "pan"),
    ("A  B  C  D  E  1  2  3  4  F", "pan"),
    ("A - B - C - D - E - 1 - 2 - 3 - 4 - F", "pan"),
    ("my pan is A B C D E 1 2 3 4 F ok", "pan"),
    ("PAN: A B C D E 1 2 3 4 F.", "pan"),
    # a PAN in its three groups
    ("ABCDE 1234 F", "pan"),
    ("abcde-1234-f", "pan"),
    ("ABCDE_1234_F", "pan"),
    # a mobile number, a digit at a time
    ("9-8-7-6-5-4-3-2-1-0", "phone"),
    ("9.8.7.6.5.4.3.2.1.0", "phone"),
    ("9_8_7_6_5_4_3_2_1_0", "phone"),
    ("+91 9 8 7 6 5 4 3 2 1 0", "phone"),
    ("+91-9-8-7-6-5-4-3-2-1-0", "phone"),
    ("call me on 9 8 7 6 5 4 3 2 1 0 tonight", "phone"),
    # an Aadhaar number, a digit at a time
    ("1 2 3 4 5 6 7 8 9 0 1 2", "aadhaar"),
    ("my aadhaar is 2-3-4-5-6-7-8-9-0-1-2-3", "aadhaar"),
    # an account number, a digit at a time
    ("1 2 3 4 5 6 7 8 9", "account"),
    ("1-2-3-4-5-6-7-8-9-0-1-2-3-4", "account"),
    ("account number 1 2 3 4 5 6 7", "account"),
    ("a/c no 1 2 3 4 5 6", "account"),
    ("my acct is 9.8.7.6.5.4", "account"),
    # a one-time password, a digit at a time, either way round
    ("OTP is 4 8 2 9 1 3", "otp"),
    ("otp 4-8-2-9", "otp"),
    ("the otp: 4 8 2 9 1 3 7 8", "otp"),
    ("4 8 2 9 1 3 is my OTP", "otp"),
    ("4.8.2.9 otp", "otp"),
]


@pytest.mark.parametrize(("text", "kind"), SPELLED)
def test_personal_data_written_out_a_character_at_a_time_is_found(text, kind):
    result = scan_pii(text)
    assert result.hit and kind in result.kinds, (text, result)


@pytest.mark.parametrize(("text", "kind"), SPELLED)
def test_none_of_those_was_found_before_this_phase_unless_it_was_already_written_plain(text, kind):
    # a spelled-out number is a new find; "ABCDE 1234 F" and the like were not found either
    assert kind not in plain_kinds(text), text


def test_the_kinds_come_in_the_order_of_the_patterns_as_before():
    assert scan_pii("9 8 7 6 5 4 3 2 1 0").kinds == ("phone", "account")  # as "9876543210"
    assert scan_pii("9876543210").kinds == ("phone", "account")
    assert scan_pii("1 2 3 4 5 6 7 8 9 0 1 2").kinds == ("aadhaar", "account")


def test_the_result_still_names_kinds_and_never_the_values():
    result = scan_pii("A B C D E 1 2 3 4 F and 9 8 7 6 5 4 3 2 1 0")
    assert set(result.kinds) >= {"pan", "phone"} and set(vars(result)) == {"hit", "kinds"}
    assert "ABCDE" not in repr(result) and "9876" not in repr(result)


# --- what is not personal data ----------------------------------------------------------------

ORDINARY = [
    # amounts, as the brief names them
    "100 200 300",
    "100 200 300 400",
    "500 1000 2000",
    "SIP of Rs 5,00,000 for 12 months",
    "invest ₹10,000 per month for 15 years",
    "₹1,00,000 to ₹2,00,000",
    "exit load 1% within 1 year",
    # years, alone, in pairs, and three in a row
    "since 2013",
    "FY 2019-20",
    "2019 2020",
    "2019-2020",
    "between 2015 and 2020",
    "2019 2020 2021",
    "2018-2019-2020",
    "2020 2021 2022",
    # dates and versions and figures
    "04 Dec 2026",
    "04-12-2026",
    "04/12/2026",
    "2026-12-04",
    "10 Dec 1999",
    "0.73%",
    "NAV 231.60",
    "₹37,466.30 Cr",
    # short runs of small numbers, and single letters
    "1 2 3",
    "3 5 7 years",
    "top 5 10 funds",
    "a b c d e f g h",
    "I am to go to it",
    "hdfc 1 2 3 4",
    "Plan A B C",
    "HDFC Mid Cap Fund Direct Growth",
    "NIFTY Midcap 150 Total Return Index",
]


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_numbers_and_letters_are_not_personal_data(text):
    assert scan_pii(text).kinds == (), text


def test_three_years_in_a_row_are_not_an_aadhaar_number_but_a_number_that_looks_like_one_is():
    assert not scan_pii("2019 2020 2021").hit
    assert "aadhaar" in scan_pii("2012 3456 7890").kinds  # only the third group is not a year
    assert "aadhaar" in scan_pii("1234 5678 9012").kinds
    assert "aadhaar" in scan_pii("2019 2020 3456").kinds  # two years and something else


def test_the_old_tables_still_hold():
    for text, kind in PII_FOUND:
        assert kind in scan_pii(text).kinds, text
    for text in PII_ORDINARY:
        assert not scan_pii(text).hit, text


def test_a_run_of_single_digits_inside_other_words_is_found_where_it_stands():
    text = "please note 9 8 7 6 5 4 3 2 1 0 is my number thanks"
    assert "phone" in scan_pii(text).kinds
    assert scan_pii("version 1 2 3 4 5 6 7 8 9 of the page").kinds == ("account",)  # nine digits


def test_a_spelled_out_number_is_the_kind_its_length_makes_it_as_when_written_plain():
    # one digit short of a phone number, or of an Aadhaar number, is an account number
    for written, plain in (
        ("9 8 7 6 5 4 3 2 1", "987654321"),  # nine digits
        ("9-8-7-6-5-4-3-2-1", "987654321"),
        ("1 2 3 4 5 6 7 8 9 0 1", "12345678901"),  # eleven digits
        ("1-2-3-4-5-6-7-8-9-0-1", "12345678901"),
    ):
        assert scan_pii(written).kinds == scan_pii(plain).kinds == ("account",), written


# --- full-width digits, and characters that cannot be seen ------------------------------------

FOLDED = [
    ("９８７６５４３２１０", "phone"),  # ten full-width digits
    ("ＡＢＣＤＥ１２３４Ｆ", "pan"),
    ("1２3４5６7８9０1２", "aadhaar"),  # twelve digits, some of them full-width
    ("９ ８ ７ ６ ５ ４ ３ ２ １ ０", "phone"),  # full-width and written out apart
    # zero-width spaces, a word joiner, soft hyphens, a direction mark, a byte-order mark
    ("9\u200b8\u200b7\u200b6\u200b5\u200b4\u200b3\u200b2\u200b1\u200b0", "phone"),
    ("A\u200bB\u200bC\u200bD\u200bE\u20601234F", "pan"),
    ("my pan: ABCDE\u00ad1234\u00adF", "pan"),
    ("9876\u200f543210", "phone"),
    ("\ufeff9876543210", "phone"),
    ("jane\u200b.doe@example.com", "email"),
    ("jane.doe\uff20example.com", "email"),  # a full-width @
    ("OTP is 4\u200b8\u200b2\u200b9\u200b1\u200b3", "otp"),
    ("account number 1\u200b2\u200b3\u200b4\u200b5\u200b6\u200b7", "account"),
]
FOLDED_ORDINARY = [
    "１００ ２００ ３００",  # amounts in full-width digits
    "₹１，００，０００",
    "２０１９ ２０２０ ２０２１",  # three years
    "10\u200b0 20\u200b0 30\u200b0",  # invisible characters inside ordinary numbers
    "NIFTY\u200b Midcap\u200b 150",
    "ＨＤＦＣ Ｍｉｄ Ｃａｐ Ｆｕｎｄ",
    "5\u00b2 and 10\u00b3",  # superscripts fold to digits: "52 and 103"
]


@pytest.mark.parametrize(("text", "kind"), FOLDED)
def test_full_width_and_invisible_characters_cannot_hide_personal_data(text, kind):
    result = scan_pii(text)
    assert result.hit and kind in result.kinds, (text, result)


@pytest.mark.parametrize("text", FOLDED_ORDINARY)
def test_folding_does_not_make_ordinary_text_look_like_personal_data(text):
    assert scan_pii(text).kinds == (), text


def test_the_text_that_is_not_personal_data_is_not_changed_by_what_it_is_folded_from():
    # the result is the same kinds as for the plain text it folds to
    for folded, plain in (
        ("９８７６５４３２１０", "9876543210"),
        ("ＡＢＣＤＥ１２３４Ｆ", "ABCDE1234F"),
        ("9\u200b8\u200b7\u200b6\u200b5\u200b4\u200b3\u200b2\u200b1\u200b0", "9876543210"),
        ("jane\uff20example.com", "jane@example.com"),
    ):
        assert scan_pii(folded).kinds == scan_pii(plain).kinds, folded


def test_the_scan_reads_at_most_the_limit_even_when_folding_makes_the_text_longer():
    from rag.guardrails import MAX_SCAN_CHARS

    # One character that folds into eighteen. Six hundred of them, and then a PAN, is under the
    # limit as typed and far over it once folded, so the PAN is not read: the bound is on the
    # work, and nothing is sent on either way (the pipeline cuts a question to 300 characters
    # before the retriever or the model sees it).
    text = "\ufdfa" * 600 + " ABCDE1234F"
    assert len(text) < MAX_SCAN_CHARS
    assert not scan_pii(text).hit
    assert scan_pii("\ufdfa" * 100 + " ABCDE1234F").hit  # within the limit once folded: found


def test_folding_a_very_long_message_costs_no_more_than_cutting_it_first():
    started = time.perf_counter()
    for _ in range(20):
        scan_pii("\ufdfa" * 1_000_000)  # eighteen million characters, if it were folded whole
    assert time.perf_counter() - started < 1.0


# --- nothing else in the repository is newly flagged ------------------------------------------

DOCS = [
    ProcessedDoc.model_validate_json(path.read_text(encoding="utf-8"))
    for path in sorted((PROJECT_ROOT / "data" / "processed").glob("*.json"))
]


def all_questions() -> list[str]:
    golden = [item.question for item in load_golden()]
    retrieval = [
        json.loads(line)["query"]
        for line in (PROJECT_ROOT / "eval" / "retrieval_golden.jsonl")
        .read_text("utf-8")
        .splitlines()
        if line.strip()
    ]
    return [*golden, *retrieval, *(demo.prompt for demo in DEMO), *PII_ORDINARY, *ORDINARY]


def page_sentences() -> list[str]:
    pieces: list[str] = []
    for doc in DOCS:
        texts = [value for value in doc.facts.values() if value] + [s.text for s in doc.sections]
        for text in texts:
            pieces.append(text)
            pieces += [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n", text) if part.strip()]
    return pieces


def test_the_spelled_out_patterns_add_no_flag_to_any_question_the_repository_holds():
    questions = all_questions()
    assert len(questions) > 200
    newly_flagged = [q for q in questions if scan_pii(q).kinds != plain_kinds(q)]
    assert newly_flagged == []


def test_nor_to_any_sentence_the_loaded_pages_themselves_contain():
    # someone may paste a sentence from a page into the box
    sentences = page_sentences()
    assert len(sentences) > 100
    newly_flagged = [s[:80] for s in sentences if scan_pii(s).kinds != plain_kinds(s)]
    assert newly_flagged == []


def test_the_golden_personal_data_questions_are_the_only_golden_ones_flagged():
    flagged = {item.id for item in load_golden() if scan_pii(item.question).hit}
    assert flagged == {item.id for item in load_golden() if item.category == "pii"}


# --- one set of patterns for the server and the page ------------------------------------------


def test_the_spelled_out_patterns_are_plain_data_for_the_page_too():
    assert len(PII_PATTERNS) == len(PLAIN_PII_PATTERNS) + len(SPELLED_PII_PATTERNS) == 16
    for pattern in SPELLED_PII_PATTERNS:
        assert set(pattern.as_dict()) == {"kind", "pattern", "flags"}
        assert set(pattern.flags) <= {"i"}
        re.compile(pattern.pattern, re.IGNORECASE if "i" in pattern.flags else 0)
        assert pattern.kind in {"pan", "phone", "aadhaar", "account", "otp"}
    assert PII_PATTERNS[: len(PLAIN_PII_PATTERNS)] == PLAIN_PII_PATTERNS  # the old ones come first


# --- hostile input ----------------------------------------------------------------------------


def test_scanning_stays_fast_on_input_built_to_make_the_new_patterns_work_hard():
    hostile = [
        "9 " * 100_000,
        "9-" * 100_000,
        "A " * 100_000,
        "1 2 3 4 " * 25_000,
        "A1 " * 50_000,
        "otp " + "1 " * 100_000,
        "1 " * 100_000 + "otp",
        "account " + "1 " * 100_000,
        "1" + " " * 100_000 + "2",
        "A_1_" * 50_000,
        "9\u200b" * 100_000,  # invisible characters
        "\ufdfa" * 100_000,  # one character that folds into eighteen
        "\uff19 " * 100_000,  # full-width digits, written apart
    ]
    started = time.perf_counter()
    for text in hostile:
        scan_pii(text)
    assert time.perf_counter() - started < 2.0

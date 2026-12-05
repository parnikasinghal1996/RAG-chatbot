"""Shared text helpers: the sentence splitter never breaks on decimals, abbreviations or
initials, and query normalisation turns a question into plain lowercase words."""

from __future__ import annotations

import pytest

from common.text import normalize_query, split_sentences


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "The fee is 0.77% per year. It is charged daily.",
            ["The fee is 0.77% per year.", "It is charged daily."],
        ),
        (
            "Minimum is Rs. 100 per SIP. Lock-in is 3 years.",
            ["Minimum is Rs. 100 per SIP.", "Lock-in is 3 years."],
        ),
        (
            "Use a fund, e.g. an ELSS fund. Done.",
            ["Use a fund, e.g. an ELSS fund.", "Done."],
        ),
        (
            "Mr. Setalvad manages it. He joined in 2003.",
            ["Mr. Setalvad manages it.", "He joined in 2003."],
        ),
        (
            "Tax of 12.5% applies above Rs 1.25 lakh. See below.",
            ["Tax of 12.5% applies above Rs 1.25 lakh.", "See below."],
        ),
        ("What is it? A fund! Yes.", ["What is it?", "A fund!", "Yes."]),
        ("H. T. Parekh Marg is the address.", ["H. T. Parekh Marg is the address."]),
        ("It is (as per SEBI). Next one.", ["It is (as per SEBI).", "Next one."]),
        ('He said "stop." Then left.', ['He said "stop."', "Then left."]),
        (
            "Step 1. Log in. Step 2. Upload documents.",
            ["Step 1.", "Log in.", "Step 2.", "Upload documents."],
        ),
        (
            "Fees apply (approx. 0.5%). Pay in advance.",
            ["Fees apply (approx. 0.5%).", "Pay in advance."],
        ),
        (
            "The AUM is ₹100 Cr. ₹50 Cr was added.",
            ["The AUM is ₹100 Cr.", "₹50 Cr was added."],
        ),
        ("Wait... Then go.", ["Wait...", "Then go."]),
        ("min. 5 years. Max. 10 years.", ["min. 5 years.", "Max. 10 years."]),
        ("One.   Two.\nThree.", ["One.", "Two.", "Three."]),
    ],
)
def test_split_sentences(text: str, expected: list[str]):
    assert split_sentences(text) == expected


def test_a_lowercase_word_after_a_period_does_not_start_a_sentence():
    assert split_sentences("Version 2.0 is out. also fine") == ["Version 2.0 is out. also fine"]


def test_text_without_a_terminator_is_one_sentence_and_blank_text_is_none():
    assert split_sentences("just some text") == ["just some text"]
    assert split_sentences("") == []
    assert split_sentences("   \n  ") == []


def test_decimals_without_following_space_never_split():
    text = "Returns of 12.5% and 0.77% and 1.25.5 stay together"
    assert split_sentences(text) == [text]


def test_splitting_then_rejoining_loses_nothing():
    text = "The fund is large. It is old. See Rs. 100 (e.g. SIP). Done!"
    assert " ".join(split_sentences(text)) == text


# --- normalize_query --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Expense ratio of HDFC Mid Cap Fund?", "expense ratio of hdfc mid cap fund"),
        ("  ELSS\tlock-in\n period  ", "elss lock in period"),  # whitespace collapses
        ("ELSS lock-in?", "elss lock in"),
        ("ELSS lock in?", "elss lock in"),  # the two spellings agree
        ("ELSS lock\u2013in", "elss lock in"),  # en dash
        ("What's the exit load?", "what is the exit load"),
        ("WHAT\u2019S an expense ratio", "what is an expense ratio"),  # typographic apostrophe
        ("whats exit load", "what is exit load"),
        ("somewhat's odd", "somewhat odd"),  # only the word "what" is rewritten
        ("HDFC's expense ratio", "hdfc expense ratio"),  # possessives vanish without a gap
        ("don\u2019t know", "dont know"),
        ("Is the TER 0.77%?", "is the ter 0 77%"),  # the percent sign survives
        ("mid-cap/large-cap", "mid cap large cap"),
        ("SIP \u20b9500 (monthly)", "sip 500 monthly"),
        ("\uff25\uff2c\uff33\uff33", "elss"),  # full-width capitals fold to plain ones
        ("\ufb01nd the fund", "find the fund"),  # ligature
        ("Sec 80C", "sec 80c"),
        ("", ""),
        ("   \t\n ", ""),
        ("!!! ??? ...", ""),
    ],
)
def test_normalize_query(raw: str, expected: str):
    assert normalize_query(raw) == expected


def test_normalize_query_keeps_letters_and_marks_of_other_scripts_readable():
    # Hindi: the vowel signs are combining marks, which must not be treated as punctuation.
    assert normalize_query("\u092d\u093e\u0930\u0924 \u0915\u0940 \u0915\u0940\u092e\u0924?") == (
        "\u092d\u093e\u0930\u0924 \u0915\u0940 \u0915\u0940\u092e\u0924"
    )
    assert normalize_query("Caf\u00e9 r\u00e9sum\u00e9") == "caf\u00e9 r\u00e9sum\u00e9"


@pytest.mark.parametrize(
    "raw", ["", "\x00", "\U0001f600 \U0001f4b0", "a" * 100_000, "\u0130stanbul", "\u200b\u200d"]
)
def test_normalize_query_never_raises_and_returns_clean_text(raw: str):
    result = normalize_query(raw)
    assert result == " ".join(result.split())  # no leading, trailing or doubled spaces
    assert result == result.lower() or "\u0307" in result  # Turkish dotted I keeps its mark


def test_normalize_query_is_idempotent():
    for raw in ["What's the Exit-Load of HDFC's fund?", "0.77% TER", "ELSS lock-in"]:
        once = normalize_query(raw)
        assert normalize_query(once) == once

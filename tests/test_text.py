"""Shared sentence splitter: never breaks on decimals, abbreviations or initials."""

from __future__ import annotations

import pytest

from common.text import split_sentences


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

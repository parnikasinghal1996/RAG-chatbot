"""Phase 6: what a browser may send (``app/schemas.py``)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas import ChatRequest, ChatResponse, chat_request_model, clean_message
from common.models import ChatResponse as ModelsChatResponse


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        ("Expense ratio of HDFC Mid Cap Fund?", "Expense ratio of HDFC Mid Cap Fund?"),
        ("  padded  ", "padded"),
        ("two\nlines", "two lines"),  # Shift+Enter in the box: the words must not run together
        ("tab\tseparated", "tab separated"),
        ("windows\r\nbreak", "windows  break"),  # the pipeline collapses what is left
        ("bell\x07 and null\x00 gone", "bell and null gone"),
        ("esc\x1b[31mcolour", "esc[31mcolour"),
        ("\x1fseparator\x1c", "separator"),  # a control character that is also whitespace
        ("rupee ₹ and emoji \U0001f600", "rupee ₹ and emoji \U0001f600"),
        ("Hindi नमस्ते", "Hindi नमस्ते"),
        (" non-breaking ", "non-breaking"),  # whitespace at the ends goes
        ("\x00\x01\x02", ""),
        ("", ""),
    ],
)
def test_clean_message(raw, cleaned):
    assert clean_message(raw) == cleaned


def test_a_message_is_cleaned_before_it_is_checked():
    assert ChatRequest(message=" \x00 hello\n").message == "hello"


def test_a_message_of_nothing_but_control_characters_is_empty_and_refused():
    with pytest.raises(ValidationError, match="must not be empty"):
        ChatRequest(message="\x00\n\t\x07")


@pytest.mark.parametrize("value", [None, 5, 1.5, ["a"], {"a": 1}, True])
def test_a_message_must_be_text(value):
    with pytest.raises(ValidationError, match="must be text"):
        ChatRequest(message=value)


def test_the_default_limit_is_three_hundred_characters():
    ChatRequest(message="a" * 300)
    with pytest.raises(ValidationError, match="at most 300 characters"):
        ChatRequest(message="a" * 301)


def test_the_limit_counts_what_is_left_after_cleaning():
    assert ChatRequest(message=" " * 50 + "a" * 300 + "\x00" * 50).message == "a" * 300
    with pytest.raises(ValidationError):
        ChatRequest(
            message="a" * 200 + "\x00" + "b" * 101
        )  # 301 once the control character is gone


def test_the_limit_counts_characters_not_bytes_or_code_units():
    ChatRequest(message="₹" * 300)  # 3 bytes each
    ChatRequest(message="\U0001f600" * 300)  # 4 bytes each, two UTF-16 units each


def test_a_model_can_be_made_for_any_limit_without_changing_the_default():
    small = chat_request_model(10)
    assert small(message="a" * 10).message == "a" * 10
    with pytest.raises(ValidationError, match="at most 10 characters"):
        small(message="a" * 11)
    ChatRequest(message="a" * 300)  # the base class keeps its own limit
    assert small.__name__ == "ChatRequest" and issubclass(small, ChatRequest)


def test_unknown_fields_are_refused():
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ChatRequest(message="hi", extra="x")


def test_the_response_model_is_the_contract_from_common_models():
    assert ChatResponse is ModelsChatResponse

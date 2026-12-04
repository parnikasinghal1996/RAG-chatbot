"""Shared text helpers (used by chunking in Phase 2 and by answer validation in Phase 5)."""

from __future__ import annotations

import re

# Words that end in a period without ending the sentence ("Rs. 100", "Mr. Setalvad", "e.g. ELSS").
_ABBREVIATIONS = frozenset(
    {
        "rs", "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "no", "nos", "vs",
        "approx", "min", "max", "sec", "fig", "viz", "ltd", "pvt", "inc", "co", "corp",
        "e.g", "i.e", "u.s", "a.m", "p.m",
    }
)  # fmt: skip

# A candidate boundary: terminal punctuation, optional closing quote or bracket, whitespace, and
# then something that can start a sentence (a capital letter, a digit or the rupee sign).
_BOUNDARY = re.compile(r"""([.!?]+)(["')\]]*)(\s+)(?=["'(\[]*[A-Z0-9₹])""")
_LAST_TOKEN = re.compile(r"(\S+)$")


def _is_abbreviation(text_before_period: str) -> bool:
    match = _LAST_TOKEN.search(text_before_period)
    if match is None:
        return False
    token = match.group(1).lstrip("(\"'[").lower()
    if token in _ABBREVIATIONS:
        return True
    # A single letter is an initial ("H. T. Parekh Marg"), not the end of a sentence.
    return len(token) == 1 and token.isalpha()


def split_sentences(text: str) -> list[str]:
    """Split ``text`` into sentences without breaking on decimals or common abbreviations.

    A boundary needs ``.``, ``!`` or ``?`` followed by whitespace and a capital letter, digit or
    rupee sign. ``0.77%`` and ``1.25 lakh`` have no whitespace after the period, so they never
    split. ``Rs. 100``, ``Mr. Setalvad``, ``e.g. an ELSS fund`` and initials are protected.
    """
    sentences: list[str] = []
    start = 0
    for match in _BOUNDARY.finditer(text):
        terminal = match.group(1)
        if terminal == "." and _is_abbreviation(text[: match.start(1)]):
            continue
        sentences.append(text[start : match.end(2)])
        start = match.end(3)
    sentences.append(text[start:])
    return [sentence.strip() for sentence in sentences if sentence.strip()]

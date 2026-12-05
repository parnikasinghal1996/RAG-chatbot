"""Shared text helpers: sentence splitting (Phase 2 chunking, Phase 5 answer validation) and
question normalisation (Phase 4 query preparation and the alias file)."""

from __future__ import annotations

import re
import unicodedata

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


# "what's" and "whats" both mean "what is"; they must survive punctuation stripping as one phrase.
_WHAT_IS = re.compile(r"\bwhat(?:['\u2019]s|s)\b")
_POSSESSIVE = re.compile(r"['\u2019]s\b")  # "hdfc's expense ratio" -> "hdfc expense ratio"
_APOSTROPHES = re.compile(r"['\u2019\u2018`\u00b4]")  # "don't" -> "dont": no stray one-letter words


def normalize_query(text: str) -> str:
    """Reduce a question to lowercase plain words, so alias phrases can be found in it.

    Unicode is folded to its compatibility form and lowercased; ``what's`` becomes ``what is``;
    possessives and apostrophes disappear without leaving a gap; every other character that is
    not a letter, a digit or ``%`` becomes a space (so ``lock-in`` and ``lock in`` agree and
    ``0.77%`` keeps its percent sign); runs of whitespace collapse. Letters of any script and
    their combining marks are kept, so non-English text is left readable rather than mangled.
    The result has single spaces between words and no leading or trailing space.
    """
    text = unicodedata.normalize("NFKC", text).lower()
    text = _WHAT_IS.sub("what is", text)
    text = _POSSESSIVE.sub("", text)
    text = _APOSTROPHES.sub("", text)
    kept = (
        char if char.isalnum() or char == "%" or unicodedata.category(char).startswith("M") else " "
        for char in text
    )
    return " ".join("".join(kept).split())

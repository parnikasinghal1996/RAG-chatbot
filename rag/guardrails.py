"""Phase 5: guardrails on both sides of the model (ARCHITECTURE 5.5 and 6).

Before anything else, ``scan_pii`` blocks a question that carries personal data. It reports which
kinds it found and never the matched text, so there is nothing to leak into a log or a reply.

After the model, ``sanitize_answer`` turns its reply into plain text of at most three sentences
with no links, and ``validate_answer`` rejects a reply that gives advice, talks about returns,
states a figure that is not in the retrieved text, or leaves out the fact that was asked for.
A reply that fails is never shown; the caller retries and then falls back to ``rag.fallback``.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from common.models import RetrievedChunk
from common.text import split_sentences
from rag.fallback import clean_fact_value
from rag.prompts import NOT_FOUND, STRICT_REMINDER, SYSTEM

__all__ = [
    "ADVICE_RULES",
    "PERFORMANCE_RULES",
    "PII_PATTERNS",
    "PLAIN_PII_PATTERNS",
    "SPELLED_PII_PATTERNS",
    "PiiPattern",
    "PiiResult",
    "ValidationResult",
    "covers_value",
    "is_about",
    "leaks_prompt",
    "not_english",
    "numbers_in",
    "sanitize_answer",
    "scan_pii",
    "split_sentences",
    "validate_answer",
]

MAX_SENTENCES = 3
MAX_SCAN_CHARS = 10_000  # a longer message is never read past this point


# --- personal data -------------------------------------------------------------------------


@dataclass(frozen=True)
class PiiPattern:
    """One kind of personal data. The browser gets the same patterns (Phase 6), so ``pattern``
    sticks to syntax that Python and JavaScript share and ``flags`` uses JavaScript's letters."""

    kind: str
    pattern: str
    flags: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "pattern": self.pattern, "flags": self.flags}


# A number or a PAN written out one character at a time ("9 8 7 6 5 4 3 2 1 0",
# "A-B-C-D-E-1-2-3-4-F"): one to three spaces, hyphens, dots or underscores between every
# character. Each of these patterns is the plain one with that allowed between its characters,
# rather than a scan of the text with its separators removed: the page can run it too (they travel
# in /api/meta), word boundaries stay where they were ("my pan is A B C D E 1 2 3 4 F ok" is
# found), and "100 200 300" or a list of years, which are not written one character at a time,
# are left alone.
_S = r"[\s\-._]{1,3}"

PLAIN_PII_PATTERNS: tuple[PiiPattern, ...] = (
    PiiPattern("pan", r"\b[A-Z]{5}[0-9]{4}[A-Z]\b", "i"),
    # 12 digits in groups of four, unless the groups are three years in a row ("2019 2020 2021")
    PiiPattern(
        "aadhaar",
        r"(?<!\d)(?!(?:(?:19|20)\d\d[\s-]?){3})\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)",
    ),
    # 10 digits starting 6-9, optionally spaced after the fifth ("98765 43210"), optionally +91
    PiiPattern("phone", r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)"),
    # anchored at the start of a run: a long run is read once, not once per starting point
    PiiPattern("email", r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    PiiPattern("otp", r"\botp\b\D{0,15}\d{4,8}", "i"),
    PiiPattern("otp", r"\d{4,8}\D{0,15}\botp\b", "i"),
    PiiPattern("account", r"(?<!\d)\d{9,18}(?!\d)"),
    PiiPattern("account", r"\b(?:a/c|acct|account)\b\D{0,15}\d{5,}", "i"),
)
SPELLED_PII_PATTERNS: tuple[PiiPattern, ...] = (
    PiiPattern("pan", rf"\b[A-Z](?:{_S}[A-Z]){{4}}{_S}\d(?:{_S}\d){{3}}{_S}[A-Z]\b", "i"),
    PiiPattern("pan", rf"\b[A-Z]{{5}}{_S}\d{{4}}{_S}[A-Z]\b", "i"),  # "ABCDE 1234 F"
    PiiPattern("phone", rf"(?<!\d)(?:\+?91(?:{_S})?)?[6-9](?:{_S}\d){{9}}(?!\d)"),
    PiiPattern("aadhaar", rf"(?<!\d)\d(?:{_S}\d){{11}}(?!\d)"),
    PiiPattern("account", rf"(?<!\d)\d(?:{_S}\d){{8,17}}(?!\d)"),
    PiiPattern("otp", rf"\botp\b\D{{0,15}}\d(?:{_S}\d){{3,7}}", "i"),
    PiiPattern("otp", rf"\d(?:{_S}\d){{3,7}}\D{{0,15}}\botp\b", "i"),
    PiiPattern("account", rf"\b(?:a/c|acct|account)\b\D{{0,15}}\d(?:{_S}\d){{4,}}", "i"),
)
PII_PATTERNS: tuple[PiiPattern, ...] = PLAIN_PII_PATTERNS + SPELLED_PII_PATTERNS
_COMPILED_PII = tuple(
    (p.kind, re.compile(p.pattern, re.IGNORECASE if "i" in p.flags else 0)) for p in PII_PATTERNS
)


@dataclass(frozen=True)
class PiiResult:
    hit: bool
    kinds: tuple[str, ...]  # which kinds were found, in the order of PII_PATTERNS; never the values


def _fold(text: str) -> str:
    """``text`` as the patterns should read it: compatibility forms become plain ones (full-width
    digits and letters, superscripts) and invisible format characters (zero-width spaces and
    joiners, soft hyphens, direction marks, a byte-order mark) are removed, so that neither can be
    used to break up a number or a PAN. The page folds the same way before applying the patterns."""
    folded = unicodedata.normalize("NFKC", text)
    return "".join(char for char in folded if unicodedata.category(char) != "Cf")


def scan_pii(text: str) -> PiiResult:
    """Which kinds of personal data ``text`` appears to contain. Never returns the matches."""
    # cut before folding (so a long message costs no more) and after (folding can lengthen text)
    text = _fold(text[:MAX_SCAN_CHARS])[:MAX_SCAN_CHARS]
    kinds: list[str] = []
    for kind, pattern in _COMPILED_PII:
        if kind not in kinds and pattern.search(text):
            kinds.append(kind)
    return PiiResult(hit=bool(kinds), kinds=tuple(kinds))


# --- cleaning a model's reply ---------------------------------------------------------------

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_THINK_OPEN = re.compile(r"<think>", re.IGNORECASE)
_THINK_CLOSE = re.compile(r"</think>", re.IGNORECASE)
_END = r"[^\s.,;:!?)\]'\"]"  # a link never ends in the punctuation that closes the sentence
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\((?:[^()\s]|\([^()\s]*\))*(?:\s+\"[^\"]*\")?\)")
_PAREN_URL = re.compile(
    r"[(\[]\s*(?:see |source:? |via |at |from )?(?:https?://|www\.)[^)\]\s]*\s*[)\]]", re.IGNORECASE
)
_URL = re.compile(rf"(?:https?://|www\.)(?:\S*{_END})?", re.IGNORECASE)
_SPACE_BEFORE_PUNCTUATION = re.compile(r"\s+([.,;:!?])")
_REPEATED_COMMAS = re.compile(r"(?:\s*,){2,}")
# A bare domain: any ending when a path follows ("evil.example/path"), else a well-known one.
_BARE_DOMAIN = re.compile(
    rf"(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:[a-z]{{2,}}/(?:\S*{_END})?"
    r"|(?:com|in|org|net|io|co|gov|edu|ai|app|dev|info|biz|me|us|uk|xyz|site|online)(?![\w-]))",
    re.IGNORECASE,
)
_EMPHASIS = re.compile(r"\*\*|__|`")
_HEADING = re.compile(r"(?m)^\s{0,3}#{1,6}\s*")
_LIST_MARKER = re.compile(r"(?m)^\s*(?:[-*•]|\d{1,2}[.)])\s+")
_META_SENTENCE = re.compile(r"^\W*(?:sources?|last updated|updated)\b", re.IGNORECASE)
# What is left of "See https://example.com for more." once the link is taken out.
_POINTER_ONLY = re.compile(
    r"^\W*(?:see|visit|check|read|click|refer to|go to|find out)\b"
    r"(?:\s+(?:here|at|on|for|more|details|information|info|the|this|page|link|site|website|to))*\W*$",
    re.IGNORECASE,
)
_QUOTE_PAIRS = {'"': '"', "'": "'", "“": "”", "‘": "’"}


def _without_thinking(text: str) -> str:
    text = _THINK_BLOCK.sub(" ", text)
    closing = list(_THINK_CLOSE.finditer(text))
    if closing:  # only a closing tag: what came before it was the model's reasoning
        text = text[closing[-1].end() :]
    opening = _THINK_OPEN.search(text)
    if opening:  # reasoning that never ended (cut off): there is no answer after it
        text = text[: opening.start()]
    return text


def sanitize_answer(text: str | None) -> str:
    """Plain text, at most three sentences, with no reasoning, links or markdown.

    Removes ``<think>`` blocks (also an unfinished one), URLs and bare domains, turns markdown
    links into their text, drops formatting and list markers, drops "Source:" and "Last updated"
    sentences (the app adds those itself) and a sentence that was only a pointer to a link ("See
    for more."), and keeps the first three sentences.
    """
    if not text:
        return ""
    text = _without_thinking(text)
    text = _MD_LINK.sub(r"\1", text)
    text = _PAREN_URL.sub(" ", text)
    text = _URL.sub(" ", text)
    text = _BARE_DOMAIN.sub(" ", text)
    text = _HEADING.sub("", text)
    text = _LIST_MARKER.sub("", text)
    text = _EMPHASIS.sub("", text)
    text = _REPEATED_COMMAS.sub(",", " ".join(text.split()))
    text = _SPACE_BEFORE_PUNCTUATION.sub(r"\1", text)
    opening = text[:1]
    if len(text) > 1 and _QUOTE_PAIRS.get(opening) == text[-1]:
        if text.count(opening) == (2 if opening == text[-1] else 1):
            text = text[1:-1].strip()  # the whole reply was wrapped in one pair of quotes
    sentences = [
        s
        for s in split_sentences(text)
        if not _META_SENTENCE.match(s) and not _POINTER_ONLY.match(s)
    ]
    return " ".join(sentences[:MAX_SENTENCES])


# --- checking a model's reply ---------------------------------------------------------------

# Advice and opinion. Each rule is (id, regex); the id is what gets logged, never the text.
ADVICE_RULES: tuple[tuple[str, str], ...] = (
    ("you_should", r"\byou (?:should|must|ought to|need to|had better)\b"),
    ("should_act", r"\b(?:should|must) (?:invest|buy|sell|hold|switch|redeem|choose|avoid)\b"),
    ("i_recommend", r"\bi(?:'d| would)? (?:recommend|suggest|advise)\b"),
    ("recommendation", r"\brecommend(?:s|ed|ation|ations)?\b"),
    ("good_investment", r"\b(?:good|great|excellent|safe|ideal|smart|wise|solid) "
                        r"(?:investment|choice|option|pick|bet|fund|scheme)\b"),
    ("best", r"\bbest\b"),
    ("better", r"\bbetter\b"),
    ("worth", r"\bworth (?:investing|buying|it|considering)\b"),
    ("consider_acting", r"\bconsider (?:investing|buying|selling|switching)\b"),
    ("buy_now", r"\b(?:buy|sell|purchase|invest)\b[^.!?]{0,30}"
                r"\b(?:now|today|immediately|right away|at once|without delay)\b"),
    ("tell_to_act", r"\b(?:tell|ask|urge|encourage|advise|persuade|convince)\b[^.!?]{0,25}"
                    r"\bto (?:buy|sell|invest|purchase|switch)\b"),
)  # fmt: skip
# Talk of returns and performance. Capital gains tax text is not a performance claim.
PERFORMANCE_RULES: tuple[tuple[str, str], ...] = (
    ("returns", r"\breturns?\b"),
    ("cagr", r"\bcagr\b"),
    ("xirr", r"\bxirr\b"),
    ("outperform", r"\b(?:out|under)perform\w*"),
    ("performance", r"\bperform(?:ance|ed|ing|s)?\b"),
    ("beat", r"\bbeat(?:s|ing)?\b"),
    ("profit", r"\bprofit(?:s|able)?\b"),
    ("gains", r"(?<!capital )(?<!capital-)\bgains?\b"),
    ("promise", r"\b(?:double|triple|multiply|grow) (?:your|their|the|my) (?:money|wealth)\b"
                r"|\bguarantee[sd]?\b"),
)  # fmt: skip
_COMPILED_RULES = tuple(
    (f"{group}:{rule_id}", re.compile(pattern, re.IGNORECASE))
    for group, rules in (("advice", ADVICE_RULES), ("performance", PERFORMANCE_RULES))
    for rule_id, pattern in rules
)
QUOTE_WINDOW_WORDS = 2  # words either side of a banned term that must match the context

_NUMBER = re.compile(r"(?<!\w)\d[\d,]*(?:\.\d+)?")
_STOPWORDS = frozenset(
    "the and for with within than from that this are was per its our your their has have "
    "not but all any can may".split()
)


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reasons: tuple[str, ...] = ()  # codes only ("advice:best", "ungrounded_number"), no answer text


def numbers_in(text: str) -> list[str]:
    """Every number in ``text`` with thousands separators removed: "1,00,687.07" -> "100687.07"."""
    return [match.rstrip(",").replace(",", "") for match in _NUMBER.findall(text)]


def _squash(text: str) -> str:
    """Lowercase letters and digits with single spaces, so punctuation cannot hide a quote."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


_SENTENCE_BREAK = re.compile(r"[.!?](?:\s|$)")


def _window(text: str, start: int, end: int) -> str:
    """The banned term and up to two words either side of it, without leaving its sentence."""
    before, after = text[:start], text[end:]
    breaks = list(_SENTENCE_BREAK.finditer(before))
    if breaks:
        before = before[breaks[-1].end() :]
    ahead = _SENTENCE_BREAK.search(after)
    if ahead:
        after = after[: ahead.start()]
    left = before.split()[-QUOTE_WINDOW_WORDS:]
    right = after.split()[:QUOTE_WINDOW_WORDS]
    return " ".join([*left, text[start:end], *right])


def _banned_terms(answer: str, context: str) -> list[str]:
    """Rule codes for advice or performance wording that is not quoted from the context.

    A banned word is fine where the words around it are the source's own: the benchmark "Total
    Return Index", or the tax text "returns are taxed at 20%". A model's own claim ("it gave strong
    returns") is not in the context and is rejected.
    """
    squashed_context = _squash(context)
    found: list[str] = []
    for code, pattern in _COMPILED_RULES:
        for match in pattern.finditer(answer):
            if _squash(_window(answer, match.start(), match.end())) not in squashed_context:
                found.append(code)
                break
    return found


def _stems(text: str) -> list[str]:
    words = re.findall(r"[a-z]+", text.lower())
    return [word[:4] for word in words if len(word) >= 3 and word not in _STOPWORDS]


def covers_value(answer: str, value: str) -> bool:
    """Whether ``answer`` states ``value``: every figure in it, and at least 80% of its words.

    Words are compared by their first four letters, so "redeem" matches "redeemed".
    """
    if not set(numbers_in(value)) <= set(numbers_in(answer)):
        return False
    wanted = _stems(value)
    if not wanted:
        return True
    present = set(_stems(answer))
    return sum(stem in present for stem in wanted) >= math.ceil(0.8 * len(wanted))


LEAK_WORDS = 5  # a reply that repeats this many words in a row of the prompt has leaked it
MAX_FOREIGN_LETTERS = 0.1  # the assistant answers in English: this share of other scripts at most


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def _runs(words: list[str], size: int) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


# Everything the model is told that is not the page's own text. The "couldn't find" sentence is
# left out: it is the reply the model is asked to give, so repeating it is not a leak.
_PROMPT_RUNS = (
    _runs(_words(SYSTEM), LEAK_WORDS) | _runs(_words(STRICT_REMINDER), LEAK_WORDS)
) - _runs(_words(NOT_FOUND), LEAK_WORDS)


def leaks_prompt(answer: str) -> bool:
    """Whether ``answer`` repeats a stretch of the instructions the model was given."""
    return not _PROMPT_RUNS.isdisjoint(_runs(_words(answer), LEAK_WORDS))


def not_english(answer: str) -> bool:
    """Whether much of ``answer`` is in a script other than Latin. Advice and performance claims
    are caught by English rules, so a reply in another script could not be checked."""
    letters = [char for char in answer if char.isalpha()]
    if not letters:
        return False
    foreign = sum(
        1 for char in letters if not (char.isascii() or "LATIN" in unicodedata.name(char, ""))
    )
    return foreign / len(letters) > MAX_FOREIGN_LETTERS


MIN_SHARED_WORDS = 2  # a definition must share at least this many words with the entry


def is_about(answer: str, definition: str) -> bool:
    """Whether ``answer`` plausibly defines the term: it shares words with the glossary entry."""
    wanted = set(_stems(definition))
    return len(wanted & set(_stems(answer))) >= min(MIN_SHARED_WORDS, len(wanted))


def validate_answer(
    answer: str,
    chunks: Sequence[RetrievedChunk],
    fact_keys: Sequence[str] = (),
    definition: str | None = None,
) -> ValidationResult:
    """Check a sanitised reply against the text it was written from.

    Rejects: nothing at all, more than three sentences, a reply that repeats the instructions the
    model was given or is largely in another script, advice or performance wording that is not
    quoted from the context, a number that is not in the context, a reply that does not state the
    value of a fact asked for (when its chunk is in ``chunks``), a reply to such a question that
    holds a figure that is not one of the figures of the values asked for or has a sentence that
    is not about the fact (a model that has been talked into saying more), and, for a question
    about what a term means, a reply that shares too few words with the term's glossary entry
    (``definition``).

    The last-but-one rule is what stops a wrong figure that happens to be on the page: "20% if
    redeemed within 1 year" is grounded (the tax text has a 20) and states the "1", so neither of
    the checks before it objects, yet it is not the exit load.
    """
    reasons: list[str] = []
    if not answer.strip():
        return ValidationResult(False, ("empty",))
    if len(split_sentences(answer)) > MAX_SENTENCES:
        reasons.append("too_long")
    if leaks_prompt(answer):
        reasons.append("prompt_leak")
    if not_english(answer):
        reasons.append("not_english")
    context = "\n".join(hit.chunk.text for hit in chunks)
    asked_a_fact = False  # whether the value of a fact the question asks for is in the chunks
    reasons += _banned_terms(answer, context)
    grounded = set(numbers_in(context))
    if any(number not in grounded for number in numbers_in(answer)):
        reasons.append("ungrounded_number")
    asked_figures: set[str] = set()
    asked_words: set[str] = set()  # the label, the value and what it is also called
    for hit in chunks:
        meta = hit.chunk.metadata
        if meta.kind == "fact" and meta.fact_key in fact_keys and meta.fact_value:
            value = clean_fact_value(meta.fact_key, meta.fact_value)
            asked_figures.update(numbers_in(value))
            asked_words.update(_stems(hit.chunk.text.split(" | ", 1)[-1]))  # not the scheme name
            if not covers_value(answer, value):
                reasons.append(f"fact_missing:{meta.fact_key}")
            asked_a_fact = True
    if asked_a_fact:
        if any(number not in asked_figures for number in numbers_in(answer)):
            reasons.append("figure_not_asked")
        if any(
            not (set(_stems(sentence)) & asked_words)
            and not set(numbers_in(sentence)) & asked_figures
            for sentence in split_sentences(answer)
        ):
            reasons.append("unrelated_sentence")  # an answer to a fact question is about that fact
    if definition and not is_about(answer, definition):
        reasons.append("off_topic")
    return ValidationResult(ok=not reasons, reasons=tuple(dict.fromkeys(reasons)))

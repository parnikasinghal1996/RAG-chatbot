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
from collections.abc import Sequence
from dataclasses import dataclass

from common.models import RetrievedChunk
from common.text import split_sentences
from rag.fallback import clean_fact_value

__all__ = [
    "ADVICE_RULES",
    "PERFORMANCE_RULES",
    "PII_PATTERNS",
    "PiiPattern",
    "PiiResult",
    "ValidationResult",
    "covers_value",
    "is_about",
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


PII_PATTERNS: tuple[PiiPattern, ...] = (
    PiiPattern("pan", r"\b[A-Z]{5}[0-9]{4}[A-Z]\b", "i"),
    PiiPattern("aadhaar", r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)"),
    # 10 digits starting 6-9, optionally spaced after the fifth ("98765 43210"), optionally +91
    PiiPattern("phone", r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)"),
    # anchored at the start of a run: a long run is read once, not once per starting point
    PiiPattern("email", r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    PiiPattern("otp", r"\botp\b\D{0,15}\d{4,8}", "i"),
    PiiPattern("otp", r"\d{4,8}\D{0,15}\botp\b", "i"),
    PiiPattern("account", r"(?<!\d)\d{9,18}(?!\d)"),
    PiiPattern("account", r"\b(?:a/c|acct|account)\b\D{0,15}\d{5,}", "i"),
)
_COMPILED_PII = tuple(
    (p.kind, re.compile(p.pattern, re.IGNORECASE if "i" in p.flags else 0)) for p in PII_PATTERNS
)


@dataclass(frozen=True)
class PiiResult:
    hit: bool
    kinds: tuple[str, ...]  # which kinds were found, in the order of PII_PATTERNS; never the values


def scan_pii(text: str) -> PiiResult:
    """Which kinds of personal data ``text`` appears to contain. Never returns the matches."""
    text = text[:MAX_SCAN_CHARS]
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
    sentences (the app adds those itself), and keeps the first three sentences.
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
    sentences = [s for s in split_sentences(text) if not _META_SENTENCE.match(s)]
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
)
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

    Rejects: nothing at all, more than three sentences, advice or performance wording that is not
    quoted from the context, a number that is not in the context, a reply that does not state the
    value of a fact asked for (when its chunk is in ``chunks``), and, for a question about what a
    term means, a reply that shares too few words with the term's glossary entry (``definition``).
    """
    reasons: list[str] = []
    if not answer.strip():
        return ValidationResult(False, ("empty",))
    if len(split_sentences(answer)) > MAX_SENTENCES:
        reasons.append("too_long")
    context = "\n".join(hit.chunk.text for hit in chunks)
    reasons += _banned_terms(answer, context)
    grounded = set(numbers_in(context))
    if any(number not in grounded for number in numbers_in(answer)):
        reasons.append("ungrounded_number")
    for hit in chunks:
        meta = hit.chunk.metadata
        if meta.kind == "fact" and meta.fact_key in fact_keys and meta.fact_value:
            if not covers_value(answer, clean_fact_value(meta.fact_key, meta.fact_value)):
                reasons.append(f"fact_missing:{meta.fact_key}")
    if definition and not is_about(answer, definition):
        reasons.append("off_topic")
    return ValidationResult(ok=not reasons, reasons=tuple(dict.fromkeys(reasons)))

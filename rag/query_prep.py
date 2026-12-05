"""Phase 4: read a question (ARCHITECTURE 5.4). ``prepare`` is a pure function of the text.

It works out which scheme the question names, which facts it asks for, whether it only asks what
a term means, and whether it cannot be answered without a follow-up. It also builds the text that
is embedded. It never calls a model and never raises, so every question gets a ``QueryPrep``.

Which page a question is about (``target_source_id``) follows from what it names and asks for:

- Facts that only the AMC page has (CEO, sponsor, trustee, ...) are answered from the AMC page,
  even if a scheme is named too: the scheme has no such fact.
- Otherwise one named scheme means that scheme's page.
- A fund house named with no scheme means the AMC page, but only if every fact asked for exists
  there. "AUM of HDFC Mutual Fund" does; "expense ratio of HDFC Mutual Fund" needs a scheme, so it
  is a clarify.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from common.models import AMC_FACT_KEYS, FACT_KEYS, ClarifyReason, QueryPrep
from common.text import normalize_query
from config.aliases import Aliases, load_aliases
from ingest.sources import SOURCES

AMC_ID: str = next(source.id for source in SOURCES.values() if source.page_type == "amc")
AMC_KEYS = frozenset(AMC_FACT_KEYS)  # facts the AMC page has ("aum" there is the AMC's total)
AMC_ONLY_KEYS = AMC_KEYS - frozenset(FACT_KEYS)  # facts only the AMC page has

# "what is the exit load?" asks for a figure; "what is exit load?" asks for a meaning.
_FIGURE_OPENERS = frozenset({"what is", "what are"})


# --- finding phrases in normalised text -------------------------------------------------


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    payload: str  # whatever the matched phrase stands for (a scheme id, a fact key, ...)


def _ends_a_word(text: str, index: int) -> bool:
    return index == len(text) or text[index] == " "


def _occurrences(text: str, phrase: str) -> Iterator[tuple[int, int]]:
    """Where ``phrase`` occurs in ``text`` as whole words (normalised text has single spaces).

    One plural "s" after the phrase is tolerated and included in the span: "exit loads",
    "expenses" and "mid caps" match, while "elssss" and "midcapx" do not.
    """
    start = text.find(phrase)
    while start != -1:
        end = start + len(phrase)
        if start == 0 or text[start - 1] == " ":
            if _ends_a_word(text, end):
                yield start, end
            elif text[end] == "s" and _ends_a_word(text, end + 1):
                yield start, end + 1
        start = text.find(phrase, start + 1)


def contains_phrase(text: str, phrase: str) -> bool:
    """Whether the normalised ``text`` contains the normalised ``phrase`` as whole words."""
    return bool(phrase) and next(_occurrences(text, phrase), None) is not None


def match_phrases(text: str, phrases: Iterable[tuple[str, str]]) -> list[Match]:
    """Whole-word matches of ``(phrase, payload)`` pairs, without overlaps, in order of appearance.

    Longer phrases claim their words first, and a shorter phrase cannot reuse them. That is what
    keeps "total expense ratio" from also reporting "expense ratio", and "assets managed by"
    from also reporting "managed by". Equal-length phrases are tried in the order given.
    """
    taken: list[tuple[int, int]] = []
    found: list[Match] = []
    for phrase, payload in sorted(phrases, key=lambda pair: len(pair[0]), reverse=True):
        for start, end in _occurrences(text, phrase):
            if any(start < taken_end and taken_start < end for taken_start, taken_end in taken):
                continue
            taken.append((start, end))
            found.append(Match(start, end, payload))
    return sorted(found, key=lambda match: match.start)


def _unique(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(items))


# --- what a question names and asks for -------------------------------------------------


def detect_schemes(normalized: str, aliases: Aliases) -> list[str]:
    """Scheme ids named in the question, in order of appearance, without repeats."""
    phrases = [(p, sid) for sid, group in aliases.schemes.items() for p in group]
    return _unique(m.payload for m in match_phrases(normalized, phrases))


def detect_amc(normalized: str, aliases: Aliases) -> bool:
    """Whether the fund house itself is named."""
    return bool(match_phrases(normalized, [(p, AMC_ID) for p in aliases.amc]))


def detect_fact_keys(normalized: str, aliases: Aliases) -> list[str]:
    """Fact keys the question asks for, in order of appearance, without repeats.

    Scheme and AMC keywords are read together, longest first, each word used once, so a fact is
    reported only for the words that are really about it.
    """
    phrases = [
        (keyword, key)
        for block in (aliases.facts, aliases.amc_facts)
        for key, spec in block.items()
        for keyword in spec.keywords
    ]
    return _unique(m.payload for m in match_phrases(normalized, phrases))


def asks_for_meaning(normalized: str, aliases: Aliases) -> bool:
    """Whether a definitional phrase is used ("what is", "define", "meaning", ...).

    "what is the ..." / "what are the ..." does not count: that asks for a figure.
    """
    phrases = [(phrase, phrase) for phrase in aliases.definitional]
    for match in match_phrases(normalized, phrases):
        following = normalized[match.end :].split()
        if match.payload in _FIGURE_OPENERS and following[:1] == ["the"]:
            continue
        return True
    return False


# --- which page, and whether to ask ------------------------------------------------------


def _target(scheme_ids: list[str], amc_mentioned: bool, fact_keys: list[str]) -> str | None:
    keys = set(fact_keys)
    if keys and keys <= AMC_ONLY_KEYS:
        return AMC_ID
    if len(scheme_ids) == 1:
        return scheme_ids[0]
    if not scheme_ids and amc_mentioned and keys <= AMC_KEYS:
        return AMC_ID
    return None


def target_source_id(prep: QueryPrep) -> str | None:
    """The page this question is about, or None when it does not single one out."""
    return _target(prep.scheme_ids, prep.amc_mentioned, prep.fact_keys)


def _clarify(
    scheme_ids: list[str], amc_mentioned: bool, fact_keys: list[str], definitional: bool
) -> ClarifyReason | None:
    keys = set(fact_keys)
    if keys and keys <= AMC_ONLY_KEYS:
        return None  # only the AMC page has these, whatever else the question names
    if len(scheme_ids) > 1:
        return "multiple_schemes"
    if scheme_ids or definitional or not keys:
        return None
    if amc_mentioned and keys <= AMC_KEYS:
        return None  # e.g. the AMC's total AUM
    return "no_scheme"


def short_name(source_id: str) -> str:
    """'HDFC Mid Cap': the name people use, and the start of the page's full name.

    The full name ends in words that every chunk of the page repeats ("Direct Plan Growth",
    "Tax Saver Fund"), which would swamp the question's own words.
    """
    source = SOURCES[source_id]
    return f"HDFC {source.category}" if source.category else source.display_name


def _expand(normalized: str, fact_keys: list[str], target: str | None, aliases: Aliases) -> str:
    """The text that gets embedded: the page's short name, the labels of the facts asked, then
    the question.

    A fact chunk reads "<page> | <Label>: <value>" and a FAQ chunk's title often carries the
    page's name, so the same words in front of the question move it toward the chunk that
    answers it. Run through the real pipeline on the 152 golden questions (the answer chunk in
    the top three, fact and FAQ questions together, out of 93): the full scheme name in front
    scored 85, the short name 88, the labels alone 88 (but it loses a plain "What is the NAV of
    HDFC Flexi Cap Fund?"). The full name also put "tax" in front of an ELSS tax question and
    lost the tax section. With no page to search there is nothing to add.
    """
    if target is None or target not in SOURCES:
        return normalized
    page_type = "amc" if target == AMC_ID else "scheme"
    labels = [spec.label for key in fact_keys if (spec := aliases.fact_spec(key, page_type))]
    return " ".join([short_name(target), *labels, normalized])


# --- the entry point ---------------------------------------------------------------------


def prepare(query: str, aliases: Aliases | None = None) -> QueryPrep:
    """Read ``query``. Pure, and safe for any input, including empty or non-English text."""
    aliases = aliases or load_aliases()
    normalized = normalize_query(query)
    scheme_ids = detect_schemes(normalized, aliases)
    amc_mentioned = detect_amc(normalized, aliases)
    fact_keys = detect_fact_keys(normalized, aliases)
    # A question that names a scheme or the fund house wants that page's facts, not a glossary.
    definitional = asks_for_meaning(normalized, aliases) and not scheme_ids and not amc_mentioned
    target = _target(scheme_ids, amc_mentioned, fact_keys)
    return QueryPrep(
        normalized=normalized,
        expanded=_expand(normalized, fact_keys, target, aliases),
        scheme_ids=scheme_ids,
        amc_mentioned=amc_mentioned,
        fact_keys=fact_keys,
        definitional=definitional,
        clarify=_clarify(scheme_ids, amc_mentioned, fact_keys, definitional),
    )

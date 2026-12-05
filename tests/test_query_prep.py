"""Phase 4: reading a question. Expected values are written by hand from the rules in the brief
and in ``rag/query_prep.py``, not copied from what the code happens to return."""

from __future__ import annotations

import random
from pathlib import Path

import pytest
import yaml

from common.models import FACT_KEYS, QueryPrep
from common.text import normalize_query
from config.aliases import DEFAULT_PATH, load_aliases
from ingest.sources import SOURCES
from rag.query_prep import (
    AMC_ID,
    AMC_ONLY_KEYS,
    contains_phrase,
    match_phrases,
    prepare,
    short_name,
    target_source_id,
)

ALIASES = load_aliases()
LARGE, FLEXI, ELSS, MID = "hdfc-large-cap", "hdfc-flexi-cap", "hdfc-elss", "hdfc-mid-cap"


# --- schemes ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "schemes"),
    [
        ("Expense ratio of HDFC Large Cap Fund", [LARGE]),
        ("largecap exit load", [LARGE]),
        ("HDFC Large-Cap fund", [LARGE]),
        ("Minimum SIP for HDFC Flexi Cap Fund", [FLEXI]),
        ("flexicap benchmark", [FLEXI]),
        ("Flexi-Cap riskometer", [FLEXI]),
        ("HDFC Equity Fund minimum SIP", [FLEXI]),  # the Flexi Cap page's own URL calls it that
        ("hdfc equity exit load", [FLEXI]),
        ("ELSS lock-in", [ELSS]),
        ("HDFC Tax Saver fund", [ELSS]),
        ("taxsaver", [ELSS]),
        ("tax saving scheme", [ELSS]),
        ("is there a fund for section 80C?", [ELSS]),
        ("HDFC Mid Cap AUM", [MID]),
        ("midcap fund manager", [MID]),
        ("HDFC Mid-Cap Fund", [MID]),
        ("mid caps", [MID]),  # one plural s is tolerated
        ("elsss", [ELSS]),  # ...which is all "elsss" is
        # order of appearance, and no repeats
        ("mid cap versus large cap", [MID, LARGE]),
        ("large cap, flexicap and elss", [LARGE, FLEXI, ELSS]),
        ("mid cap, midcap and HDFC mid cap", [MID]),
        ("hdfc equity fund and hdfc equity", [FLEXI]),
        # whole words only
        ("helsstorm", []),
        ("midcapx", []),
        ("elssss", []),  # "elss" plus two s: only one plural s is tolerated
        ("the mid capital markets", []),
        ("large capital", []),
        # nothing named
        ("what is the weather", []),
        ("", []),
    ],
)
def test_schemes_are_found_by_whole_word_phrase_in_order_of_appearance(question, schemes):
    assert prepare(question).scheme_ids == schemes


def test_every_scheme_alias_in_the_real_file_resolves_to_its_scheme():
    for source_id, phrases in ALIASES.schemes.items():
        for phrase in phrases:
            for surface in (
                phrase,
                phrase.upper(),
                phrase.replace(" ", "-"),
                f"What is the lock-in for {phrase}?",
            ):
                assert prepare(surface).scheme_ids == [source_id], (source_id, surface)


def test_amc_phrases_mark_the_fund_house_as_mentioned():
    for phrase in ALIASES.amc:
        assert prepare(f"tell me about {phrase}").amc_mentioned, phrase
    assert not prepare("tell me about the fund").amc_mentioned
    assert not prepare("HDFC Mid Cap Fund").amc_mentioned  # a scheme, not the fund house


# --- facts ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "facts"),
    [
        ("ELSS lock-in?", ["lock_in"]),
        ("ELSS lock in period", ["lock_in"]),
        ("is there a lockin", ["lock_in"]),
        ("riskometer and benchmark of mid cap", ["riskometer", "benchmark"]),
        ("benchmark and riskometer of mid cap", ["benchmark", "riskometer"]),  # order asked
        ("expense ratio, exit load and minimum SIP", ["expense_ratio", "exit_load", "min_sip"]),
        # "minimum SIP" is one thing and "minimum investment" another; neither triggers the other
        ("minimum SIP", ["min_sip"]),
        ("minimum investment", ["min_lumpsum"]),
        ("minimum SIP and minimum lumpsum", ["min_sip", "min_lumpsum"]),
        ("what is the SIP amount", ["min_sip"]),
        ("one time investment", ["min_lumpsum"]),
        # longer phrases claim their words first
        ("total expense ratio", ["expense_ratio"]),
        ("total expense ratio and expense", ["expense_ratio"]),
        ("TER of large cap", ["expense_ratio"]),
        ("assets managed by HDFC AMC", ["aum"]),  # not also "managed by" (the fund manager)
        ("who manages large cap", ["fund_manager"]),
        ("fund managers of mid cap", ["fund_manager"]),
        ("fund size of flexi cap", ["aum"]),
        ("how risky is mid cap", ["riskometer"]),
        ("when was mid cap launched", ["launch_date"]),
        # the same fact asked twice is reported once
        ("expense ratio, I mean the total expense ratio", ["expense_ratio"]),
        # one plural s is tolerated
        ("what are the exit loads", ["exit_load"]),
        ("expenses of large cap", ["expense_ratio"]),
        ("the ceos", ["ceo"]),
        # whole words only
        ("how much water", []),
        ("terminal value", []),
        ("benchmarked", []),
        ("minimum sips", ["min_sip"]),
        ("what is the weather", []),
        ("", []),
        # facts only the AMC page has
        ("who is the CEO", ["ceo"]),
        ("who is the managing director", ["managing_director"]),
        ("registered office", ["address"]),
        (
            "compliance officer and investor service officer",
            ["compliance_officer", "investor_service_officer"],
        ),
        ("who are the sponsors", ["sponsor"]),
        ("trustee company", ["trustee"]),
        ("when was it incorporated", ["incorporation_date"]),
        ("chief investment officer", ["cio"]),
    ],
)
def test_fact_keys_found_longest_phrase_first_without_reusing_words(question, facts):
    assert prepare(question).fact_keys == facts


def test_each_keyword_in_the_real_file_means_exactly_its_own_fact():
    for block in (ALIASES.facts, ALIASES.amc_facts):
        for key, spec in block.items():
            for keyword in spec.keywords:
                assert prepare(keyword).fact_keys == [key], (key, keyword)


def test_no_keyword_is_a_whole_word_part_of_another_facts_keyword():
    """Longest-first matching would hide such a pair, and it would trip the next person who
    edits aliases.yaml. "minimum sip" and "minimum investment" are fine: neither contains the
    other."""
    pairs = [
        (key, keyword)
        for block in (ALIASES.facts, ALIASES.amc_facts)
        for key, spec in block.items()
        for keyword in spec.keywords
    ]
    clashes = [
        (a_key, a_word, b_key, b_word)
        for a_key, a_word in pairs
        for b_key, b_word in pairs
        if a_key != b_key and a_word != b_word and contains_phrase(b_word, a_word)
    ]
    assert not clashes, clashes


# --- definitional questions and clarifying ----------------------------------------------


@pytest.mark.parametrize(
    ("question", "definitional", "clarify"),
    [
        # asking what a term means: no scheme needed
        ("what is exit load?", True, None),
        ("What's exit load", True, None),
        ("whats an exit load", True, None),
        ("What is an expense ratio?", True, None),
        ("what are exit loads", True, None),
        ("define lock-in", True, None),
        ("explain the exit load", True, None),
        ("exit load meaning", True, None),
        ("what does exit load mean", True, None),
        ("what is stamp duty", True, None),
        ("what is a mutual fund", True, None),
        # "what is the ..." asks for a figure, which needs a scheme
        ("exit load?", False, "no_scheme"),
        ("what is the exit load?", False, "no_scheme"),
        ("What's the expense ratio", False, "no_scheme"),
        ("what are the exit loads", False, "no_scheme"),
        ("minimum sip", False, "no_scheme"),
        ("lock in period", False, "no_scheme"),
        ("riskometer", False, "no_scheme"),
        ("what is the meaning of exit load", True, None),  # "meaning" still asks for a meaning
        # naming a scheme asks for that scheme's figure, even in a "what is" sentence
        ("what is exit load of HDFC Mid Cap?", False, None),
        ("explain exit load of hdfc mid cap", False, None),
        ("What is the expense ratio of HDFC Mid Cap Fund?", False, None),
        ("ELSS lock-in?", False, None),
        ("what does mid cap exit load mean", False, None),
        # two schemes
        ("expense ratio of large cap and mid cap", False, "multiple_schemes"),
        ("which is better, large cap or mid cap", False, "multiple_schemes"),
        ("large cap and mid cap", False, "multiple_schemes"),
        # nothing to ask about
        ("how to redeem?", False, None),
        ("what is the weather", False, None),
        ("HDFC Mid Cap", False, None),
        ("", False, None),
        # the fund house
        ("what is the AUM of HDFC Mutual Fund?", False, None),
        ("total assets managed by HDFC AMC", False, None),
        ("how do I invest in HDFC Mutual Funds", False, None),
        ("what is the AUM?", False, "no_scheme"),  # which AUM: a scheme's or the fund house's?
        ("expense ratio of HDFC Mutual Fund", False, "no_scheme"),  # the AMC has none
        ("what is HDFC Mutual Fund", False, None),  # names the fund house, so not a glossary term
        # facts only the AMC page has never need a scheme
        ("who is the ceo", False, None),
        ("who is the sponsor of HDFC Large Cap Fund?", False, None),
        ("CEO of large cap and mid cap", False, None),
    ],
)
def test_definitional_and_clarify_decisions(question, definitional, clarify):
    prep = prepare(question)
    assert (prep.definitional, prep.clarify) == (definitional, clarify)


def test_what_is_exit_load_is_definitional_but_exit_load_alone_needs_a_scheme():
    """The two cases the brief spells out."""
    assert prepare("what is exit load?").clarify is None
    assert prepare("exit load?").clarify == "no_scheme"


# --- which page -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "target"),
    [
        ("Expense ratio of HDFC Mid Cap Fund", MID),
        ("ELSS lock-in?", ELSS),
        ("How to redeem HDFC Flexi Cap Fund?", FLEXI),
        ("HDFC Mutual Fund", AMC_ID),
        ("how do I invest in HDFC Mutual Funds", AMC_ID),
        ("what is the AUM of HDFC Mutual Fund", AMC_ID),
        ("who is the ceo", AMC_ID),  # only the AMC page has a CEO
        ("who is the sponsor of HDFC Large Cap Fund", AMC_ID),  # not the scheme's page
        ("CEO of large cap and mid cap", AMC_ID),
        ("AUM of HDFC Mid Cap Fund", MID),  # a scheme's AUM, not the fund house's
        ("HDFC Mutual Fund's mid cap fund expense ratio", MID),  # a scheme beats the fund house
        ("expense ratio of large cap and mid cap", None),  # two schemes: ask first
        ("expense ratio of HDFC Mutual Fund", None),  # the AMC has no expense ratio
        ("what is the AUM", None),
        ("exit load", None),
        ("what is exit load", None),  # a glossary question: any page will do
        ("what is the weather", None),
        ("", None),
    ],
)
def test_the_page_a_question_is_about(question, target):
    assert target_source_id(prepare(question)) == target


def test_amc_only_facts_are_exactly_those_the_scheme_pages_lack():
    assert AMC_ONLY_KEYS == {
        "incorporation_date",
        "sponsor",
        "trustee",
        "managing_director",
        "ceo",
        "cio",
        "compliance_officer",
        "investor_service_officer",
        "address",
    }
    assert not AMC_ONLY_KEYS & set(FACT_KEYS)


# --- the text that gets embedded --------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "expanded"),
    [
        ("ELSS lock-in?", "HDFC ELSS Lock-in period elss lock in"),
        (
            "Riskometer and benchmark of mid cap",
            "HDFC Mid Cap Riskometer Benchmark riskometer and benchmark of mid cap",
        ),
        ("How to redeem HDFC Flexi Cap Fund?", "HDFC Flexi Cap how to redeem hdfc flexi cap fund"),
        (
            "minimum SIP for large cap",
            "HDFC Large Cap Minimum SIP amount minimum sip for large cap",
        ),
        # the AMC page has its own label for AUM; a scheme page has another
        (
            "What is the AUM of HDFC Mutual Fund?",
            "HDFC Mutual Fund Total AUM (as of end of last quarter) "
            "what is the aum of hdfc mutual fund",
        ),
        ("Who is the CEO?", "HDFC Mutual Fund CEO who is the ceo"),
        ("AUM of HDFC Mid Cap Fund", "HDFC Mid Cap Fund size (AUM) aum of hdfc mid cap fund"),
        # facts only the AMC page has are looked for there, even if a scheme is named
        (
            "who is the sponsor of HDFC Large Cap Fund?",
            "HDFC Mutual Fund Sponsor name who is the sponsor of hdfc large cap fund",
        ),
        # no page to search (two schemes, or a glossary question): the question as it is
        ("expense ratio of large cap and mid cap", "expense ratio of large cap and mid cap"),
        ("what is exit load", "what is exit load"),
        ("exit load?", "exit load"),
        ("what is the weather in Mumbai?", "what is the weather in mumbai"),
        ("", ""),
    ],
)
def test_expanded_text_is_the_short_page_name_the_fact_labels_and_the_question(question, expanded):
    assert prepare(question).expanded == expanded


def test_the_short_page_name_starts_the_full_name_so_it_matches_the_chunks_own_prefix():
    for source in SOURCES.values():
        assert source.display_name.startswith(short_name(source.id)), source.id
        assert short_name(source.id) != source.display_name or source.page_type == "amc"
    assert short_name(MID) == "HDFC Mid Cap" and short_name(AMC_ID) == "HDFC Mutual Fund"


def test_the_embedded_text_never_carries_the_long_display_name():
    for question in [
        "ELSS lock-in?",
        "expense ratio of HDFC Mid Cap Fund",
        "what is the NAV of ELSS",
    ]:
        expanded = prepare(question).expanded
        assert not any(
            source.display_name in expanded
            for source in SOURCES.values()
            if source.page_type == "scheme"
        ), expanded


def test_the_normalised_question_is_the_normalisation_of_the_question():
    for question in ["What's the Exit-Load?", "ELSS lock-in?", "  HDFC's  fund ", "0.77%"]:
        assert prepare(question).normalized == normalize_query(question)


# --- purity and robustness --------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "",
        " ",
        "\n\t",
        "?",
        "\x00",
        "\U0001f600 \U0001f4b0",
        "भारत की कीमत?",
        "日本語の質問",
        "عن صندوق",
        "Ünïcode ﬁne ① ＥＬＳＳ",
        "a" * 100_000,
        "elss " * 5_000,
        "SELECT * FROM funds; --",
        "<script>alert(1)</script>",
        "{{7*7}} ${x} %s %d",
    ],
)
def test_prepare_never_raises_and_always_returns_a_valid_prep(question):
    prep = prepare(question)
    assert isinstance(prep, QueryPrep)
    assert QueryPrep.model_validate(prep.model_dump()) == prep


def test_prepare_survives_random_text():
    rng = random.Random(20261205)
    pool = list("abcdefghijklmnopqrstuvwxyz ABCXYZ-?!.,'%0123456789\t\n") + [
        "elss",
        "mid cap",
        "what is",
        "the ",
        "exit load",
        "ceo",
        "é",
        "क",
        "\U0001f600",
    ]
    for _ in range(300):
        text = "".join(rng.choice(pool) for _ in range(rng.randint(0, 80)))
        prep = prepare(text)
        assert prep.normalized == " ".join(prep.normalized.split())
        assert len(set(prep.scheme_ids)) == len(prep.scheme_ids)
        assert len(set(prep.fact_keys)) == len(prep.fact_keys)


def test_prepare_is_deterministic_and_leaves_the_aliases_alone():
    before = (ALIASES.schemes, ALIASES.amc, ALIASES.definitional)
    first = prepare("What's the exit-load of HDFC Mid Cap?")
    assert prepare("What's the exit-load of HDFC Mid Cap?") == first
    assert (ALIASES.schemes, ALIASES.amc, ALIASES.definitional) == before


def test_prepare_reads_the_vocabulary_it_is_given(tmp_path: Path):
    data = yaml.safe_load(DEFAULT_PATH.read_text(encoding="utf-8"))
    data["schemes"]["hdfc-mid-cap"].append("growth opportunities scheme")
    data["facts"]["exit_load"]["keywords"].append("leaving fee")
    path = tmp_path / "custom.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    custom = load_aliases(path)

    question = "leaving fee for growth opportunities scheme"
    assert prepare(question).scheme_ids == [] and prepare(question).fact_keys == []
    prep = prepare(question, custom)
    assert prep.scheme_ids == [MID] and prep.fact_keys == ["exit_load"]


def test_every_scheme_id_the_real_file_can_produce_is_an_allowlisted_scheme_page():
    for source_id in ALIASES.schemes:
        assert SOURCES[source_id].page_type == "scheme"
    assert SOURCES[AMC_ID].page_type == "amc"


# --- the phrase matcher -----------------------------------------------------------------


def test_match_phrases_gives_words_to_the_longest_phrase_only():
    phrases = [("expense ratio", "short"), ("total expense ratio", "long"), ("expense", "tiny")]
    found = match_phrases("what is the total expense ratio", phrases)
    assert [(m.payload, m.start, m.end) for m in found] == [("long", 12, 31)]


def test_match_phrases_reports_matches_in_order_of_appearance():
    phrases = [("alpha", "A"), ("beta", "B"), ("gamma", "G")]
    found = match_phrases("gamma then alpha then beta then gamma", phrases)
    assert [m.payload for m in found] == ["G", "A", "B", "G"]


def test_match_phrases_tries_equal_length_phrases_in_the_order_given():
    # "ab cd" and "cd ef" overlap on "cd"; the one listed first keeps it.
    assert [m.payload for m in match_phrases("ab cd ef", [("ab cd", "1"), ("cd ef", "2")])] == ["1"]
    assert [m.payload for m in match_phrases("ab cd ef", [("cd ef", "2"), ("ab cd", "1")])] == ["2"]


@pytest.mark.parametrize(
    ("text", "phrase", "expected"),
    [
        ("exit load", "exit load", True),
        ("the exit load is", "exit load", True),
        ("exit loads", "exit load", True),  # one plural s
        ("exit loadss", "exit load", False),
        ("exit loader", "exit load", False),
        ("unexit load", "exit load", False),
        ("exit  load", "exit load", False),  # callers pass normalised text (single spaces)
        ("tax", "tax", True),
        ("taxes", "tax", False),  # "es" is not a plural s
        ("the tax saver fund", "tax", True),
        ("", "tax", False),
        ("tax", "", False),
    ],
)
def test_contains_phrase_matches_whole_words_with_one_optional_plural_s(text, phrase, expected):
    assert contains_phrase(text, phrase) is expected

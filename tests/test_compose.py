"""Phase 5: every reply cites exactly one allowlisted page and says when it was loaded."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from common.models import DISCLAIMER, ChatResponse
from common.text import split_sentences
from ingest.sources import SOURCES, assert_allowed
from rag.compose import (
    LINK_KINDS,
    MESSAGES_PATH,
    PII_KINDS,
    Composer,
    Links,
    load_links,
    load_messages,
    make_composer,
)
from rag.guardrails import PII_PATTERNS
from rag.prompts import NOT_FOUND
from tests.fakes import make_corpus

MID, ELSS, LARGE, AMC = "hdfc-mid-cap", "hdfc-elss", "hdfc-large-cap", "hdfc-amc"
MESSAGES = load_messages()
LINKS = load_links()
CORPUS = make_corpus(date(2026, 12, 4))
COMPOSER = make_composer(CORPUS)
SCHEMES = "HDFC Large Cap, HDFC Flexi Cap, HDFC ELSS and HDFC Mid Cap"
URL = re.compile(r"https?://|www\.|\]\(", re.IGNORECASE)


def one_of_each(composer: Composer = COMPOSER) -> dict[str, ChatResponse]:
    return {
        "answer": composer.answer("The expense ratio is 9.99%.", MID),
        "refusal-advice": composer.refusal("advice"),
        "refusal-performance": composer.refusal("performance", scheme_ids=[MID]),
        "refusal-out_of_scope": composer.refusal("out_of_scope"),
        "clarify-no_scheme": composer.clarify("no_scheme"),
        "clarify-multiple": composer.clarify("multiple_schemes"),
        "clarify-empty": composer.clarify("empty"),
        "not_found": composer.not_found(resolved=MID),
        "not_found-fact": composer.not_found(resolved=MID, missing_facts=["launch_date"]),
        "pii_blocked": composer.pii_blocked(["pan", "phone"]),
    }


# --- every reply: one source, its date, the disclaimer ------------------------------------------


@pytest.mark.parametrize("name", list(one_of_each()))
def test_every_reply_cites_exactly_one_allowlisted_page_with_its_date_and_the_disclaimer(name):
    reply = one_of_each()[name]
    assert reply.source is not None
    assert (
        assert_allowed(reply.source.url).url == reply.source.url
    )  # inside the five-page allowlist
    info = next(i for i in CORPUS.values() if i.url == reply.source.url)
    assert reply.source.title == info.title
    assert reply.last_updated == info.scraped_at == date(2026, 12, 4)
    assert reply.disclaimer == DISCLAIMER == "Facts-only. No investment advice."
    assert reply.debug is None


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("invalid", MESSAGES.request_invalid.format(max=300)),
        ("rate_limited", MESSAGES.rate_limited),
        ("maintenance", MESSAGES.maintenance),
    ],
)
def test_the_apps_own_failures_are_error_replies_with_no_source_and_no_link(reason, expected):
    reply = COMPOSER.failure(reason)
    assert (reply.type, reply.source, reply.last_updated) == ("error", None, None)
    assert reply.message == expected and reply.disclaimer == DISCLAIMER
    assert 1 <= len(split_sentences(reply.message)) <= 3 and not URL.search(reply.message)


def test_the_invalid_message_names_the_configured_limit():
    assert "20 characters" in COMPOSER.failure("invalid", max_chars=20).message
    assert "{" not in COMPOSER.failure("invalid").message


def test_an_unknown_failure_is_a_programming_error():
    with pytest.raises(KeyError):
        COMPOSER.failure("because")


def test_only_a_transport_level_error_may_leave_out_the_source():
    error = COMPOSER.error()
    assert (error.type, error.source, error.last_updated) == ("error", None, None)
    assert error.message == MESSAGES.error and error.disclaimer == DISCLAIMER
    with pytest.raises(ValidationError, match="must carry exactly one source"):
        ChatResponse(type="not_found", message="x", source=None, last_updated=None)


@pytest.mark.parametrize("name", list(one_of_each()))
def test_every_message_is_at_most_three_sentences_of_plain_text_with_no_link(name):
    message = one_of_each()[name].message
    assert 1 <= len(split_sentences(message)) <= 3, message
    assert not URL.search(message)
    assert "{" not in message and "}" not in message  # every placeholder was filled


def test_each_reply_carries_the_date_of_the_page_it_cites_not_a_global_date():
    dates = {sid: date(2026, 1, n) for n, sid in enumerate(SOURCES, start=1)}
    corpus = make_corpus()
    corpus = {
        sid: type(info)(**{**info.__dict__, "scraped_at": dates[sid]})
        for sid, info in corpus.items()
    }
    composer = make_composer(corpus)
    assert composer.answer("The ratio is 9.99%.", MID).last_updated == dates[MID]
    assert composer.answer("The ratio is 9.99%.", ELSS).last_updated == dates[ELSS]
    assert composer.refusal("advice").last_updated == dates[AMC]
    assert composer.refusal("performance", scheme_ids=[LARGE]).last_updated == dates[LARGE]


# --- an answer ----------------------------------------------------------------------------------


def test_an_answer_cites_the_page_it_was_drawn_from():
    reply = COMPOSER.answer("The expense ratio is 9.99%.", ELSS)
    assert reply.type == "answer" and reply.message == "The expense ratio is 9.99%."
    assert (
        reply.source.url == SOURCES[ELSS].url and reply.source.title == SOURCES[ELSS].display_name
    )


def test_a_link_a_model_wrote_never_survives_into_the_reply():
    nasty = (
        "The ratio is 9.99% (see https://evil.example/x). More at www.evil.example or "
        "[here](http://evil.example/y)."
    )
    reply = COMPOSER.answer(nasty, MID)
    assert not URL.search(reply.message) and "evil" not in reply.message
    assert reply.source.url == SOURCES[MID].url  # the one link is the one code attached


def test_an_answer_is_cut_to_three_sentences_here_as_well():
    reply = COMPOSER.answer("One is here. Two is here. Three is here. Four is here.", MID)
    assert len(split_sentences(reply.message)) == 3 and "Four" not in reply.message


def test_an_empty_answer_is_a_programming_error_not_a_reply():
    with pytest.raises(ValueError, match="needs text"):
        COMPOSER.answer("   ", MID)
    with pytest.raises(ValueError, match="needs text"):
        COMPOSER.answer("<think>only thinking</think>", MID)


def test_a_partial_answer_says_what_was_not_found_within_three_sentences():
    reply = COMPOSER.answer(
        "One is here. Two is here. Three is here.", MID, missing_facts=["launch_date"]
    )
    sentences = split_sentences(reply.message)
    assert len(sentences) == 3 and sentences[:2] == ["One is here.", "Two is here."]
    assert (
        sentences[2]
        == f"I couldn't find the launch date of {SOURCES[MID].display_name} in my sources."
    )


# --- refusals -----------------------------------------------------------------------------------


def test_the_refusal_texts_are_the_configured_ones():
    assert COMPOSER.refusal("advice").message == MESSAGES.refusal["advice"]
    assert "not investment advice" in COMPOSER.refusal("advice").message
    assert COMPOSER.refusal("performance").message == MESSAGES.refusal["performance"]
    assert COMPOSER.refusal("advice").type == "refusal"


def test_an_out_of_scope_refusal_names_what_is_covered():
    message = COMPOSER.refusal("out_of_scope").message
    assert SCHEMES in message and "overview page" in message


def test_advice_and_out_of_scope_refusals_cite_the_fund_house_page():
    assert COMPOSER.refusal("advice", scheme_ids=[MID]).source.url == SOURCES[AMC].url
    assert COMPOSER.refusal("out_of_scope", scheme_ids=[MID]).source.url == SOURCES[AMC].url


def test_a_performance_refusal_cites_the_scheme_page_when_one_scheme_was_named():
    assert COMPOSER.refusal("performance", scheme_ids=[MID]).source.url == SOURCES[MID].url
    assert COMPOSER.refusal("performance", scheme_ids=[]).source.url == SOURCES[AMC].url
    assert COMPOSER.refusal("performance", scheme_ids=[MID, ELSS]).source.url == SOURCES[AMC].url


def test_a_performance_refusal_prefers_a_factsheet_link_the_page_itself_carries():
    sheet = "https://example.com/mid-cap-factsheet.pdf"
    composer = make_composer(make_corpus(factsheet={MID: sheet}))
    reply = composer.refusal("performance", scheme_ids=[MID])
    assert reply.source.url == sheet and reply.source.title.endswith("factsheet")
    assert composer.refusal("performance", scheme_ids=[ELSS]).source.url == SOURCES[ELSS].url


# --- clarifying ---------------------------------------------------------------------------------


def test_clarifying_questions_list_the_schemes_and_cite_the_fund_house_page():
    asked = COMPOSER.clarify("no_scheme")
    assert (
        asked.type == "clarify"
        and asked.message == f"Which scheme do you mean? I can answer for {SCHEMES}."
    )
    assert COMPOSER.clarify("multiple_schemes").message.endswith(
        f"Which would you like: {SCHEMES}?"
    )
    assert asked.source.url == SOURCES[AMC].url


def test_an_empty_question_is_asked_for_with_an_example():
    reply = COMPOSER.clarify("empty")
    assert MESSAGES.examples[0] in reply.message and reply.type == "clarify"


# --- not found ----------------------------------------------------------------------------------


def test_not_found_says_so_and_cites_the_page_that_was_looked_on():
    reply = COMPOSER.not_found(resolved=MID)
    assert reply.type == "not_found" and reply.message.startswith(NOT_FOUND)
    assert reply.source.url == SOURCES[MID].url


def test_not_found_cites_the_fund_house_page_when_no_page_was_looked_on():
    assert COMPOSER.not_found().source.url == SOURCES[AMC].url
    assert COMPOSER.not_found(resolved="no-such-page").source.url == SOURCES[AMC].url


def test_not_found_names_the_fact_that_is_missing_and_the_page_it_is_missing_from():
    reply = COMPOSER.not_found(resolved=MID, missing_facts=["launch_date"])
    assert (
        reply.message
        == f"I couldn't find the launch date of {SOURCES[MID].display_name} in my sources."
    )
    two = COMPOSER.not_found(resolved=MID, missing_facts=["launch_date", "lock_in"])
    assert "the launch date and the lock-in period of" in two.message


# --- personal data ------------------------------------------------------------------------------


def test_a_personal_data_block_names_the_kinds_and_never_the_values():
    reply = COMPOSER.pii_blocked(["pan", "phone", "account"])
    assert reply.type == "pii_blocked"
    assert "a PAN, a phone number and an account number" in reply.message
    assert "haven't processed or stored it" in reply.message
    assert not re.search(r"\d", reply.message)  # no digits at all, so no value can be in it
    assert "@" not in reply.message


def test_every_kind_the_scanner_can_find_has_a_name_in_the_message():
    assert set(PII_KINDS) == {p.kind for p in PII_PATTERNS} == set(MESSAGES.kinds)
    for kind in PII_KINDS:
        assert MESSAGES.kinds[kind] in COMPOSER.pii_blocked([kind]).message


def test_an_unknown_kind_still_blocks_without_saying_something_wrong():
    assert "personal data" in COMPOSER.pii_blocked(["something-new"]).message


# --- debug --------------------------------------------------------------------------------------


def test_debug_information_is_passed_through_untouched():
    reply = COMPOSER.answer("The ratio is 9.99%.", MID, debug={"top_score": 0.61})
    assert reply.debug == {"top_score": 0.61}


# --- the messages file --------------------------------------------------------------------------


def test_the_ui_copy_is_what_the_prd_specifies():
    assert MESSAGES.welcome == "Hi! Ask me factual questions about HDFC Mutual Fund schemes."
    assert MESSAGES.examples == (
        "Expense ratio of HDFC Mid Cap Fund?",
        "ELSS lock-in period?",
        "Minimum SIP for HDFC Flexi Cap Fund?",
    )
    assert MESSAGES.disclaimer == DISCLAIMER
    assert MESSAGES.last_updated == "Last updated from sources:"


def test_the_phase_6_copy_is_what_the_page_and_the_api_say():
    assert MESSAGES.request_invalid == "Please send a question of 1 to {max} characters."
    assert MESSAGES.rate_limited.startswith("You're asking very quickly.")
    assert MESSAGES.maintenance.startswith("The assistant is being updated")
    assert MESSAGES.network_error.startswith("I couldn't reach the assistant.")
    assert MESSAGES.stale_note == "This may be out of date."


def test_the_not_found_message_starts_with_the_sentence_the_model_is_told_to_use():
    assert MESSAGES.not_found["generic"].startswith(NOT_FOUND)


def test_the_refusal_follows_the_prds_template():
    assert MESSAGES.refusal["advice"].startswith(
        "I can only share facts about these schemes, not investment advice."
    )


def messages_data() -> dict:
    return yaml.safe_load(MESSAGES_PATH.read_text(encoding="utf-8"))


def write(tmp_path: Path, data, name: str) -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data) if not isinstance(data, str) else data, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["refusal"].pop("advice"), "refusal must have exactly the keys"),
        (lambda d: d["refusal"].update(extra="x"), "refusal must have exactly the keys"),
        (
            lambda d: d["clarify"].update(no_scheme=""),
            "clarify.no_scheme must be a non-empty string",
        ),
        (
            lambda d: d["refusal"].update(advice="See https://example.com now."),
            "must not contain a link",
        ),
        (lambda d: d["refusal"].update(advice="See www.example.com."), "must not contain a link"),
        (lambda d: d["refusal"].update(advice="One. Two. Three. Four."), "longer than 3 sentences"),
        (lambda d: d["refusal"].update(advice="Hello {name}."), "unknown placeholder"),
        (lambda d: d["clarify"].update(no_scheme="Which? {example}"), "unknown placeholder"),
        (lambda d: d["kinds"].pop("pan"), "kinds must have exactly the keys"),
        (lambda d: d["ui"].update(examples=["only one"]), "exactly 3 questions"),
        (lambda d: d["ui"].update(disclaimer="No advice."), "ui.disclaimer must be exactly"),
        (lambda d: d.pop("ui"), "ui must be a mapping"),
        (lambda d: d.update(error=""), "error must be a non-empty string"),
        (lambda d: d.pop("maintenance"), "maintenance must be a non-empty string"),
        (lambda d: d.pop("rate_limited"), "rate_limited must be a non-empty string"),
        (lambda d: d.update(request_invalid="Up to {limit} please"), "unknown placeholder"),
        (lambda d: d.update(rate_limited="Wait {max} seconds"), "unknown placeholder"),
        (lambda d: d.update(maintenance="See https://example.com."), "must not contain a link"),
        (lambda d: d["ui"].pop("network_error"), "ui.network_error must be a non-empty string"),
        (lambda d: d["ui"].update(stale_note=""), "ui.stale_note must be a non-empty string"),
        (lambda d: d.update(pii_blocked="Blocked {kinds} {schemes}"), "unknown placeholder"),
    ],
)
def test_an_invalid_messages_file_is_rejected_with_a_clear_message(tmp_path: Path, mutate, message):
    data = messages_data()
    mutate(data)
    with pytest.raises(ValueError, match=message):
        load_messages(write(tmp_path, data, f"m-{abs(hash(message))}-{id(mutate)}.yaml"))


def test_a_messages_file_that_is_not_a_mapping_is_rejected(tmp_path: Path):
    with pytest.raises(ValueError, match="must be a mapping"):
        load_messages(write(tmp_path, "- a\n- list\n", "m-list.yaml"))


def test_the_real_messages_load_and_are_cached():
    assert load_messages() is load_messages(MESSAGES_PATH)


# --- the links file -----------------------------------------------------------------------------


def test_the_default_links_follow_the_brief():
    choices = LINKS.choices
    assert set(choices) == set(LINK_KINDS)
    assert [choices[k] for k in ("advice", "out_of_scope", "pii", "clarify")] == ["amc"] * 4
    assert choices["performance"] == "factsheet"  # the page's factsheet link, else its page
    assert choices["not_found"] == "resolved"


def test_a_page_can_be_chosen_without_touching_code(tmp_path: Path):
    data = yaml.safe_load((Path(__file__).parent.parent / "config" / "links.yaml").read_text())
    data.update(advice="hdfc-large-cap", not_found="amc")
    composer = make_composer(CORPUS, links=load_links(write(tmp_path, data, "links-ok.yaml")))
    assert composer.refusal("advice").source.url == SOURCES[LARGE].url
    assert composer.not_found(resolved=MID).source.url == SOURCES[AMC].url


def test_every_strategy_picks_the_expected_page():
    def pick(choice: str, **kw):
        return (
            Links({**LINKS.choices, "advice": choice}).source_for("advice", CORPUS, **kw).source_id
        )

    assert pick("amc", scheme_ids=[MID], resolved=ELSS) == AMC
    assert pick("resolved", resolved=ELSS) == ELSS
    assert pick("resolved") == AMC and pick("resolved", resolved="nope") == AMC
    assert pick("scheme", scheme_ids=[MID]) == MID
    assert pick("scheme") == AMC and pick("scheme", scheme_ids=[MID, ELSS]) == AMC
    assert pick("factsheet", scheme_ids=[MID]) == MID
    assert pick("factsheet") == AMC
    assert pick(LARGE, scheme_ids=[MID]) == LARGE


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d.pop("advice"), "missing"),
        (lambda d: d.update(surprise="amc"), "unknown"),
        (lambda d: d.update(advice="somewhere"), "advice is 'somewhere'"),
        (lambda d: d.update(advice="https://example.com"), "advice is 'https://example.com'"),
    ],
)
def test_an_invalid_links_file_is_rejected(tmp_path: Path, mutate, message):
    data = dict(LINKS.choices)
    mutate(data)
    with pytest.raises(ValueError, match=message):
        load_links(write(tmp_path, data, f"l-{abs(hash(message))}-{id(mutate)}.yaml"))


def test_a_links_file_that_is_not_a_mapping_is_rejected(tmp_path: Path):
    with pytest.raises(ValueError, match="mapping"):
        load_links(write(tmp_path, "- a\n", "l-list.yaml"))

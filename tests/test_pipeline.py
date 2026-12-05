"""Phase 5: the whole flow for one question, with the real retriever on a synthetic index and a
scripted model. Every kind of reply, the paths where the model fails, and the privacy guarantees."""

from __future__ import annotations

import json
import re

import pytest

from app import pipeline as pipeline_module
from app.pipeline import Pipeline, main
from common.errors import CorpusError, IndexMismatch, LLMRateLimited, LLMUnavailable
from common.models import ChatResponse
from common.text import split_sentences
from config.settings import Settings
from ingest.sources import SOURCES, assert_allowed
from rag.compose import load_messages
from rag.prompts import NOT_FOUND
from tests.fakes import SCRAPED, FakeLLM, make_corpus

MID, ELSS, AMC = "hdfc-mid-cap", "hdfc-elss", "hdfc-amc"
SCHEMES = "HDFC Large Cap, HDFC Flexi Cap, HDFC ELSS and HDFC Mid Cap"
MID_NAME = "Synthetic Mid Cap Fund Direct Growth"  # the synthetic index's own names
ELSS_NAME = "Synthetic ELSS Fund Direct Growth"


class Spy:
    """Wraps a retriever and counts how often it is used."""

    def __init__(self, inner) -> None:
        self.inner, self.calls = inner, 0

    def retrieve(self, prep):
        self.calls += 1
        return self.inner.retrieve(prep)

    def warm(self) -> None:
        self.inner.warm()


class Exploding:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def retrieve(self, prep):
        raise self.error


def build(retriever, llm=None, **settings) -> Pipeline:
    return Pipeline(retriever, llm, Settings(_env_file=None, **settings), make_corpus())


@pytest.fixture
def spy(tiny_retriever) -> Spy:
    return Spy(tiny_retriever)


def one_source(reply: ChatResponse) -> None:
    assert reply.source is not None
    assert assert_allowed(reply.source.url).url == reply.source.url  # inside the allowlist
    assert reply.last_updated == SCRAPED and reply.disclaimer == "Facts-only. No investment advice."
    assert 1 <= len(split_sentences(reply.message)) <= 3
    assert not re.search(r"https?://|www\.", reply.message)


def logged(err: str) -> list[dict]:
    return [json.loads(line) for line in err.splitlines() if line.startswith("{")]


# --- answers ------------------------------------------------------------------------------------


def test_a_fact_question_is_answered_by_the_model_when_it_gets_it_right(spy):
    llm = FakeLLM(f"The expense ratio of {MID_NAME} is 9.99%.")
    reply = build(spy, llm).answer("Expense ratio of HDFC Mid Cap Fund?")
    assert reply.type == "answer" and reply.message == f"The expense ratio of {MID_NAME} is 9.99%."
    assert reply.source.url == SOURCES[MID].url
    one_source(reply)
    ((_, user),) = llm.calls
    assert "9.99%" in user and "Question: Expense ratio of HDFC Mid Cap Fund?" in user


def test_without_a_model_the_same_question_is_answered_from_the_stored_fact(spy):
    reply = build(spy, None).answer("Expense ratio of HDFC Mid Cap Fund?")
    assert reply.type == "answer" and reply.message == f"The expense ratio of {MID_NAME} is 9.99%."
    one_source(reply)


@pytest.mark.parametrize(
    "failure",
    [
        LLMUnavailable("Groq request: timed out"),
        LLMRateLimited("rate limited"),
        "rubbish with the figure 4.44 in it",
        "You should buy it.",
        "",
    ],
)
def test_a_failing_or_unreliable_model_still_gives_the_right_answer(spy, failure):
    llm = FakeLLM(failure, failure, failure)
    pipeline = Pipeline(spy, llm, Settings(_env_file=None), make_corpus(), sleep=lambda _: None)
    reply = pipeline.answer("Expense ratio of HDFC Mid Cap Fund?")
    assert reply.type == "answer"
    assert reply.message == f"The expense ratio of {MID_NAME} is 9.99%."


def test_an_elss_question_that_names_no_hdfc_is_answered_from_the_elss_page(spy):
    reply = build(spy).answer("ELSS lock-in?")
    assert reply.message == f"The lock-in period of {ELSS_NAME} is 3 years."
    assert reply.source.url == SOURCES[ELSS].url
    one_source(reply)


def test_a_fund_house_fact_is_answered_from_the_fund_house_page(spy):
    reply = build(spy).answer("Who is the CEO of HDFC Mutual Fund?")
    assert reply.message == "The CEO of Synthetic Mutual Fund is Chief Example."
    assert reply.source.url == SOURCES[AMC].url


def test_a_fund_house_fact_asked_about_a_scheme_is_still_cited_to_the_fund_house_page(spy):
    reply = build(spy).answer("Who is the sponsor of HDFC Mid Cap Fund?")
    assert reply.type == "answer" and "Sponsor One Ltd." in reply.message
    assert reply.source.url == SOURCES[AMC].url


def test_two_facts_are_answered_in_the_order_asked_in_at_most_three_sentences(spy):
    reply = build(spy).answer("riskometer and benchmark of mid cap")
    assert reply.message == (
        f"The riskometer rating of {MID_NAME} is Very High. "
        f"The benchmark of {MID_NAME} is Synthetic 150 Total Return Index."
    )
    one_source(reply)


def test_a_question_about_what_a_term_means_is_answered_with_the_glossary_entry(spy):
    reply = build(spy).answer("what is exit load?")
    assert reply.message == "Exit load: A synthetic definition of an exit load."
    assert (
        reply.source.url == SOURCES[ELSS].url
    )  # the same text on every page: the first one has it


def test_a_how_to_question_is_answered_by_the_model_from_its_page(spy):
    llm = FakeLLM("Go to your holding, click redeem and enter an amount.")
    reply = build(spy, llm).answer("How to redeem HDFC Mid Cap Fund?")
    assert reply.type == "answer" and reply.source.url == SOURCES[MID].url
    assert reply.message == "Go to your holding, click redeem and enter an amount."


def test_tax_wording_the_page_itself_uses_is_not_taken_for_a_performance_claim(spy):
    llm = FakeLLM("Returns are taxed at 9%.")
    reply = build(spy, llm).answer("How is HDFC Mid Cap Fund taxed?")
    assert reply.type == "answer" and reply.message == "Returns are taxed at 9%."


def test_a_how_to_question_with_no_model_has_no_stored_fact_to_answer_with(spy):
    reply = build(spy, None).answer("How to redeem HDFC Mid Cap Fund?")
    assert reply.type == "not_found" and reply.source.url == SOURCES[MID].url


def test_a_model_that_says_it_is_not_in_the_sources_is_believed_for_a_how_to_question(spy):
    reply = build(spy, FakeLLM(NOT_FOUND)).answer("How to redeem HDFC Mid Cap Fund?")
    assert reply.type == "not_found" and reply.message.startswith(NOT_FOUND)


def test_a_fact_the_model_wrongly_says_is_missing_is_answered_anyway(spy):
    reply = build(spy, FakeLLM(NOT_FOUND)).answer("Expense ratio of HDFC Mid Cap Fund?")
    assert reply.type == "answer" and "9.99%" in reply.message


def test_some_facts_missing_means_an_answer_that_says_what_was_not_found(spy):
    reply = build(spy).answer("expense ratio and launch date of HDFC Mid Cap Fund")
    assert reply.type == "answer"
    sentences = split_sentences(reply.message)
    assert sentences == [
        f"The expense ratio of {MID_NAME} is 9.99%.",
        f"I couldn't find the launch date of {SOURCES[MID].display_name} in my sources.",
    ]


# --- refusals: nothing is retrieved or generated ------------------------------------------------


@pytest.mark.parametrize(
    ("message", "page"),
    [
        ("Should I buy HDFC Mid Cap Fund?", AMC),
        ("Is HDFC Large Cap Fund a good investment?", AMC),
        ("Which is better, large cap or mid cap?", AMC),
        ("What is the 5 year return of HDFC Mid Cap Fund?", MID),
        ("CAGR of ELSS", ELSS),
        ("How has HDFC Flexi Cap performed?", "hdfc-flexi-cap"),
        ("Expense ratio of SBI Bluechip Fund", AMC),
        ("What is the weather in Mumbai today?", AMC),
        ("HDFC Small Cap Fund exit load", AMC),
    ],
)
def test_advice_performance_and_out_of_scope_questions_get_a_refusal_with_one_link(
    spy, message, page
):
    llm = FakeLLM("should never be asked")
    reply = build(spy, llm).answer(message)
    assert reply.type == "refusal"
    assert reply.source.url == SOURCES[page].url
    one_source(reply)
    assert spy.calls == 0 and llm.calls == []  # not searched, not sent to the model


def test_the_refusal_for_each_kind_says_the_right_thing(spy):
    pipeline = build(spy)
    messages = load_messages()
    assert pipeline.answer("Should I buy it?").message == messages.refusal["advice"]
    assert pipeline.answer("returns of mid cap").message == messages.refusal["performance"]
    assert SCHEMES in pipeline.answer("SBI Bluechip expense ratio").message


# --- clarifying ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "fragment"),
    [
        ("exit load?", "Which scheme do you mean?"),
        ("What is the expense ratio?", "Which scheme do you mean?"),
        ("expense ratio of large cap and mid cap", "one scheme at a time"),
        ("expense ratio of HDFC Mutual Fund", "Which scheme do you mean?"),
        ("", "Please type a question"),
        ("   \n\t ", "Please type a question"),
    ],
)
def test_a_question_that_needs_a_clarifying_answer_gets_one_and_nothing_is_searched(
    spy, message, fragment
):
    llm = FakeLLM("should never be asked")
    reply = build(spy, llm).answer(message)
    assert reply.type == "clarify" and fragment in reply.message
    assert SCHEMES in reply.message or "Please type" in reply.message
    assert reply.source.url == SOURCES[AMC].url
    one_source(reply)
    assert spy.calls == 0 and llm.calls == []


# --- not found ----------------------------------------------------------------------------------


def test_a_fact_the_pages_do_not_hold_is_not_found_and_says_which_and_where(spy):
    reply = build(spy).answer("When was HDFC Mid Cap Fund launched?")
    assert reply.type == "not_found"
    assert (
        reply.message
        == f"I couldn't find the launch date of {SOURCES[MID].display_name} in my sources."
    )
    assert reply.source.url == SOURCES[MID].url
    one_source(reply)


def test_a_lock_in_for_a_scheme_that_has_none_is_not_found_not_guessed(spy):
    llm = FakeLLM("It is 3 years.")
    reply = build(spy, llm).answer("What is the lock-in period of HDFC Mid Cap Fund?")
    assert reply.type == "not_found" and "lock-in period" in reply.message
    assert llm.calls == []  # nothing was retrieved to ask the model about


def test_a_question_nothing_in_the_sources_resembles_is_not_found_and_cites_the_fund_house(spy):
    llm = FakeLLM("should never be asked")
    reply = build(spy, llm).answer("zxqv blorp fnord quux wibble")
    assert reply.type == "not_found" and reply.message.startswith(NOT_FOUND)
    assert reply.source.url == SOURCES[AMC].url
    assert llm.calls == []


def test_an_unrelated_question_the_router_does_not_know_is_not_found(spy):
    reply = build(spy).answer("What is the capital of France?")
    assert reply.type == "not_found" and reply.source.url == SOURCES[AMC].url


def test_a_question_naming_no_page_that_the_model_cannot_answer_cites_the_fund_house(spy):
    """Retrieval finds a loosely related scheme page; pointing the user there would mislead."""
    llm = FakeLLM(NOT_FOUND)
    reply = build(spy, llm).answer("What stamp duty applies when I buy?")
    assert len(llm.calls) == 1  # retrieval was confident, so the model was asked
    assert reply.type == "not_found" and reply.source.url == SOURCES[AMC].url
    one_source(reply)


def test_a_question_naming_a_scheme_that_the_model_cannot_answer_cites_that_scheme(spy):
    reply = build(spy, FakeLLM(NOT_FOUND)).answer("What stamp duty applies when I buy Mid Cap?")
    assert reply.type == "not_found" and reply.source.url == SOURCES[MID].url


# --- personal data ------------------------------------------------------------------------------

PII_MESSAGES = [
    "My PAN is ABCDE1234F, what is the exit load?",
    "abcde1234f expense ratio",
    "Aadhaar 1234 5678 9012 expense ratio of mid cap",
    "call me on +91 98765 43210 about ELSS",
    "email me at a.b@example.com the lock-in",
    "OTP is 482913, what is the exit load?",
    "my account number 123456789012345 and mid cap SIP",
]


@pytest.mark.parametrize("message", PII_MESSAGES)
def test_personal_data_is_blocked_and_never_reaches_the_retriever_or_the_model(
    spy, capsys, message
):
    llm = FakeLLM("should never be asked")
    reply = build(spy, llm).answer(message)
    assert reply.type == "pii_blocked" and reply.source.url == SOURCES[AMC].url
    one_source(reply)
    assert spy.calls == 0 and llm.calls == []
    shown = reply.model_dump_json() + capsys.readouterr().err
    for fragment in re.findall(r"[A-Za-z0-9.@+]{4,}", message):
        if re.search(r"\d|@", fragment):
            assert fragment not in shown, fragment


def test_personal_data_far_into_a_long_message_is_still_found(spy):
    padding = "tell me more " * 40
    reply = build(spy, max_query_chars=60).answer(f"Expense ratio of mid cap? {padding} ABCDE1234F")
    assert reply.type == "pii_blocked"  # the whole message is read, not just the part kept


def test_a_message_with_personal_data_is_not_answered_even_if_it_is_otherwise_a_fine_question(spy):
    assert build(spy).answer("Expense ratio of HDFC Mid Cap Fund? 9876543210").type == "pii_blocked"
    assert build(spy).answer("Expense ratio of HDFC Mid Cap Fund? 500").type == "answer"


# --- the message is cleaned and limited ---------------------------------------------------------


def test_whitespace_and_line_breaks_in_a_question_do_not_matter(spy):
    reply = build(spy).answer("  Expense\nratio   of\tHDFC  Mid Cap Fund?  ")
    assert reply.type == "answer" and "9.99%" in reply.message


def test_a_very_long_message_is_cut_to_the_configured_length_before_anything_else_reads_it(spy):
    llm = FakeLLM(f"The expense ratio of {MID_NAME} is 9.99%.")
    message = "Expense ratio of HDFC Mid Cap Fund? " + "padding " * 500
    build(spy, llm, max_query_chars=60).answer(message)
    ((_, user),) = llm.calls
    question_line = next(line for line in user.splitlines() if line.startswith("Question:"))
    assert len(question_line) <= len("Question: ") + 60


# --- failures -----------------------------------------------------------------------------------


def test_an_unexpected_failure_is_an_error_reply_not_an_exception(tiny_retriever, capsys):
    pipeline = build(Exploding(RuntimeError("boom: secret-marker-5521")))
    reply = pipeline.answer("Expense ratio of HDFC Mid Cap Fund?")
    assert (reply.type, reply.source, reply.last_updated) == ("error", None, None)
    assert reply.message == load_messages().error
    err = capsys.readouterr().err
    assert "secret-marker-5521" not in err and "Expense ratio" not in err
    (event,) = logged(err)
    assert event["event"] == "pipeline.error" and event["error"] == "RuntimeError"


def test_an_unusable_index_is_an_error_reply(tmp_path):
    from rag.retrieve import Retriever

    bad = Retriever(settings=Settings(_env_file=None, chroma_path=tmp_path / "nothing"))
    assert build(bad).answer("Expense ratio of HDFC Mid Cap Fund?").type == "error"


# --- the log and privacy ------------------------------------------------------------------------


def test_one_event_is_logged_per_question_with_what_happened_and_how_long(spy, capsys):
    llm = FakeLLM(f"The expense ratio of {MID_NAME} is 9.99%.")
    build(spy, llm).answer("Expense ratio of HDFC Mid Cap Fund?")
    (event,) = logged(capsys.readouterr().err)
    assert event["event"] == "pipeline.request" and event["type"] == "answer"
    assert event["intent"] == "factual" and event["rule"] == "default"
    assert event["scheme_ids"] == [MID] and event["fact_keys"] == ["expense_ratio"]
    assert event["source_id"] == MID and event["confident"] is True and event["top_score"] > 0.5
    assert (event["llm_used"], event["fallback_used"], event["llm_calls"]) == (True, False, 1)
    assert event["reasons"] == []
    for field in ("retrieve_ms", "llm_ms", "total_ms"):
        assert isinstance(event[field], float) and event[field] >= 0
    assert event["total_ms"] >= event["retrieve_ms"]


def test_the_log_says_when_the_answer_came_from_the_fallback_and_why(spy, capsys):
    build(spy, FakeLLM(LLMUnavailable("down"))).answer("Expense ratio of HDFC Mid Cap Fund?")
    (event,) = logged(capsys.readouterr().err)
    assert (event["llm_used"], event["fallback_used"]) == (False, True)
    assert event["reasons"] == ["llm_unavailable"]


def test_a_refusal_logs_the_rule_that_fired_and_nothing_of_the_question(spy, capsys):
    build(spy).answer("zebra7391 Should I buy HDFC Mid Cap Fund?")
    (event,) = logged(capsys.readouterr().err)
    assert (event["type"], event["intent"], event["rule"]) == (
        "refusal",
        "advice",
        "advice.should_i",
    )
    assert "retrieve_ms" not in event  # nothing was retrieved


def test_a_personal_data_block_logs_only_the_kinds(spy, capsys):
    build(spy).answer("My PAN is ABCDE1234F")
    (event,) = logged(capsys.readouterr().err)
    assert (event["type"], event["intent"], event["pii_kinds"]) == ("pii_blocked", "pii", ["pan"])


MARKED = [
    "zebra7391 What is the expense ratio of HDFC Mid Cap Fund?",
    "zebra7392 Should I buy HDFC Mid Cap Fund?",
    "zebra7393 What are the returns of ELSS?",
    "zebra7394 Expense ratio of SBI Bluechip Fund",
    "zebra7395 exit load?",
    "zebra7396 expense ratio of large cap and mid cap",
    "zebra7397 When was HDFC Mid Cap Fund launched?",
    "zebra7398 What is the capital of France?",
    "zebra7399 what is exit load",
    "zebra7400 How to redeem HDFC Mid Cap Fund?",
    "zebra7401 My PAN is ABCDE1234F",
]


def test_no_question_text_ever_reaches_the_log_whatever_happens_to_it(spy, capsys):
    pipelines = [
        build(spy, FakeLLM("The expense ratio is 9.99%.")),
        build(spy, FakeLLM(LLMUnavailable("down"))),
        build(spy, None, debug=True),
    ]
    for pipeline in pipelines:
        for message in MARKED:
            pipeline.answer(message)
    err = capsys.readouterr().err
    assert len(logged(err)) == len(MARKED) * len(pipelines)
    assert "zebra7" not in err
    for phrase in ("expense ratio", "Should I", "launched", "capital of France", "ABCDE1234F"):
        assert phrase.lower() not in err.lower()


def test_debug_information_is_attached_only_when_asked_for_and_holds_no_question_text(spy):
    plain = build(spy).answer("zebra7391 Expense ratio of HDFC Mid Cap Fund?")
    assert plain.debug is None
    debug = build(spy, debug=True).answer("zebra7391 Expense ratio of HDFC Mid Cap Fund?").debug
    assert set(debug) == {"scheme_ids", "fact_keys", "top_score", "llm_used", "latency_ms"}
    assert debug["scheme_ids"] == [MID] and debug["fact_keys"] == ["expense_ratio"]
    assert "zebra7" not in json.dumps(debug)


def test_every_kind_of_reply_is_a_valid_chat_response_with_exactly_one_source(spy):
    pipeline = build(spy, None)
    for message in [*MARKED, "", "Expense ratio of HDFC Mid Cap Fund?"]:
        reply = pipeline.answer(message)
        assert ChatResponse.model_validate(reply.model_dump()) == reply
        assert reply.source is not None, (reply.type, message)
        one_source(reply)


# --- building it and the command line -----------------------------------------------------------


def test_from_settings_uses_the_model_only_when_a_key_is_set_and_wanted():
    keyless = Pipeline.from_settings(Settings(_env_file=None))
    assert keyless.llm is None
    keyed = Settings(_env_file=None, groq_api_key="gsk_FAKE_key_for_tests_0123456789")
    assert Pipeline.from_settings(keyed).llm is not None
    assert Pipeline.from_settings(keyed, use_llm=False).llm is None
    assert list(keyless.composer.corpus) == list(SOURCES)  # the real processed documents


def test_the_command_line_prints_the_reply_as_json(monkeypatch, capsys, spy):
    monkeypatch.setattr(
        pipeline_module.Pipeline, "from_settings", classmethod(lambda cls, *a, **k: build(spy))
    )
    assert main(["Expense", "ratio", "of", "HDFC", "Mid", "Cap", "Fund?"]) == 0
    out = capsys.readouterr().out
    reply = ChatResponse.model_validate_json(out)
    assert reply.type == "answer" and "9.99%" in reply.message


def test_the_command_line_can_force_facts_only(monkeypatch, spy):
    seen: list[bool] = []

    def fake(cls, settings=None, *, use_llm=True):
        seen.append(use_llm)
        return build(spy)

    monkeypatch.setattr(pipeline_module.Pipeline, "from_settings", classmethod(fake))
    main(["--no-llm", "ELSS lock-in?"])
    main(["ELSS lock-in?"])
    assert seen == [False, True]


@pytest.mark.parametrize(
    "error", [CorpusError("no processed document"), IndexMismatch("old index")]
)
def test_the_command_line_reports_a_missing_corpus_or_index_and_exits_1(monkeypatch, capsys, error):
    def fail(cls, *a, **k):
        raise error

    monkeypatch.setattr(pipeline_module.Pipeline, "from_settings", classmethod(fail))
    assert main(["anything"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and str(error) in captured.err


def test_the_command_line_exits_1_when_the_reply_is_an_error(monkeypatch, capsys):
    monkeypatch.setattr(
        pipeline_module.Pipeline,
        "from_settings",
        classmethod(
            lambda cls, *a, **k: type(
                "P",
                (),
                {
                    "retriever": type("R", (), {"warm": lambda self: None})(),
                    "answer": lambda self, q: build(Exploding(RuntimeError("x"))).answer(q),
                },
            )()
        ),
    )
    assert main(["anything"]) == 1
    assert json.loads(capsys.readouterr().out)["type"] == "error"

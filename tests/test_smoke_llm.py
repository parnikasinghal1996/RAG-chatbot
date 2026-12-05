"""Phase 5: the live smoke script, tested with fakes (the real run is marked network)."""

from __future__ import annotations

import importlib.util
import os
import sys

import pytest

from common.errors import LLMUnavailable
from common.models import ChatResponse, SourceRef
from config.settings import PROJECT_ROOT, Settings
from ingest.sources import SOURCES
from tests.fakes import SCRAPED

_spec = importlib.util.spec_from_file_location(
    "smoke_llm_script", PROJECT_ROOT / "scripts" / "smoke_llm.py"
)
smoke = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = smoke
_spec.loader.exec_module(smoke)

KEY = "gsk_FAKE_key_for_tests_0123456789"


def reply(kind: str = "answer", llm: bool = True, ms: float = 120.0) -> ChatResponse:
    return ChatResponse(
        type=kind,
        message="A reply.",
        source=SourceRef(title="t", url=SOURCES["hdfc-amc"].url),
        last_updated=SCRAPED,
        debug={"llm_used": llm, "latency_ms": ms},
    )


class StubPipeline:
    def __init__(self, replies: list[ChatResponse]) -> None:
        self.replies, self.asked = list(replies), []

    def answer(self, question: str) -> ChatResponse:
        self.asked.append(question)
        return self.replies.pop(0)


def results(*replies: ChatResponse):
    return smoke.run(StubPipeline(list(replies)), tuple(f"q{n}" for n in range(len(replies))))


def test_there_are_five_questions_and_one_needs_the_model_to_answer():
    assert len(smoke.QUESTIONS) == 5
    assert any("redeem" in q.lower() for q in smoke.QUESTIONS)  # no stored fact for a how-to


def test_each_question_is_asked_once_and_its_reply_kept():
    pipeline = StubPipeline([reply(), reply(llm=False)])
    out = smoke.run(pipeline, ("a", "b"))
    assert pipeline.asked == ["a", "b"] and [r.llm_used for r in out] == [True, False]
    assert out[0].latency_ms == 120.0


def test_the_report_says_whose_wording_each_answer_has_and_how_long_it_took():
    text = smoke.render(results(reply(llm=True, ms=250), reply(llm=False, ms=40)))
    assert "model" in text and "stored" in text and "250" in text and "q0" in text


def test_all_answers_with_some_by_the_model_is_a_pass():
    assert smoke.problems(results(reply(), reply(llm=False), reply())) == []


def test_a_reply_that_is_not_an_answer_is_a_problem():
    found = smoke.problems(results(reply(), reply("not_found", llm=False)))
    assert found == ["not an answer: 'q1' (not_found)"]


def test_a_model_that_never_gets_an_answer_past_the_checks_is_a_problem():
    found = smoke.problems(results(reply(llm=False), reply(llm=False)))
    assert (
        len(found) == 1 and "never wrote an answer" in found[0] and "LLM_EXTRA_PARAMS" in found[0]
    )


# --- the command ----------------------------------------------------------------------------


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setattr(smoke, "get_settings", lambda: Settings(_env_file=None, groq_api_key=KEY))


def test_without_a_key_it_says_so_and_exits_1(monkeypatch, capsys):
    monkeypatch.setattr(smoke, "get_settings", lambda: Settings(_env_file=None))
    assert smoke.main([]) == 1
    assert "GROQ_API_KEY is not set" in capsys.readouterr().err


def test_a_model_the_key_cannot_use_is_reported_before_any_question_is_asked(
    keyed, monkeypatch, capsys
):
    class NoSuchModel:
        def __init__(self, settings) -> None: ...

        def check_model(self):
            raise LLMUnavailable(
                "model 'x' is not available to this API key. Set GROQ_MODEL to one of: a"
            )

    monkeypatch.setattr(smoke, "GroqLLM", NoSuchModel)
    monkeypatch.setattr(smoke, "Pipeline", lambda *a, **k: pytest.fail("asked a question anyway"))
    assert smoke.main([]) == 1
    assert "Set GROQ_MODEL to one of: a" in capsys.readouterr().err


def test_a_healthy_model_and_good_answers_exit_0(keyed, monkeypatch, capsys):
    class Healthy:
        def __init__(self, settings) -> None: ...

        def check_model(self):
            return ("m-a", "m-b")

    replies = [reply() for _ in smoke.QUESTIONS]
    monkeypatch.setattr(smoke, "GroqLLM", Healthy)
    monkeypatch.setattr(smoke, "Retriever", lambda settings=None: object())
    monkeypatch.setattr(smoke, "load_corpus_info", lambda: {})
    monkeypatch.setattr(smoke, "Pipeline", lambda *a, **k: StubPipeline(replies))
    assert smoke.main([]) == 0
    out = capsys.readouterr().out
    assert (
        "available (2 models on this key)" in out
        and "OK: 5 of 5 answers were the model's own" in out
    )


def test_a_run_where_the_model_never_answers_exits_1(keyed, monkeypatch, capsys):
    class Healthy:
        def __init__(self, settings) -> None: ...

        def check_model(self):
            return ("m-a",)

    replies = [reply(llm=False) for _ in smoke.QUESTIONS]
    monkeypatch.setattr(smoke, "GroqLLM", Healthy)
    monkeypatch.setattr(smoke, "Retriever", lambda settings=None: object())
    monkeypatch.setattr(smoke, "load_corpus_info", lambda: {})
    monkeypatch.setattr(smoke, "Pipeline", lambda *a, **k: StubPipeline(replies))
    assert smoke.main([]) == 1
    assert "never wrote an answer" in capsys.readouterr().err


@pytest.mark.network
def test_the_live_run_succeeds_and_confirms_the_model_exists():
    """Needs GROQ_API_KEY and access to api.groq.com: `make test-network`."""
    if not os.environ.get("GROQ_API_KEY"):
        pytest.skip("GROQ_API_KEY is not set")
    assert smoke.main([]) == 0

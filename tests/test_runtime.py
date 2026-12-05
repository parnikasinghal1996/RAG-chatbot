"""Phase 6: start-up (ARCHITECTURE 5.6 and 9): what stops the app from starting, what only makes
it unhealthy, how the model is checked, and the command that runs it."""

from __future__ import annotations

import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import main as main_module
from app import runtime as runtime_module
from app.main import CHAT_PATH, create_app
from app.runtime import TrackedLLM, build_runtime
from common.errors import (
    CorpusError,
    IndexMismatch,
    IndexMissing,
    LLMRateLimited,
    LLMUnavailable,
    StartupError,
)
from config.settings import Settings
from rag.compose import load_messages
from tests.fakes import CheckedLLM, FakeLLM, make_corpus

MESSAGES = load_messages()
BAD_MODEL = (
    "model 'qwen/not-a-model' is not available to this API key. Set GROQ_MODEL to one of: a, b"
)
ASK = "Expense ratio of HDFC Mid Cap Fund?"
ANSWER = "The expense ratio of Synthetic Mid Cap Fund Direct Growth is 9.99%."


@pytest.fixture(autouse=True)
def synthetic_corpus(monkeypatch):
    """The pages' titles and dates, without depending on what is in ``data/processed``."""
    monkeypatch.setattr(runtime_module, "load_corpus_info", lambda: make_corpus())


def settings(**changes) -> Settings:
    return Settings(_env_file=None, **changes)


class StubRetriever:
    """All ``build_runtime`` needs from a retriever: ``warm`` (which may fail) and ``count``."""

    def __init__(self, warm_error: BaseException | None = None, count: int = 105) -> None:
        self.warm_error, self._count, self.warmed = warm_error, count, False

    def warm(self) -> None:
        self.warmed = True
        if self.warm_error is not None:
            raise self.warm_error

    def count(self) -> int:
        return self._count

    def retrieve(self, prep):  # pragma: no cover - never reached in these tests
        raise AssertionError("not used")


# --- the model --------------------------------------------------------------------------------


def test_a_model_the_key_can_use_gives_a_healthy_runtime(tiny_retriever):
    llm = CheckedLLM(ANSWER)
    runtime = build_runtime(settings(), retriever=tiny_retriever, llm=llm)
    assert llm.checks == 1  # checked once, at start-up
    assert runtime.health() == {
        "status": "ok",
        "index_count": runtime.index_count(),
        "embedding_model": "sentence-transformers/all-MiniLM-L6-v2",
        "llm": "ok",
    }
    assert runtime.index_count() > 0 and runtime.problem is None
    assert runtime.pipeline.answer(ASK).message == ANSWER  # the model's own wording


def test_a_model_id_the_key_cannot_use_stops_start_up(tiny_retriever):
    llm = CheckedLLM(check_error=LLMUnavailable(BAD_MODEL))
    with pytest.raises(StartupError) as caught:
        build_runtime(settings(allow_no_llm=False), retriever=tiny_retriever, llm=llm)
    message = str(caught.value)
    assert BAD_MODEL in message and "ALLOW_NO_LLM=true" in message


def test_the_same_failure_only_turns_the_model_off_when_that_is_allowed(tiny_retriever):
    llm = CheckedLLM(check_error=LLMUnavailable(BAD_MODEL))
    runtime = build_runtime(settings(allow_no_llm=True), retriever=tiny_retriever, llm=llm)
    health = runtime.health()
    assert health["llm"] == "disabled" and health["status"] == "degraded"
    reply = runtime.pipeline.answer(ASK)  # still answers, from the stored fact
    assert reply.type == "answer" and "9.99%" in reply.message
    assert llm.calls == []  # a model that failed its check is never used


def test_a_rejected_key_is_reported_the_same_way(tiny_retriever):
    error = LLMUnavailable(
        "Groq rejected the API key (AuthenticationError (HTTP 401)); check GROQ_API_KEY"
    )
    with pytest.raises(StartupError, match="check GROQ_API_KEY.*ALLOW_NO_LLM=true"):
        build_runtime(settings(), retriever=tiny_retriever, llm=CheckedLLM(check_error=error))


def test_no_key_stops_start_up_unless_facts_only_is_allowed():
    retriever = StubRetriever()
    with pytest.raises(StartupError, match=r"GROQ_API_KEY is not set.*ALLOW_NO_LLM=true"):
        build_runtime(settings(allow_no_llm=False), retriever=retriever, llm=None)
    assert not retriever.warmed  # failed before the slow part
    runtime = build_runtime(settings(allow_no_llm=True), retriever=retriever, llm=None)
    assert runtime.health()["llm"] == "disabled"


def test_the_model_is_built_from_the_settings_unless_one_is_given(monkeypatch):
    built = []

    def fake_build(config):
        built.append(config)
        return CheckedLLM()

    monkeypatch.setattr(runtime_module, "build_llm", fake_build)
    config = settings(groq_api_key="not-a-real-key")
    runtime = build_runtime(config, retriever=StubRetriever())
    assert built == [config] and runtime.health()["llm"] == "ok"


def test_a_double_with_nothing_to_check_is_trusted(tiny_retriever):
    runtime = build_runtime(settings(), retriever=tiny_retriever, llm=FakeLLM(ANSWER))
    assert runtime.health()["llm"] == "ok"


# --- the index --------------------------------------------------------------------------------


def test_no_index_starts_unhealthy_instead_of_crashing():
    runtime = build_runtime(
        settings(allow_no_llm=True),
        retriever=StubRetriever(
            IndexMissing("collection 'hdfc_mf_faq' does not exist; run `make embed`")
        ),
        llm=None,
    )
    assert runtime.pipeline is None and "make embed" in runtime.problem
    assert runtime.health()["status"] == "unhealthy"


def test_an_empty_index_is_unhealthy_too():
    runtime = build_runtime(settings(allow_no_llm=True), retriever=StubRetriever(count=0), llm=None)
    assert runtime.pipeline is None and "empty" in runtime.problem
    assert runtime.health() == {
        "status": "unhealthy",
        "index_count": 0,
        "embedding_model": "sentence-transformers/all-MiniLM-L6-v2",
        "llm": "disabled",
    }


def test_an_index_built_for_something_else_stops_start_up():
    error = IndexMismatch(
        "index 'x' cannot be used: it was built with embedding model 'other'. Run `make embed`."
    )
    with pytest.raises(StartupError, match="built with embedding model 'other'"):
        build_runtime(settings(allow_no_llm=True), retriever=StubRetriever(error), llm=None)


def test_a_missing_embedding_model_stops_start_up_with_what_to_run():
    error = FileNotFoundError("embedding model not found in /x/models. Run `make setup`")
    with pytest.raises(StartupError, match="Run `make setup`"):
        build_runtime(settings(allow_no_llm=True), retriever=StubRetriever(error), llm=None)


def test_a_damaged_index_stops_start_up_without_a_traceback_in_the_message():
    with pytest.raises(StartupError) as caught:
        build_runtime(
            settings(allow_no_llm=True),
            retriever=StubRetriever(RuntimeError("sqlite3 ...")),
            llm=None,
        )
    assert "RuntimeError" in str(caught.value) and "make embed" in str(caught.value)


def test_missing_pages_stop_start_up(monkeypatch):
    def refuse():
        raise CorpusError("hdfc-amc.json is unreadable or invalid (ValueError)")

    monkeypatch.setattr(runtime_module, "load_corpus_info", refuse)
    with pytest.raises(StartupError, match="hdfc-amc.json.*make load"):
        build_runtime(settings(allow_no_llm=True), retriever=StubRetriever(), llm=None)


def test_hugging_face_is_kept_offline_before_anything_loads(monkeypatch):
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        monkeypatch.delenv(name, raising=False)
    build_runtime(settings(allow_no_llm=True), retriever=StubRetriever(), llm=None)
    assert os.environ["HF_HUB_OFFLINE"] == "1" and os.environ["TRANSFORMERS_OFFLINE"] == "1"


# --- through the app's own start-up (the lifespan) --------------------------------------------


def test_the_app_refuses_to_start_on_a_bad_model_id_unless_facts_only_is_allowed(monkeypatch):
    monkeypatch.setattr(
        runtime_module,
        "build_llm",
        lambda config: CheckedLLM(check_error=LLMUnavailable(BAD_MODEL)),
    )
    config = settings(groq_api_key="not-a-real-key", allow_no_llm=False)
    with pytest.raises(StartupError, match="qwen/not-a-model"):
        with TestClient(create_app(settings=config)):
            pytest.fail("the app started")


def test_the_app_starts_with_facts_only_when_allowed_and_health_says_so(
    monkeypatch, tiny_retriever
):
    monkeypatch.setattr(
        runtime_module,
        "build_llm",
        lambda config: CheckedLLM(check_error=LLMUnavailable(BAD_MODEL)),
    )
    monkeypatch.setattr(runtime_module, "Retriever", lambda settings=None: tiny_retriever)
    config = settings(groq_api_key="not-a-real-key", allow_no_llm=True, rate_limit_per_min=100)
    with TestClient(create_app(settings=config)) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["llm"] == "disabled" and health.json()["status"] == "degraded"
        reply = client.post(CHAT_PATH, json={"message": ASK}).json()
        assert reply["type"] == "answer" and "9.99%" in reply["message"]


def test_the_app_starts_when_there_is_no_index_and_says_it_is_unhealthy(monkeypatch):
    monkeypatch.setattr(
        runtime_module, "Retriever", lambda settings=None: StubRetriever(IndexMissing("no index"))
    )
    config = settings(allow_no_llm=True)
    monkeypatch.setattr(runtime_module, "build_llm", lambda config: None)
    with TestClient(create_app(settings=config)) as client:
        assert client.get("/api/health").status_code == 503
        response = client.post(CHAT_PATH, json={"message": ASK})
        assert response.status_code == 503 and response.json()["message"] == MESSAGES.maintenance


# --- remembering whether the model works ------------------------------------------------------


def test_the_model_is_reported_unavailable_after_a_failed_call_and_ok_again_after_a_good_one():
    tracked = TrackedLLM(FakeLLM(LLMUnavailable("down"), LLMRateLimited("429"), "fine"))
    assert tracked.last_call_ok
    with pytest.raises(LLMUnavailable):
        tracked.complete("s", "u")
    assert not tracked.last_call_ok
    with pytest.raises(LLMRateLimited):
        tracked.complete("s", "u")
    assert not tracked.last_call_ok
    assert tracked.complete("s", "u") == "fine"
    assert tracked.last_call_ok


def test_a_failure_that_is_not_the_models_is_not_swallowed_or_counted():
    tracked = TrackedLLM(FakeLLM(ValueError("a bug")))
    with pytest.raises(ValueError, match="a bug"):
        tracked.complete("s", "u")
    assert tracked.last_call_ok  # not a model outage


def test_health_follows_the_model_while_the_app_runs(tiny_retriever):
    llm = CheckedLLM(LLMUnavailable("down"), ANSWER)
    runtime = build_runtime(settings(), retriever=tiny_retriever, llm=llm)
    assert runtime.health()["llm"] == "ok"
    first = runtime.pipeline.answer(ASK)  # the model is down: the stored fact answers
    assert first.type == "answer" and "9.99%" in first.message
    assert runtime.health()["llm"] == "unavailable" and runtime.health()["status"] == "degraded"
    assert runtime.pipeline.answer(ASK).message == ANSWER  # the model is back
    assert runtime.health()["llm"] == "ok" and runtime.health()["status"] == "ok"


# --- the command ------------------------------------------------------------------------------


class Served:
    """Replaces ``uvicorn.run`` and records how it was called."""

    def __init__(self) -> None:
        self.calls: list[tuple[tuple, dict]] = []

    def __call__(self, *args, **kwargs) -> None:
        self.calls.append((args, kwargs))


@pytest.fixture
def served(monkeypatch) -> Served:
    served = Served()
    monkeypatch.setattr(main_module.uvicorn, "run", served)
    return served


def test_main_serves_the_app_with_the_access_log_off(monkeypatch, served, tiny_retriever):
    runtime = build_runtime(settings(), retriever=tiny_retriever, llm=CheckedLLM())
    monkeypatch.setattr(main_module, "build_runtime", lambda: runtime)
    assert main_module.main([]) == 0
    ((args, kwargs),) = served.calls
    assert isinstance(args[0], FastAPI) and args[0].state.runtime is runtime  # built once, reused
    assert (kwargs["host"], kwargs["port"]) == ("127.0.0.1", 8000)
    assert kwargs["access_log"] is False  # uvicorn's access log prints every visitor's address


def test_main_takes_a_host_and_a_port(monkeypatch, served, tiny_retriever):
    runtime = build_runtime(settings(), retriever=tiny_retriever, llm=CheckedLLM())
    monkeypatch.setattr(main_module, "build_runtime", lambda: runtime)
    assert main_module.main(["--host", "0.0.0.0", "--port", "9001"]) == 0
    assert (served.calls[0][1]["host"], served.calls[0][1]["port"]) == ("0.0.0.0", 9001)


def test_main_can_be_told_to_use_no_model_even_when_a_key_is_set(
    monkeypatch, served, tiny_retriever
):
    seen = {}

    def fake_build(config=None, **kwargs):
        seen.update(settings=config, **kwargs)
        return build_runtime(settings(allow_no_llm=True), retriever=tiny_retriever, llm=None)

    monkeypatch.setattr(main_module, "build_runtime", fake_build)
    monkeypatch.setattr(
        main_module,
        "get_settings",
        lambda: settings(groq_api_key="a-key-that-is-set", allow_no_llm=False),
    )
    assert main_module.main(["--no-llm"]) == 0
    assert seen["llm"] is None and seen["settings"].allow_no_llm is True  # no key needed, none used
    assert len(served.calls) == 1


def test_main_prints_what_to_change_and_does_not_serve_when_start_up_fails(
    monkeypatch, served, capsys
):
    def refuse():
        raise StartupError("GROQ_API_KEY is not set. Fix that, or set ALLOW_NO_LLM=true.")

    monkeypatch.setattr(main_module, "build_runtime", refuse)
    assert main_module.main([]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: GROQ_API_KEY is not set") and "Traceback" not in err
    assert served.calls == []


def test_main_warns_when_it_starts_without_an_index(monkeypatch, served, capsys):
    runtime = build_runtime(
        settings(allow_no_llm=True), retriever=StubRetriever(IndexMissing("no index")), llm=None
    )
    monkeypatch.setattr(main_module, "build_runtime", lambda: runtime)
    assert main_module.main([]) == 0 and len(served.calls) == 1
    assert "starting without an index" in capsys.readouterr().err

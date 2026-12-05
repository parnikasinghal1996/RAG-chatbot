"""Phase 5: the Groq client. It is exercised against a fake `groq` client, with the SDK's real
exception classes, so no network is used. Secrets in these tests are fake."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import groq
import httpx
import pytest

from common.errors import LLMRateLimited, LLMUnavailable
from config.settings import Settings
from rag.llm import DEFAULT_PARAMS, RESERVED_PARAMS, GroqLLM, LLMClient, build_llm
from tests.fakes import FakeLLM

KEY = "gsk_FAKE_secret_value_for_tests_0123456789"
PROMPT_SECRET = "the user prompt with PRIVATE words"
REQUEST = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


def settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, groq_api_key=KEY, **overrides)


def status_error(cls: type[groq.APIStatusError], code: int) -> groq.APIStatusError:
    response = httpx.Response(code, request=REQUEST, json={"error": {"message": PROMPT_SECRET}})
    return cls(f"server said: {PROMPT_SECRET} {KEY}", response=response, body=None)


class FakeGroq:
    """Just enough of the Groq client: chat.completions.create and models.list."""

    def __init__(self, reply: Any = "ok", error: Exception | None = None, models=("m-a", "m-b")):
        self.reply, self.error, self.model_ids = reply, error, models
        self.calls: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self.models = SimpleNamespace(list=self._list)

    def _create(self, **kwargs: Any):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        if isinstance(self.reply, SimpleNamespace):
            return self.reply
        message = SimpleNamespace(content=self.reply)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    def _list(self):
        if self.error:
            raise self.error
        return SimpleNamespace(data=[SimpleNamespace(id=i) for i in self.model_ids])


# --- the request --------------------------------------------------------------------------------


def test_a_call_sends_the_model_both_messages_and_the_default_parameters():
    fake = FakeGroq("The ratio is 9.99%.")
    llm = GroqLLM(settings(groq_model="some/model"), client=fake)
    assert llm.complete("SYSTEM TEXT", "USER TEXT") == "The ratio is 9.99%."
    (call,) = fake.calls
    assert call == {
        "model": "some/model",
        "messages": [
            {"role": "system", "content": "SYSTEM TEXT"},
            {"role": "user", "content": "USER TEXT"},
        ],
        "temperature": 0,
        "max_completion_tokens": 200,
    }
    assert DEFAULT_PARAMS == {"temperature": 0, "max_completion_tokens": 200}


def test_extra_parameters_are_passed_through_and_may_override_the_defaults():
    extra = {"reasoning_effort": "none", "reasoning_format": "hidden", "max_completion_tokens": 900}
    fake = FakeGroq()
    GroqLLM(settings(llm_extra_params=extra), client=fake).complete("s", "u")
    call = fake.calls[0]
    assert call["reasoning_effort"] == "none" and call["reasoning_format"] == "hidden"
    assert call["max_completion_tokens"] == 900 and call["temperature"] == 0


@pytest.mark.parametrize("name", sorted(RESERVED_PARAMS))
def test_extra_parameters_cannot_replace_the_model_the_messages_or_streaming(name: str):
    with pytest.raises(ValueError, match=f"LLM_EXTRA_PARAMS may not set {name}"):
        GroqLLM(settings(llm_extra_params={name: "x"}), client=FakeGroq())


@pytest.mark.parametrize(
    "reply",
    [None, "", SimpleNamespace(choices=[]), SimpleNamespace(choices=None), SimpleNamespace()],
)
def test_an_empty_or_odd_reply_is_an_empty_string_not_a_crash(reply):
    assert GroqLLM(settings(), client=FakeGroq(reply)).complete("s", "u") == ""


# --- building the client ------------------------------------------------------------------------


def test_the_client_is_built_on_first_use_with_the_key_the_timeout_and_no_retries(monkeypatch):
    built: list[dict[str, Any]] = []

    class Recorder(FakeGroq):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__("hi")
            built.append(kwargs)

    monkeypatch.setattr(groq, "Groq", Recorder)
    llm = GroqLLM(settings(llm_timeout_s=7.5))
    assert built == []  # nothing is built until it is needed
    assert llm.complete("s", "u") == "hi"
    assert built == [{"api_key": KEY, "timeout": 7.5, "max_retries": 0}]
    llm.complete("s", "u")
    assert len(built) == 1  # and only once


def test_without_a_key_the_first_call_fails_clearly_but_building_the_llm_does_not():
    llm = GroqLLM(Settings(_env_file=None))
    with pytest.raises(LLMUnavailable, match="GROQ_API_KEY is not set"):
        llm.complete("s", "u")
    with pytest.raises(LLMUnavailable, match="GROQ_API_KEY is not set"):
        llm.check_model()


def test_build_llm_returns_the_model_only_when_a_key_is_configured():
    assert build_llm(Settings(_env_file=None)) is None
    assert isinstance(build_llm(settings()), GroqLLM)


def test_the_model_and_fakes_satisfy_the_interface():
    assert isinstance(GroqLLM(settings(), client=FakeGroq()), LLMClient)
    assert isinstance(FakeLLM(), LLMClient)


# --- failures -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "expected", "fragment"),
    [
        (status_error(groq.RateLimitError, 429), LLMRateLimited, "rate limited (HTTP 429)"),
        (groq.APITimeoutError(request=REQUEST), LLMUnavailable, "timed out"),
        (groq.APIConnectionError(request=REQUEST), LLMUnavailable, "could not connect"),
        (
            status_error(groq.AuthenticationError, 401),
            LLMUnavailable,
            "AuthenticationError (HTTP 401)",
        ),
        (status_error(groq.NotFoundError, 404), LLMUnavailable, "NotFoundError (HTTP 404)"),
        (status_error(groq.BadRequestError, 400), LLMUnavailable, "BadRequestError (HTTP 400)"),
        (
            status_error(groq.InternalServerError, 500),
            LLMUnavailable,
            "InternalServerError (HTTP 500)",
        ),
        (RuntimeError(f"boom {PROMPT_SECRET} {KEY}"), LLMUnavailable, "RuntimeError"),
    ],
)
def test_every_failure_becomes_an_llm_error_that_says_what_kind_and_nothing_more(
    error, expected, fragment
):
    llm = GroqLLM(settings(), client=FakeGroq(error=error))
    with pytest.raises(LLMUnavailable) as caught:
        llm.complete("s", PROMPT_SECRET)
    assert type(caught.value) is expected
    assert fragment in str(caught.value)
    for secret in (PROMPT_SECRET, KEY, "gsk_"):
        assert secret not in str(caught.value) and secret not in repr(caught.value)


def test_a_rate_limit_is_distinguishable_so_the_caller_can_wait_and_retry():
    assert issubclass(LLMRateLimited, LLMUnavailable)
    llm = GroqLLM(settings(), client=FakeGroq(error=status_error(groq.RateLimitError, 429)))
    with pytest.raises(LLMRateLimited):
        llm.complete("s", "u")
    other = GroqLLM(settings(), client=FakeGroq(error=groq.APITimeoutError(request=REQUEST)))
    with pytest.raises(LLMUnavailable) as caught:
        other.complete("s", "u")
    assert not isinstance(caught.value, LLMRateLimited)


# --- checking the model -------------------------------------------------------------------------


def test_check_model_confirms_the_configured_model_and_lists_what_is_available():
    llm = GroqLLM(settings(groq_model="m-b"), client=FakeGroq(models=("m-b", "m-a", "m-c")))
    assert llm.check_model() == ("m-a", "m-b", "m-c")


def test_a_missing_model_says_which_one_and_what_to_set_instead():
    llm = GroqLLM(settings(groq_model="qwen/qwen3.8-27b"), client=FakeGroq(models=("m-b", "m-a")))
    with pytest.raises(LLMUnavailable) as caught:
        llm.check_model()
    message = str(caught.value)
    assert "'qwen/qwen3.8-27b' is not available to this API key" in message
    assert "Set GROQ_MODEL to one of: m-a, m-b" in message


def test_a_long_model_list_is_shortened_in_the_message():
    many = tuple(f"model-{n:03d}" for n in range(40))
    llm = GroqLLM(settings(groq_model="absent"), client=FakeGroq(models=many))
    with pytest.raises(LLMUnavailable) as caught:
        llm.check_model()
    assert "model-000" in str(caught.value) and "model-039" not in str(caught.value)
    assert "and 15 more" in str(caught.value)


def test_a_key_groq_rejects_is_reported_as_the_key_not_the_model():
    llm = GroqLLM(settings(), client=FakeGroq(error=status_error(groq.AuthenticationError, 401)))
    with pytest.raises(LLMUnavailable, match="rejected the API key.*check GROQ_API_KEY") as caught:
        llm.check_model()
    assert KEY not in str(caught.value) and PROMPT_SECRET not in str(caught.value)


def test_other_failures_to_list_models_are_reported_as_such():
    llm = GroqLLM(settings(), client=FakeGroq(error=groq.APIConnectionError(request=REQUEST)))
    with pytest.raises(LLMUnavailable, match="could not list Groq models: could not connect"):
        llm.check_model()


def test_an_empty_model_list_is_a_missing_model():
    llm = GroqLLM(settings(), client=FakeGroq(models=()))
    with pytest.raises(LLMUnavailable, match="one of: none"):
        llm.check_model()

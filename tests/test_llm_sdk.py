"""Phase 5: GroqLLM driven through the real `groq` SDK against a SIMULATED server.

These tests show that the request the SDK actually sends has the shape the app intends, that
`max_retries=0` really means one request, and that real SDK failures (429, 401, 5xx, a refused
connection, a timeout) become the right errors. They say nothing about the live model: that is
`make smoke-llm`, which needs a key and access to api.groq.com. The key here is fake.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import groq
import httpx
import pytest

from common.errors import LLMRateLimited, LLMUnavailable
from config.settings import Settings
from rag.llm import GroqLLM

KEY = "gsk_FAKE_key_for_sdk_tests_0123456789"
Handler = Callable[[httpx.Request], httpx.Response]


def completion(text: str | None = "The ratio is 9.99%.") -> dict[str, Any]:
    return {
        "id": "x",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
        ],
    }


@pytest.fixture
def server(monkeypatch):
    """Route every request of the real SDK client to a handler, and record them."""
    seen: list[httpx.Request] = []
    state: dict[str, Handler] = {"handler": lambda request: httpx.Response(200, json=completion())}

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return state["handler"](request)

    class SimulatedGroq(groq.Groq):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(
                **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(respond))
            )

    monkeypatch.setattr(groq, "Groq", SimulatedGroq)
    return type("Server", (), {"seen": seen, "reply": lambda self, h: state.update(handler=h)})()


def llm(**overrides: Any) -> GroqLLM:
    return GroqLLM(Settings(_env_file=None, groq_api_key=KEY, **overrides))


def body(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content)


def error(status: int, message: str = "nope") -> Handler:
    return lambda request: httpx.Response(status, json={"error": {"message": message}})


# --- the request the SDK sends ------------------------------------------------------------------


def test_the_sdk_sends_a_chat_completion_with_the_key_the_model_the_messages_and_the_limits(server):
    assert llm(groq_model="some/model").complete("SYSTEM", "USER") == "The ratio is 9.99%."
    (request,) = server.seen
    assert request.method == "POST" and request.url.path == "/openai/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert body(request) == {
        "model": "some/model",
        "messages": [
            {"role": "system", "content": "SYSTEM"},
            {"role": "user", "content": "USER"},
        ],
        "temperature": 0,
        "max_completion_tokens": 200,
    }


def test_extra_parameters_the_sdk_knows_reach_the_request(server):
    extra = {"reasoning_effort": "none", "reasoning_format": "hidden", "max_completion_tokens": 640}
    llm(llm_extra_params=extra).complete("s", "u")
    sent = body(server.seen[0])
    assert (sent["reasoning_effort"], sent["reasoning_format"]) == ("none", "hidden")
    assert sent["max_completion_tokens"] == 640 and sent["temperature"] == 0


def test_a_parameter_the_sdk_does_not_know_fails_at_once_as_an_llm_error(server):
    with pytest.raises(LLMUnavailable, match="TypeError"):
        llm(llm_extra_params={"no_such_parameter": 1}).complete("s", "u")
    assert server.seen == []  # nothing was sent


def test_the_reply_text_is_returned_and_a_null_reply_is_empty(server):
    server.reply(lambda request: httpx.Response(200, json=completion(None)))
    assert llm().complete("s", "u") == ""


# --- failures as the SDK really raises them -----------------------------------------------------


def test_a_rate_limit_is_one_request_not_retried_by_the_sdk_and_raises_the_retryable_error(server):
    server.reply(error(429, "rate limit PRIVATE-WORDS"))
    with pytest.raises(LLMRateLimited) as caught:
        llm().complete("s", "PRIVATE-WORDS")
    assert len(server.seen) == 1  # max_retries=0: the app, not the SDK, decides about a retry
    assert "PRIVATE-WORDS" not in str(caught.value) and KEY not in str(caught.value)


@pytest.mark.parametrize(
    ("status", "fragment"),
    [
        (401, "AuthenticationError (HTTP 401)"),
        (404, "NotFoundError (HTTP 404)"),
        (400, "BadRequestError (HTTP 400)"),
    ],
)
def test_client_errors_are_llm_errors_that_say_the_status_and_nothing_else(
    server, status, fragment
):
    server.reply(error(status, f"detail with {KEY}"))
    with pytest.raises(LLMUnavailable, match=re.escape(fragment)) as caught:
        llm().complete("s", "u")
    assert not isinstance(caught.value, LLMRateLimited)
    assert KEY not in str(caught.value) and "detail" not in str(caught.value)
    assert len(server.seen) == 1


def test_a_server_error_is_not_retried_by_the_sdk_either(server):
    server.reply(error(500))
    with pytest.raises(LLMUnavailable, match="InternalServerError"):
        llm().complete("s", "u")
    assert len(server.seen) == 1


def test_a_refused_connection_and_a_timeout_are_told_apart_from_a_rate_limit(server):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def stall(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    server.reply(refuse)
    with pytest.raises(LLMUnavailable, match="could not connect") as refused:
        llm().complete("s", "u")
    server.reply(stall)
    with pytest.raises(LLMUnavailable, match="timed out") as stalled:
        llm().complete("s", "u")
    assert not isinstance(refused.value, LLMRateLimited)
    assert not isinstance(stalled.value, LLMRateLimited)
    assert len(server.seen) == 2  # one request each, never retried


# --- listing models -----------------------------------------------------------------------------


def models(*ids: str) -> Handler:
    data = [{"id": i, "object": "model", "created": 0, "owned_by": "x"} for i in ids]
    return lambda request: httpx.Response(200, json={"object": "list", "data": data})


def test_check_model_reads_the_models_the_key_can_use_through_the_sdk(server):
    server.reply(models("m-b", "m-a", "target/model"))
    assert llm(groq_model="target/model").check_model() == ("m-a", "m-b", "target/model")
    (request,) = server.seen
    assert request.method == "GET" and request.url.path == "/openai/v1/models"
    assert request.headers["authorization"] == f"Bearer {KEY}"


def test_check_model_names_the_model_that_is_missing_and_what_is_available(server):
    server.reply(models("m-a", "m-b"))
    with pytest.raises(LLMUnavailable) as caught:
        llm(groq_model="qwen/qwen3.8-27b").check_model()
    assert "'qwen/qwen3.8-27b' is not available" in str(caught.value)
    assert "Set GROQ_MODEL to one of: m-a, m-b" in str(caught.value)


def test_check_model_blames_the_key_when_groq_rejects_it(server):
    server.reply(error(401))
    with pytest.raises(LLMUnavailable, match="rejected the API key.*check GROQ_API_KEY"):
        llm().check_model()

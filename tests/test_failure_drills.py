"""Phase 7: the failure drills of the brief. Each one is run, not described.

    1. the Groq key is unset            -> the stored facts answer, and the app says so
    2. Groq answers 429, or is too slow -> a 429 is tried once more after a pause, then the stored
                                           fact answers; a timeout goes straight to the stored fact
    3. there is no index                -> the app starts unhealthy and says so (the browser's
                                           maintenance notice is in tests/e2e/test_drills.py)
    4. GROQ_MODEL is not a model        -> start-up fails with the ids to choose from; with
                                           ALLOW_NO_LLM=true it degrades to the stored facts
    5. the embedding model is not the one the index was built with, or is missing, or the index
       is damaged                       -> the real command refuses to start, with what to run

The Phase 5 and 6 tests check each piece with doubles. These send the failure through the real
pieces: the real ``groq`` SDK, real sockets (a Groq on this machine, a port nothing listens on),
a real Chroma folder, and the real ``python -m app.main`` as a process. The only thing simulated
is Groq itself, because there is no key here: these are drills of how the app copes, not a check
of Groq (that is ``make smoke-llm``, which needs a key)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import groq
import httpx
import pytest
from fastapi.testclient import TestClient

from app import runtime as runtime_module
from app.main import CHAT_PATH, create_app
from app.pipeline import Pipeline
from app.runtime import build_runtime
from common.errors import StartupError
from config.settings import PROJECT_ROOT, Settings
from rag.compose import load_messages
from rag.llm import GroqLLM, build_llm
from tests.fakes import make_corpus
from tests.serving import free_port, run_server

KEY = "gsk_FAKE_key_for_drills_0123456789"
MESSAGES = load_messages()
ASK = "Expense ratio of HDFC Mid Cap Fund?"
# What the synthetic index holds for that question, and so what the stored fact says.
STORED = "The expense ratio of Synthetic Mid Cap Fund Direct Growth is 9.99%."
INVENTED = "The expense ratio of Synthetic Mid Cap Fund Direct Growth is 99.9%."
GOOD_WORDING = "The expense ratio is 9.99%, as the scheme page shows."
LOCAL = "127.0.0.1,localhost"  # for NO_PROXY: these tests talk to this machine, never via a proxy

Handler = Callable[[httpx.Request], httpx.Response]
Respond = Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]] | None]


@pytest.fixture(autouse=True)
def synthetic_corpus(monkeypatch):
    """The synthetic index has synthetic facts, so cite synthetic pages for them."""
    monkeypatch.setattr(runtime_module, "load_corpus_info", lambda: make_corpus())


def settings(**changes: Any) -> Settings:
    return Settings(_env_file=None, **changes)


def completion(text: str) -> dict[str, Any]:
    message = {"role": "assistant", "content": text}
    return {
        "id": "x",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
    }


def models(*ids: str) -> dict[str, Any]:
    return {
        "object": "list",
        "data": [{"id": i, "object": "model", "created": 0, "owned_by": "x"} for i in ids],
    }


def error(message: str = "no") -> dict[str, Any]:
    return {"error": {"message": message}}


def groq_with(handler: Handler, **changes: Any) -> tuple[GroqLLM, list[httpx.Request]]:
    """The real ``GroqLLM`` and SDK, talking to ``handler`` instead of the internet. Also returns
    every request that was made."""
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = groq.Groq(
        api_key=KEY, max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(record))
    )
    return GroqLLM(settings(groq_api_key=KEY, **changes), client=client), seen


def refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


def reply_with(status: int, body: dict[str, Any]) -> Handler:
    return lambda request: httpx.Response(status, json=body)


def request_events(err: str) -> list[dict[str, Any]]:
    """The ``pipeline.request`` log lines in what a test captured from stderr."""
    events = []
    for line in err.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("event") == "pipeline.request":
            events.append(event)
    return events


class LocalGroq:
    """A Groq on this machine, for the real SDK and the real app to talk to over a real socket.

    ``respond(path, body)`` returns the status and JSON to answer with, or None to take the request
    and say nothing (until ``close``)."""

    def __init__(self, respond: Respond) -> None:
        self.respond = respond
        self.requests: list[tuple[str, str]] = []  # (method, path), in the order they came
        self._release = threading.Event()
        owner = self

        class Serve(BaseHTTPRequestHandler):
            def serve(self) -> None:
                size = int(self.headers.get("content-length") or 0)
                body = json.loads(self.rfile.read(size) or b"{}")
                owner.requests.append((self.command, self.path))
                reply = owner.respond(self.path, body)
                if reply is None:  # said nothing: the caller gives up first
                    owner._release.wait(timeout=10)
                    return
                status, payload = reply
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = serve

            def log_message(self, *args: object) -> None:
                return None

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Serve)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}"

    def environment(self) -> dict[str, str]:
        """What a process needs to use this Groq instead of api.groq.com."""
        return {
            "GROQ_API_KEY": KEY,
            "GROQ_BASE_URL": self.url,
            "NO_PROXY": LOCAL,
            "no_proxy": LOCAL,
        }

    def chat_requests(self) -> int:
        return sum(1 for method, _ in self.requests if method == "POST")

    def close(self) -> None:
        self._release.set()
        self._server.shutdown()
        self._server.server_close()


class State(dict):
    """What a ``LocalGroq`` says now; a test changes it to change what Groq does next."""

    def __init__(self, listed: tuple[str, ...] = ("qwen/qwen3.8-27b",), say: str = GOOD_WORDING):
        super().__init__(listed=listed, chat=(200, completion(say)))

    def respond(self, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return (200, models(*self["listed"])) if path.endswith("/models") else self["chat"]


@pytest.fixture
def local_groq(monkeypatch):
    """``local_groq(respond)`` starts a ``LocalGroq`` and points this process's SDK at it."""
    started: list[LocalGroq] = []

    def start(respond: Respond) -> LocalGroq:
        groq_server = LocalGroq(respond)
        started.append(groq_server)
        for name, value in groq_server.environment().items():
            if name != "GROQ_API_KEY":
                monkeypatch.setenv(name, value)
        return groq_server

    yield start
    for groq_server in started:
        groq_server.close()


@pytest.fixture
def index_copy(tiny_retriever, tmp_path) -> Path:
    """A private copy of the synthetic index, so a drill can damage or delete it."""
    target = tmp_path / "chroma"
    shutil.copytree(tiny_retriever.settings.chroma_path, target)
    return target


def start_command(*args: str, **environment: str) -> subprocess.CompletedProcess[str]:
    """The real ``python -m app.main``, for the drills that must stop it at start-up. It has no
    Groq key unless a test gives one. (If it did start, the timeout would end the test.)"""
    env = {k: v for k, v in os.environ.items() if k != "GROQ_API_KEY"}
    env.update(environment)
    return subprocess.run(
        [sys.executable, "-m", "app.main", *args, "--port", str(free_port())],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def stopped_with(done: subprocess.CompletedProcess[str]) -> str:
    """The one ``error:`` line a stopped command printed, after checking that it stopped the way
    an operator can act on: exit code 1, one line, no traceback, no key."""
    assert done.returncode == 1, done.stderr[-2000:]
    lines = [line for line in done.stderr.splitlines() if line.startswith("error: ")]
    assert len(lines) == 1, done.stderr[-2000:]
    assert "Traceback" not in done.stderr and KEY not in done.stderr
    return lines[0]


# --- 1. the key is unset -------------------------------------------------------------------------


def test_with_no_key_there_is_no_model_and_the_stored_fact_answers(tiny_retriever):
    config = settings(groq_api_key=None)
    assert build_llm(config) is None
    reply = Pipeline(tiny_retriever, None, config, make_corpus()).answer(ASK)
    assert (reply.type, reply.message) == ("answer", STORED)


def test_with_no_key_the_app_will_not_start_unless_facts_only_is_allowed(tiny_retriever):
    config = settings(groq_api_key=None)
    with pytest.raises(StartupError, match=r"GROQ_API_KEY is not set.*ALLOW_NO_LLM=true"):
        build_runtime(config, retriever=tiny_retriever, llm=build_llm(config))
    allowed = settings(groq_api_key=None, allow_no_llm=True)
    runtime = build_runtime(allowed, retriever=tiny_retriever, llm=build_llm(allowed))
    assert runtime.health()["status"] == "degraded" and runtime.health()["llm"] == "disabled"
    client = TestClient(create_app(runtime))
    assert client.post(CHAT_PATH, json={"message": ASK}).json()["message"] == STORED


def test_the_real_command_with_no_key_says_which_setting_to_change(index_copy, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    if Settings().groq_api_key is not None:
        pytest.skip("a Groq key is set in .env; this drill needs the app to have none")
    line = stopped_with(start_command(CHROMA_PATH=str(index_copy), ALLOW_NO_LLM="false"))
    assert "GROQ_API_KEY is not set" in line and "ALLOW_NO_LLM=true" in line


# --- 2. Groq answers 429, or is too slow ---------------------------------------------------------


def run_through(handler: Handler, retriever) -> tuple[Any, list[httpx.Request], list[float]]:
    """One question through the pipeline, with the model behind ``handler``. Returns the reply,
    the requests Groq received and the pauses the pipeline made."""
    llm, seen = groq_with(handler)
    pauses: list[float] = []
    pipeline = Pipeline(retriever, llm, settings(), make_corpus(), sleep=pauses.append)
    return pipeline.answer(ASK), seen, pauses


def test_a_rate_limit_is_tried_once_more_after_a_pause_and_then_the_stored_fact_answers(
    tiny_retriever,
):
    reply, seen, pauses = run_through(reply_with(429, error("slow down")), tiny_retriever)
    assert len(seen) == 2 and pauses == [1.0]  # asked, waited a second, asked again, stopped
    assert (reply.type, reply.message) == ("answer", STORED)


def test_a_rate_limit_that_clears_on_the_second_try_is_answered_by_the_model(tiny_retriever):
    replies = iter(
        [httpx.Response(429, json=error()), httpx.Response(200, json=completion(GOOD_WORDING))]
    )
    reply, seen, pauses = run_through(lambda request: next(replies), tiny_retriever)
    assert len(seen) == 2 and pauses == [1.0]
    assert reply.message == GOOD_WORDING  # the model's own words, once it was let through


@pytest.mark.parametrize(
    "handler",
    [refuse, reply_with(500, error()), reply_with(503, error()), reply_with(404, error())],
    ids=["connection refused", "HTTP 500", "HTTP 503", "HTTP 404"],
)
def test_any_other_failure_is_not_tried_again_and_the_stored_fact_answers(handler, tiny_retriever):
    reply, seen, pauses = run_through(handler, tiny_retriever)
    assert len(seen) == 1 and pauses == []
    assert (reply.type, reply.message) == ("answer", STORED)


def test_a_groq_too_slow_to_answer_is_given_up_on_after_the_timeout_without_a_retry(
    tiny_retriever, local_groq
):
    slow = local_groq(lambda path, body: None)  # takes the request, says nothing
    config = settings(groq_api_key=KEY, llm_timeout_s=0.3)
    pauses: list[float] = []
    pipeline = Pipeline(
        tiny_retriever, build_llm(config), config, make_corpus(), sleep=pauses.append
    )
    started = time.perf_counter()
    reply = pipeline.answer(ASK)
    assert time.perf_counter() - started < 5  # not the 10 s Groq would have kept us waiting
    assert slow.chat_requests() == 1 and pauses == []
    assert (reply.type, reply.message) == ("answer", STORED)


def test_a_port_nothing_listens_on_is_the_same_as_a_groq_that_is_down(tiny_retriever, monkeypatch):
    monkeypatch.setenv("GROQ_BASE_URL", f"http://127.0.0.1:{free_port()}")
    monkeypatch.setenv("NO_PROXY", LOCAL)
    config = settings(groq_api_key=KEY)
    reply = Pipeline(tiny_retriever, build_llm(config), config, make_corpus()).answer(ASK)
    assert (reply.type, reply.message) == ("answer", STORED)


def test_a_failed_call_is_logged_by_its_kind_and_never_with_the_key_or_the_question(
    tiny_retriever, capsys
):
    # Groq's own error text repeats the key and the question: none of it may reach the log.
    echo = error(f"bad request {KEY}: {ASK}")
    for status, handler_calls in ((429, 2), (500, 1)):
        run_through(reply_with(status, echo), tiny_retriever)
        events = request_events(capsys.readouterr().err)
        assert len(events) == 1, status
        assert events[0]["reasons"] == ["llm_unavailable"], status
        assert events[0]["llm_calls"] == handler_calls, status
        assert (events[0]["llm_used"], events[0]["fallback_used"]) == (False, True), status
    run_through(reply_with(429, echo), tiny_retriever)
    err = capsys.readouterr().err
    assert KEY not in err and "expense ratio of hdfc mid cap fund" not in err.lower()


def test_a_model_that_goes_down_is_visible_in_health_and_a_good_call_clears_it(tiny_retriever):
    now = {"handler": reply_with(500, error("down"))}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json=models("qwen/qwen3.8-27b"))
        return now["handler"](request)

    llm, _ = groq_with(handler)
    runtime = build_runtime(settings(groq_api_key=KEY), retriever=tiny_retriever, llm=llm)
    assert runtime.health()["status"] == "ok"  # the start-up check passed
    client = TestClient(create_app(runtime))
    assert client.post(CHAT_PATH, json={"message": ASK}).json()["message"] == STORED
    assert (
        client.get("/api/health").json()["status"],
        client.get("/api/health").json()["llm"],
    ) == (
        "degraded",
        "unavailable",
    )
    now["handler"] = reply_with(200, completion(GOOD_WORDING))
    assert client.post(CHAT_PATH, json={"message": ASK}).json()["message"] == GOOD_WORDING
    assert client.get("/api/health").json()["llm"] == "ok"


# --- 3. there is no index ------------------------------------------------------------------------


def test_with_the_index_deleted_the_app_starts_unhealthy_and_says_so(index_copy):
    shutil.rmtree(index_copy)
    runtime = build_runtime(settings(allow_no_llm=True, chroma_path=index_copy), llm=None)
    assert runtime.pipeline is None and "make embed" in runtime.problem
    client = TestClient(create_app(runtime))
    health = client.get("/api/health")
    assert health.status_code == 503  # a monitor that reads only the code still notices
    assert health.json()["status"] == "unhealthy" and health.json()["index_count"] == 0
    chat = client.post(CHAT_PATH, json={"message": ASK})
    assert chat.status_code == 503 and chat.json()["message"] == MESSAGES.maintenance
    assert client.get("/api/meta").status_code == 200  # the page can still say what is wrong


def test_the_real_app_with_the_index_deleted_runs_unhealthy_and_logs_why(index_copy, tmp_path):
    shutil.rmtree(index_copy)
    asked = "Expense ratio of HDFC Mid Cap Fund? (asked while the index is being rebuilt)"
    with run_server(
        tmp_path / "server.log", env={"CHROMA_PATH": str(index_copy)}, expect='"unhealthy"'
    ) as app:
        status, health = app.get("/api/health")
        assert status == 503 and health["status"] == "unhealthy" and health["index_count"] == 0
        status, chat = app.post(CHAT_PATH, {"message": asked})
        assert status == 503 and chat["type"] == "error"
        assert chat["message"] == MESSAGES.maintenance and chat["source"] is None
        assert app.get("/api/meta")[0] == 200
        log = app.log()
    assert '"event": "app.no_index"' in log and '"event": "app.started"' in log
    assert "Traceback" not in log and "asked while the index" not in log


def test_with_no_serving_index_the_app_starts_unhealthy_and_says_how_to_make_one(tmp_path):
    settings_ = settings(allow_no_llm=True, vector_backend="files", serving_dir=tmp_path / "empty")
    runtime = build_runtime(settings_, llm=None)
    assert runtime.pipeline is None and "make export" in runtime.problem
    client = TestClient(create_app(runtime))
    assert client.get("/api/health").status_code == 503
    assert client.post(CHAT_PATH, json={"message": ASK}).json()["message"] == MESSAGES.maintenance


def serving_copy(tmp_path: Path, *, model: bool = False) -> Path:
    """A private copy of the serving folder: the index, and the model only if asked."""
    target = tmp_path / "serving"
    shutil.copytree(PROJECT_ROOT / "serving" / "index", target / "index")
    if model:
        shutil.copytree(PROJECT_ROOT / "serving" / "model", target / "model")
    return target


def test_a_damaged_serving_index_stops_the_real_command_with_what_to_run(tmp_path):
    folder = serving_copy(tmp_path)
    data = bytearray((folder / "index" / "vectors.npy").read_bytes())
    data[-1] ^= 0xFF
    (folder / "index" / "vectors.npy").write_bytes(bytes(data))
    line = stopped_with(start_command("--no-llm", VECTOR_BACKEND="files", SERVING_DIR=str(folder)))
    assert "damaged" in line and "vectors.npy" in line


def test_a_missing_serving_model_stops_the_real_command_with_what_to_run(tmp_path):
    folder = serving_copy(tmp_path)  # the index, and no model beside it
    line = stopped_with(start_command("--no-llm", VECTOR_BACKEND="files", SERVING_DIR=str(folder)))
    assert "serving model" in line and "fetch_serving_assets" in line


# --- 4. GROQ_MODEL is not a model ----------------------------------------------------------------


def listing(*ids: str) -> Handler:
    return reply_with(200, models(*ids))


def test_a_model_the_key_cannot_use_stops_start_up_and_names_the_ones_it_can(tiny_retriever):
    llm, seen = groq_with(
        listing("llama-3.3-70b-versatile", "gemma2-9b-it"), groq_model="qwen/not-real"
    )
    config = settings(groq_api_key=KEY, groq_model="qwen/not-real")
    with pytest.raises(StartupError) as caught:
        build_runtime(config, retriever=tiny_retriever, llm=llm)
    message = str(caught.value)
    assert "model 'qwen/not-real' is not available to this API key" in message
    assert "Set GROQ_MODEL to one of: gemma2-9b-it, llama-3.3-70b-versatile" in message
    assert "ALLOW_NO_LLM=true" in message and KEY not in message
    assert [request.url.path for request in seen] == ["/openai/v1/models"]  # no question was sent


def test_the_same_failure_degrades_to_the_stored_facts_when_that_is_allowed(tiny_retriever):
    llm, _ = groq_with(listing("gemma2-9b-it"), groq_model="qwen/not-real")
    config = settings(groq_api_key=KEY, groq_model="qwen/not-real", allow_no_llm=True)
    runtime = build_runtime(config, retriever=tiny_retriever, llm=llm)
    assert runtime.health()["status"] == "degraded" and runtime.health()["llm"] == "disabled"
    client = TestClient(create_app(runtime))
    assert client.post(CHAT_PATH, json={"message": ASK}).json()["message"] == STORED


def test_a_model_the_key_can_use_starts_healthy(tiny_retriever):
    llm, _ = groq_with(listing("qwen/qwen3.8-27b"))
    runtime = build_runtime(settings(groq_api_key=KEY), retriever=tiny_retriever, llm=llm)
    assert runtime.health()["status"] == "ok" and runtime.health()["llm"] == "ok"


def test_a_key_groq_rejects_stops_start_up_naming_the_setting_and_not_the_key(tiny_retriever):
    llm, _ = groq_with(reply_with(401, error(f"invalid key {KEY}")))
    with pytest.raises(StartupError) as caught:
        build_runtime(settings(groq_api_key=KEY), retriever=tiny_retriever, llm=llm)
    message = str(caught.value)
    assert "rejected the API key" in message and "GROQ_API_KEY" in message
    assert "ALLOW_NO_LLM=true" in message and KEY not in message


def test_a_groq_that_cannot_be_reached_at_start_up_is_the_same_decision(tiny_retriever):
    with pytest.raises(StartupError, match="could not connect to Groq"):
        build_runtime(
            settings(groq_api_key=KEY), retriever=tiny_retriever, llm=groq_with(refuse)[0]
        )
    allowed = settings(groq_api_key=KEY, allow_no_llm=True)
    degraded = build_runtime(allowed, retriever=tiny_retriever, llm=groq_with(refuse)[0])
    assert degraded.health()["status"] == "degraded" and degraded.health()["llm"] == "disabled"


def test_the_real_command_with_a_wrong_model_id_stops_and_names_the_ones_to_choose_from(
    index_copy, local_groq
):
    groq_server = local_groq(State(listed=("gemma2-9b-it", "llama-3.3-70b-versatile")).respond)
    line = stopped_with(
        start_command(
            **groq_server.environment(), CHROMA_PATH=str(index_copy), GROQ_MODEL="qwen/not-real"
        )
    )
    assert "model 'qwen/not-real' is not available to this API key" in line
    assert "gemma2-9b-it, llama-3.3-70b-versatile" in line and "ALLOW_NO_LLM=true" in line
    assert groq_server.requests == [("GET", "/openai/v1/models")]  # asked what exists, nothing else


def test_the_real_app_with_a_wrong_model_id_and_facts_only_allowed_answers_from_the_stored_facts(
    index_copy, local_groq, tmp_path
):
    groq_server = local_groq(State(listed=("gemma2-9b-it",)).respond)
    env = {
        **groq_server.environment(),
        "CHROMA_PATH": str(index_copy),
        "GROQ_MODEL": "qwen/not-real",
        "ALLOW_NO_LLM": "true",
    }
    with run_server(tmp_path / "server.log", env=env, args=(), expect='"degraded"') as app:
        status, health = app.get("/api/health")
        assert status == 200 and health["llm"] == "disabled"
        status, chat = app.post(CHAT_PATH, {"message": ASK})
        assert status == 200 and chat["message"] == STORED
    assert groq_server.requests == [("GET", "/openai/v1/models")]  # nothing was ever asked of it
    assert KEY not in (tmp_path / "server.log").read_text()


def test_the_real_app_with_a_model_that_invents_a_figure_then_goes_down_then_recovers(
    index_copy, local_groq, tmp_path
):
    state = State(say=INVENTED)
    groq_server = local_groq(state.respond)
    env = {**groq_server.environment(), "CHROMA_PATH": str(index_copy)}
    with run_server(tmp_path / "server.log", env=env, args=(), expect='"status":"ok"') as app:
        assert app.get("/api/health")[1]["llm"] == "ok"

        # the model invents a figure: the draft and the strict retry both fail the checks
        assert app.post(CHAT_PATH, {"message": ASK})[1]["message"] == STORED
        assert groq_server.chat_requests() == 2
        assert app.get("/api/health")[1]["llm"] == "ok"  # a rejected draft is not an outage

        # Groq goes down: one try, then the stored fact; health says so
        state["chat"] = (500, error("down"))
        assert app.post(CHAT_PATH, {"message": ASK})[1]["message"] == STORED
        assert groq_server.chat_requests() == 3
        health = app.get("/api/health")[1]
        assert (health["status"], health["llm"]) == ("degraded", "unavailable")

        # Groq is back: no restart is needed, and the model's own wording is used again
        state["chat"] = (200, completion(GOOD_WORDING))
        assert app.post(CHAT_PATH, {"message": ASK})[1]["message"] == GOOD_WORDING
        assert app.get("/api/health")[1]["status"] == "ok"
        log = app.log()
    assert KEY not in log and "expense ratio of hdfc mid cap fund" not in log.lower()


# --- 5. the embedding model, or the index, is not what the app needs -----------------------------


def test_an_index_built_with_another_embedding_model_stops_the_real_command(index_copy):
    other = "sentence-transformers/some-other-model"
    line = stopped_with(start_command("--no-llm", CHROMA_PATH=str(index_copy), EMBED_MODEL=other))
    assert "built with embedding model 'sentence-transformers/all-MiniLM-L6-v2'" in line
    assert f"EMBED_MODEL is '{other}'" in line and "`make embed`" in line


def test_a_missing_embedding_model_stops_the_real_command_with_what_to_run(index_copy, tmp_path):
    nowhere = tmp_path / "no-model-here"
    line = stopped_with(
        start_command("--no-llm", CHROMA_PATH=str(index_copy), EMBED_MODEL_PATH=str(nowhere))
    )
    assert f"embedding model not found in {nowhere}" in line and "`make setup`" in line


def test_a_damaged_index_stops_the_real_command_with_what_to_run(index_copy):
    (index_copy / "chroma.sqlite3").write_bytes(os.urandom(4096))
    line = stopped_with(start_command("--no-llm", CHROMA_PATH=str(index_copy)))
    assert f"cannot open the index in {index_copy}" in line and "`make embed`" in line

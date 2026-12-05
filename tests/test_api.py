"""Phase 6: the HTTP API (ARCHITECTURE 5.6): the chat contract, what it refuses, /api/meta,
/api/health, the headers, the rate limit, and that nothing a user sends or an address reaches a
log. Most tests drive a fake pipeline; the personal-data and privacy tests use the real one on the
synthetic index."""

from __future__ import annotations

import asyncio
import json
import re

import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app import main as main_module
from app.main import CHAT_PATH, CONTENT_SECURITY_POLICY, ChatGuard, body_limit, create_app
from app.pipeline import Pipeline
from app.ratelimit import SlidingWindowLimiter
from app.runtime import Runtime
from common.models import ChatResponse
from config.settings import Settings
from ingest.sources import SOURCES, assert_allowed
from rag.compose import load_messages, make_composer
from rag.guardrails import PII_PATTERNS
from tests.fakes import SCRAPED, FakePipeline, canned_answer, make_corpus

MESSAGES = load_messages()
SETTINGS = Settings(_env_file=None, rate_limit_per_min=1000)  # most tests are not about the limit
CHAT_KEYS = {"type", "message", "source", "last_updated", "disclaimer"}


def runtime_for(pipeline, *, settings: Settings = SETTINGS, count: int = 105, llm: str = "ok"):
    corpus = make_corpus()
    return Runtime(
        settings,
        corpus,
        make_composer(corpus),
        pipeline,
        index_count=lambda: count,
        llm_state=lambda: llm,
    )


@pytest.fixture
def page(tmp_path):
    folder = tmp_path / "static"
    folder.mkdir()
    (folder / "index.html").write_text("<!doctype html><h1>the page</h1>", encoding="utf-8")
    (folder / "api").mkdir()
    (folder / "api" / "health").write_text("a file that must never be served", encoding="utf-8")
    return folder


@pytest.fixture
def make_client(page):
    def build(pipeline=None, *, runtime=None, **options) -> TestClient:
        runtime = runtime or runtime_for(pipeline or FakePipeline())
        client = options.pop("client", ("testclient", 50000))
        app = create_app(runtime, static_dir=page, **options)
        return TestClient(app, raise_server_exceptions=False, client=client)

    return build


def logged(err: str) -> list[dict]:
    return [json.loads(line) for line in err.splitlines() if line.startswith("{")]


def post(client: TestClient, message, **kwargs):
    return client.post(CHAT_PATH, json={"message": message}, **kwargs)


# --- the chat contract ------------------------------------------------------------------------


def test_chat_returns_the_chat_response_shape(make_client):
    pipeline = FakePipeline(canned_answer("The expense ratio is 9.99%."))
    response = post(make_client(pipeline), "Expense ratio of HDFC Mid Cap Fund?")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == CHAT_KEYS  # no "debug" unless there is something to show
    reply = ChatResponse.model_validate(body)  # the contract itself accepts it
    assert reply.type == "answer" and reply.message == "The expense ratio is 9.99%."
    assert assert_allowed(reply.source.url).id == "hdfc-mid-cap"
    assert body["last_updated"] == SCRAPED.isoformat()
    assert body["disclaimer"] == "Facts-only. No investment advice."


def test_the_message_reaches_the_pipeline_cleaned(make_client):
    pipeline = FakePipeline()
    client = make_client(pipeline)
    post(client, "  Expense ratio\nof\tHDFC\x00 Mid\x07 Cap?  ")
    post(client, "Exit load ₹ \U0001f600 of Large Cap")
    assert pipeline.messages == [
        "Expense ratio of HDFC Mid Cap?",
        "Exit load ₹ \U0001f600 of Large Cap",  # ordinary Unicode is kept
    ]


def test_debug_is_returned_only_when_the_pipeline_provides_it(make_client):
    with_debug = canned_answer().model_copy(
        update={"debug": {"llm_used": False, "latency_ms": 3.2}}
    )
    client = make_client(FakePipeline(with_debug, canned_answer()))
    assert post(client, "q").json()["debug"] == {"llm_used": False, "latency_ms": 3.2}
    assert "debug" not in post(client, "q").json()


@pytest.mark.parametrize("kind", ["refusal", "clarify", "not_found", "pii_blocked"])
def test_every_kind_of_reply_with_a_source_is_a_200(make_client, kind):
    composer = make_composer(make_corpus())
    replies = {
        "refusal": composer.refusal("advice"),
        "clarify": composer.clarify("no_scheme"),
        "not_found": composer.not_found(),
        "pii_blocked": composer.pii_blocked(["pan"]),
    }
    response = post(make_client(FakePipeline(replies[kind])), "q")
    assert response.status_code == 200
    assert response.json()["type"] == kind and response.json()["source"]["url"]


# --- what is refused, and that the refusal never repeats the input ----------------------------

MARKER = "ZZ-MARKER-ZZ"


def assert_error_without_echo(response, status: int, message: str, err: str = "") -> None:
    assert response.status_code == status
    body = response.json()
    assert body["type"] == "error" and body["message"] == message
    assert body["source"] is None and body["last_updated"] is None
    assert MARKER not in response.text and MARKER not in err
    assert "Traceback" not in response.text and "detail" not in body


@pytest.mark.parametrize("message", ["", "   ", "\n\t \n", "\x00\x01\x02", "   "])
def test_an_empty_message_is_a_422(make_client, message, capsys):
    client = make_client()
    response = post(client, message)
    assert_error_without_echo(response, 422, MESSAGES.request_invalid.format(max=300))


def test_a_message_over_the_limit_is_a_422_that_does_not_repeat_it(make_client, capsys):
    client = make_client()
    long = MARKER + "x" * 300
    assert_error_without_echo(
        post(client, long), 422, MESSAGES.request_invalid.format(max=300), capsys.readouterr().err
    )


def test_exactly_the_limit_is_accepted_and_one_more_is_not(make_client):
    client = make_client()
    assert post(client, "a" * 300).status_code == 200
    assert post(client, "a" * 301).status_code == 422
    assert post(client, " " + "a" * 300 + " ").status_code == 200  # the limit applies once cleaned


def test_the_limit_counts_characters_not_bytes(make_client):
    assert post(make_client(), "₹" * 300).status_code == 200  # 900 bytes, 300 characters


def test_the_limit_follows_the_setting(make_client):
    runtime = runtime_for(FakePipeline(), settings=Settings(_env_file=None, max_query_chars=20))
    client = make_client(runtime=runtime)
    assert post(client, "a" * 20).status_code == 200
    response = post(client, "a" * 21)
    assert response.status_code == 422
    assert response.json()["message"] == MESSAGES.request_invalid.format(max=20)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"message": None},
        {"message": 42},
        {"message": ["a"]},
        {"message": "ok", "extra": "field"},
        {"question": "wrong key"},
    ],
)
def test_a_body_that_is_not_a_message_is_a_422(make_client, body):
    response = make_client().post(CHAT_PATH, json=body)
    assert_error_without_echo(response, 422, MESSAGES.request_invalid.format(max=300))


@pytest.mark.parametrize(
    ("content", "content_type"),
    [
        (b"not json at all " + MARKER.encode(), "application/json"),
        (b'{"message": ', "application/json"),
        (b"message=" + MARKER.encode(), "application/x-www-form-urlencoded"),
        (b"", "application/json"),
    ],
)
def test_a_body_that_is_not_json_is_a_422_that_does_not_repeat_it(
    make_client, content, content_type, capsys
):
    response = make_client().post(
        CHAT_PATH, content=content, headers={"content-type": content_type}
    )
    assert_error_without_echo(
        response, 422, MESSAGES.request_invalid.format(max=300), capsys.readouterr().err
    )


def test_only_post_reaches_chat_and_only_get_reaches_meta_and_health(make_client):
    pipeline = FakePipeline()
    client = make_client(pipeline)
    # 404 or 405: the page's catch-all mount may answer a method the API route does not take
    assert client.get(CHAT_PATH).status_code in (404, 405)
    assert client.put(CHAT_PATH, json={"message": "q"}).status_code in (404, 405)
    assert client.post("/api/meta", json={}).status_code in (404, 405)
    assert client.post("/api/health", json={}).status_code in (404, 405)
    assert pipeline.messages == []


# --- personal data and what is logged, with the real pipeline ---------------------------------


@pytest.fixture
def real_client(make_client, tiny_retriever):
    pipeline = Pipeline(tiny_retriever, None, SETTINGS, make_corpus())
    return make_client(runtime=runtime_for(pipeline))


def test_a_message_with_a_pan_is_blocked_by_the_server(real_client):
    response = post(real_client, "My PAN is ABCDE1234F, what is the exit load?")
    body = response.json()
    assert response.status_code == 200 and body["type"] == "pii_blocked"
    assert "a PAN" in body["message"] and "ABCDE1234F" not in response.text
    assert not re.search(r"\d", body["message"])  # nothing of what was sent is repeated
    assert assert_allowed(body["source"]["url"]).id == "hdfc-amc"


@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("Aadhaar 1234 5678 9012 expense ratio", "an Aadhaar number"),
        ("call +91 98765 43210 about ELSS", "a phone number"),
        ("mail a.b@example.com the lock-in", "an email address"),
        ("OTP is 482913, exit load?", "an OTP"),
    ],
)
def test_the_other_kinds_of_personal_data_are_blocked_too(real_client, message, kind):
    body = post(real_client, message).json()
    assert body["type"] == "pii_blocked" and kind in body["message"]


def test_a_real_question_is_answered_through_the_api(real_client):
    body = post(real_client, "Expense ratio of HDFC Mid Cap Fund?").json()
    assert body["type"] == "answer" and "9.99%" in body["message"]
    assert assert_allowed(body["source"]["url"]).id == "hdfc-mid-cap"


def test_nothing_a_user_sends_reaches_any_log(real_client, capsys, caplog):
    messages = [
        "Expense ratio of HDFC Mid Cap Fund?",
        "Should I buy HDFC Mid Cap Fund? zebra-quartz",
        "My PAN is ABCDE1234F, what is the exit load?",
        "x" * 301 + " llama-giraffe",
        "How do I redeem HDFC Mid Cap? marmot-vector",
    ]
    for message in messages:
        post(real_client, message)
    real_client.post(
        CHAT_PATH, content=b"{ marmot-vector", headers={"content-type": "application/json"}
    )
    captured = capsys.readouterr()
    everything = (captured.out + captured.err + caplog.text).lower()
    for message in messages:
        for word in re.findall(r"[a-z0-9-]{6,}", message.lower()):
            if word not in {"expense", "should", "redeem"}:  # words the log itself may contain
                assert word not in everything, word
    assert "abcde1234f" not in everything


def test_every_line_logged_for_one_request_carries_its_id_and_ids_differ(real_client, capsys):
    post(real_client, "Expense ratio of HDFC Mid Cap Fund?")
    post(real_client, "Exit load of HDFC Mid Cap Fund?")
    lines = logged(capsys.readouterr().err)
    requests = [line for line in lines if line["event"] == "pipeline.request"]
    assert len(requests) == 2
    first, second = (line["request_id"] for line in requests)
    assert first != second
    assert all(re.fullmatch(r"[0-9a-f]{12}", rid) for rid in (first, second))


def test_a_request_id_is_random_not_taken_from_the_client(make_client, capsys):
    client = make_client(FakePipeline(), client=("203.0.113.9", 4242))
    client.post(CHAT_PATH, json={"message": ""}, headers={"X-Request-ID": "chosen-by-client"})
    lines = [line for line in logged(capsys.readouterr().err) if line["event"] == "api.rejected"]
    assert len(lines) == 1 and lines[0]["request_id"] != "chosen-by-client"


# --- when something goes wrong ----------------------------------------------------------------


def test_an_unexpected_exception_gives_an_error_reply_without_a_stack_trace(make_client, capsys):
    pipeline = FakePipeline(RuntimeError(f"secret internal detail {MARKER} ABCDE1234F"))
    response = post(make_client(pipeline), "Expense ratio of HDFC Mid Cap Fund?")
    assert_error_without_echo(response, 500, MESSAGES.error)
    err = capsys.readouterr().err
    assert "secret internal detail" not in response.text + err and "ABCDE1234F" not in err
    assert [e for e in logged(err) if e["event"] == "api.error"][0]["error"] == "RuntimeError"


def test_an_error_reply_from_the_pipeline_is_a_500(make_client):
    composer = make_composer(make_corpus())
    response = post(make_client(FakePipeline(composer.error())), "q")
    assert_error_without_echo(response, 500, MESSAGES.error)


def test_a_failure_outside_chat_is_the_same_generic_error(make_client, monkeypatch, capsys):
    def boom(runtime):
        raise ValueError(f"private {MARKER}")

    monkeypatch.setattr(main_module, "build_meta", boom)
    response = make_client().get("/api/meta")
    assert_error_without_echo(response, 500, MESSAGES.error, capsys.readouterr().err)


def test_without_an_index_chat_says_so_and_health_is_unhealthy(make_client):
    runtime = runtime_for(None, count=0)
    client = make_client(runtime=runtime)
    response = post(client, "Expense ratio of HDFC Mid Cap Fund?")
    assert_error_without_echo(response, 503, MESSAGES.maintenance)
    health = client.get("/api/health")
    assert health.status_code == 503 and health.json()["status"] == "unhealthy"


# --- /api/meta --------------------------------------------------------------------------------


def test_meta_has_the_copy_exactly_three_examples_and_the_exact_disclaimer(make_client):
    meta = make_client().get("/api/meta").json()
    assert meta["welcome"] == "Hi! Ask me factual questions about HDFC Mutual Fund schemes."
    assert meta["examples"] == [
        "Expense ratio of HDFC Mid Cap Fund?",
        "ELSS lock-in period?",
        "Minimum SIP for HDFC Flexi Cap Fund?",
    ]
    assert len(meta["examples"]) == 3
    assert meta["disclaimer"] == "Facts-only. No investment advice."
    assert meta["last_updated_label"] == "Last updated from sources:"
    assert meta["max_query_chars"] == 300


def test_meta_lists_exactly_the_five_allowlisted_pages_with_their_dates(make_client):
    corpus = make_client().get("/api/meta").json()["corpus"]
    assert [entry["source_id"] for entry in corpus] == list(SOURCES)
    for entry in corpus:
        assert set(entry) == {"source_id", "title", "url", "last_updated"}
        assert assert_allowed(entry["url"]).id == entry["source_id"]
        assert entry["url"] == SOURCES[entry["source_id"]].url
        assert entry["last_updated"] == SCRAPED.isoformat()


def test_a_factsheet_link_a_page_carries_is_allowed_to_be_shown_as_well(make_client):
    link = "https://example.test/factsheets/mid-cap.pdf"
    corpus = make_corpus(factsheet={"hdfc-mid-cap": link})
    runtime = Runtime(SETTINGS, corpus, make_composer(corpus), FakePipeline())
    entries = make_client(runtime=runtime).get("/api/meta").json()["corpus"]
    assert [e["url"] for e in entries].count(link) == 1
    assert len(entries) == len(SOURCES) + 1
    extra = next(e for e in entries if e["url"] == link)
    assert extra["source_id"] == "hdfc-mid-cap" and extra["title"].endswith("factsheet")


def test_meta_hands_the_browser_the_servers_own_personal_data_patterns(make_client):
    patterns = make_client().get("/api/meta").json()["pii_patterns"]
    assert patterns == [p.as_dict() for p in PII_PATTERNS]
    assert {p["kind"] for p in patterns} == {"pan", "aadhaar", "phone", "email", "otp", "account"}
    assert all(set(p) == {"kind", "pattern", "flags"} for p in patterns)


def test_meta_has_what_the_page_needs_to_block_a_message_with_the_servers_words(make_client):
    meta = make_client().get("/api/meta").json()
    block = meta["pii_block"]
    composer = make_composer(make_corpus())
    server = composer.pii_blocked(["pan", "phone"])
    named = f"{block['kinds']['pan']} and {block['kinds']['phone']}"
    assert block["message"].format(kinds=named) == server.message  # the same sentence
    assert block["source"] == {"title": server.source.title, "url": server.source.url}
    assert block["last_updated"] == server.last_updated.isoformat()


def test_meta_carries_the_remaining_sentences_the_page_needs(make_client):
    texts = make_client().get("/api/meta").json()["texts"]
    assert texts == {
        "error": MESSAGES.error,
        "network_error": MESSAGES.network_error,
        "maintenance": MESSAGES.maintenance,
        "stale_note": MESSAGES.stale_note,
    }


# --- /api/health ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "llm", "pipeline", "status", "code"),
    [
        (105, "ok", FakePipeline(), "ok", 200),
        (105, "disabled", FakePipeline(), "degraded", 200),
        (105, "unavailable", FakePipeline(), "degraded", 200),
        (0, "ok", FakePipeline(), "unhealthy", 503),
        (105, "ok", None, "unhealthy", 503),
    ],
)
def test_health_reports_each_state(make_client, count, llm, pipeline, status, code):
    client = make_client(runtime=runtime_for(pipeline, count=count, llm=llm))
    response = client.get("/api/health")
    assert response.status_code == code
    assert response.json() == {
        "status": status,
        "index_count": count,
        "embedding_model": "sentence-transformers/all-MiniLM-L6-v2",
        "llm": llm,
    }


def test_an_index_that_cannot_be_read_is_an_unhealthy_one(make_client):
    def broken() -> int:
        raise OSError("the file is gone")

    runtime = runtime_for(FakePipeline())
    runtime.index_count = broken
    response = make_client(runtime=runtime).get("/api/health")
    assert response.status_code == 503
    assert response.json()["status"] == "unhealthy" and response.json()["index_count"] == 0


# --- the page, and what comes with every response ---------------------------------------------


def test_the_page_is_served_at_the_root(make_client):
    response = make_client().get("/")
    assert response.status_code == 200 and "the page" in response.text
    assert response.headers["content-type"].startswith("text/html")


def test_an_api_route_wins_over_a_file_of_the_same_name(make_client, page):
    assert (page / "api" / "health").is_file()
    response = make_client().get("/api/health")
    assert response.json()["status"] == "ok" and "must never be served" not in response.text


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/api/docs"])
def test_there_are_no_interactive_docs(make_client, path):
    assert make_client().get(path).status_code == 404  # they would load scripts from a CDN


def test_the_content_security_policy_allows_only_this_origin():
    directives = dict(part.split(" ", 1) for part in CONTENT_SECURITY_POLICY.split("; "))
    assert directives["default-src"] == "'self'" and directives["script-src"] == "'self'"
    assert directives["style-src"] == "'self'" and directives["connect-src"] == "'self'"
    assert directives["frame-ancestors"] == "'none'" and directives["object-src"] == "'none'"
    assert "unsafe" not in CONTENT_SECURITY_POLICY and "http" not in CONTENT_SECURITY_POLICY


@pytest.mark.parametrize(
    "request_args",
    [
        ("get", "/"),
        ("get", "/api/meta"),
        ("get", "/api/health"),
        ("get", "/no/such/page"),
        ("post", CHAT_PATH),
    ],
)
def test_every_response_carries_the_security_headers(make_client, request_args):
    method, path = request_args
    kwargs = {"json": {"message": "q"}} if method == "post" else {}
    response = getattr(make_client(), method)(path, **kwargs)
    assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert ("no-store" in response.headers.get("cache-control", "")) == path.startswith("/api/")


def test_the_headers_are_on_the_errors_too(make_client):
    client = make_client(limiter=SlidingWindowLimiter(1))
    post(client, "q")
    for response in (post(client, "q"), post(client, "")):  # a 429, then (also) a 429
        assert response.status_code == 429
        assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
        assert response.headers["cache-control"] == "no-store"
    invalid = make_client().post(CHAT_PATH, json={})
    assert invalid.status_code == 422 and "content-security-policy" in invalid.headers


def test_fastapis_own_opentelemetry_recording_is_switched_off(make_client):
    # it would record validation failures with the values that failed (and, with opentelemetry-api
    # 1.46, raises on every request); see TELEMETRY_OFF in app/main.py
    app = make_client().app
    assert app._telemetry["logs"] is False and app._telemetry["tracing"] is False
    assert app._telemetry["metrics"] is False and app._telemetry["operation_spans"] is False


# --- the rate limit ---------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 5000.0

    def __call__(self) -> float:
        return self.now


def test_the_twenty_first_request_in_a_minute_is_a_429_error_reply(make_client):
    clock = Clock()
    settings = Settings(_env_file=None)  # the default limit: 20 a minute
    client = make_client(
        runtime=runtime_for(FakePipeline(), settings=settings),
        limiter=SlidingWindowLimiter(settings.rate_limit_per_min, clock=clock),
    )
    assert [post(client, "q").status_code for _ in range(20)] == [200] * 20
    response = post(client, "q")
    assert_error_without_echo(response, 429, MESSAGES.rate_limited)
    assert response.headers["retry-after"] == "60"
    clock.now += 60  # the window resets
    assert post(client, "q").status_code == 200


def test_a_rejected_request_never_reaches_the_pipeline(make_client):
    pipeline = FakePipeline()
    client = make_client(pipeline, limiter=SlidingWindowLimiter(2))
    for _ in range(5):
        post(client, "q")
    assert pipeline.messages == ["q", "q"]


def test_malformed_and_invalid_requests_count_against_the_limit_too(make_client):
    client = make_client(limiter=SlidingWindowLimiter(3))
    assert (
        client.post(
            CHAT_PATH, content=b"{", headers={"content-type": "application/json"}
        ).status_code
        == 422
    )
    assert post(client, "").status_code == 422
    assert client.post(CHAT_PATH, json={}).status_code == 422
    assert post(client, "q").status_code == 429


def test_only_chat_is_limited(make_client):
    client = make_client(limiter=SlidingWindowLimiter(1))
    post(client, "q")
    for _ in range(5):
        assert client.get("/api/meta").status_code == 200
        assert client.get("/api/health").status_code == 200
        assert client.get("/").status_code == 200


def test_each_client_address_has_its_own_allowance(make_client, page):
    limiter = SlidingWindowLimiter(1)
    first = make_client(limiter=limiter, client=("198.51.100.1", 1111))
    second = TestClient(first.app, client=("198.51.100.2", 2222))
    assert post(first, "q").status_code == 200
    assert post(first, "q").status_code == 429
    assert post(second, "q").status_code == 200  # a different address, a fresh allowance


def test_no_client_address_reaches_a_log(make_client, capsys, caplog):
    client = make_client(limiter=SlidingWindowLimiter(1), client=("203.0.113.77", 40123))
    for message in ("q", "q", ""):
        post(client, message)  # an accepted request, a rate-limited one, an invalid one
    client.get("/api/meta")
    captured = capsys.readouterr()
    everything = captured.out + captured.err + caplog.text
    assert "203.0.113.77" not in everything and "40123" not in everything
    assert "rate_limited" in everything  # ...though the event itself was logged


# --- who a request is counted against ---------------------------------------------------------

HEADER = "x-vercel-forwarded-for"


def counted_by_header(make_client, *, header: str | None = HEADER, limit: int = 1):
    """A client whose app counts requests by ``header`` (or by connection, if None)."""
    settings = Settings(_env_file=None, rate_limit_per_min=1000, client_ip_header=header)
    runtime = runtime_for(FakePipeline(), settings=settings)
    return make_client(runtime=runtime, limiter=SlidingWindowLimiter(limit))


def ask(client: TestClient, address: str | None = None, name: str = HEADER) -> int:
    headers = {} if address is None else {name: address}
    return client.post(CHAT_PATH, json={"message": "q"}, headers=headers).status_code


def test_without_a_trusted_header_no_header_is_believed(make_client):
    client = counted_by_header(make_client, header=None)
    assert ask(client, "198.51.100.1") == 200
    assert ask(client, "198.51.100.2") == 429  # a new address in a header buys nothing
    assert ask(client, "198.51.100.3", name="x-forwarded-for") == 429
    assert ask(client, "198.51.100.4", name="x-real-ip") == 429


def test_with_a_trusted_header_each_address_in_it_has_its_own_allowance(make_client):
    client = counted_by_header(make_client)
    assert ask(client, "198.51.100.1") == 200
    assert ask(client, "198.51.100.2") == 200
    assert ask(client, "198.51.100.1") == 429
    assert ask(client, "198.51.100.2") == 429


def test_the_first_address_of_a_list_is_the_visitor_and_spaces_do_not_matter(make_client):
    client = counted_by_header(make_client)
    assert ask(client, "198.51.100.1, 10.0.0.1, 10.0.0.2") == 200
    assert ask(client, "  198.51.100.1  ") == 429
    assert ask(client, "198.51.100.1,203.0.113.9") == 429
    assert ask(client, "203.0.113.9, 198.51.100.1") == 200  # a different first address


def test_one_address_written_two_ways_is_one_visitor(make_client):
    client = counted_by_header(make_client)
    assert ask(client, "2001:DB8::1") == 200
    assert ask(client, "2001:db8:0:0:0:0:0:1") == 429
    assert ask(client, "2001:0db8::0001") == 429


def test_the_header_name_is_not_case_sensitive(make_client):
    client = counted_by_header(make_client)
    assert ask(client, "198.51.100.1", name="X-Vercel-Forwarded-For") == 200
    assert ask(client, "198.51.100.1", name="x-VERCEL-forwarded-FOR") == 429


@pytest.mark.parametrize(
    "junk",
    ["not-an-address", "999.1.1.1", "1.2.3.4.5", "", " ", ",", "198.51.100.1:8080", "<script>"],
)
def test_a_value_that_is_not_an_address_falls_back_to_the_connection(make_client, junk):
    client = counted_by_header(make_client)
    assert ask(client) == 200  # counted against the connection's address
    assert ask(client, junk) == 429  # junk cannot be used to look like someone else


def test_a_missing_header_is_counted_against_the_connection(make_client):
    client = counted_by_header(make_client)
    assert ask(client) == 200 and ask(client) == 429


def test_an_address_in_the_header_reaches_no_log(make_client, capsys, caplog):
    client = counted_by_header(make_client)
    for _ in range(3):
        ask(client, "203.0.113.77")  # accepted once, then limited
    captured = capsys.readouterr()
    everything = captured.out + captured.err + caplog.text
    assert "203.0.113.77" not in everything and "rate_limited" in everything


# --- request size -----------------------------------------------------------------------------

LIMIT = body_limit(SETTINGS.max_query_chars)
REQUEST = b'{"message": "Expense ratio of HDFC Mid Cap Fund?"}'


def padded(size: int) -> bytes:
    """A valid chat request with spaces after it, ``size`` bytes in all."""
    return REQUEST + b" " * (size - len(REQUEST))


def send(client: TestClient, body: bytes, **headers: str):
    headers = {"Content-Type": "application/json", **headers}
    return client.post(CHAT_PATH, content=body, headers=headers)


def test_the_limit_is_sixteen_bytes_a_character_and_a_kilobyte_for_the_rest():
    assert body_limit(300) == 16 * 300 + 1024 == 5824
    assert body_limit(1) == 1040
    # no JSON encoding of a message of the allowed length is bigger: the worst is a character
    # outside the basic plane, which JSON writes as two six-byte escapes
    worst = json.dumps({"message": "\U0001f600" * 300}).encode()
    assert len(worst) == 300 * 12 + len('{"message": ""}') < body_limit(300)


def test_a_body_at_the_limit_is_answered_and_one_byte_more_is_refused_unread(make_client):
    pipeline = FakePipeline()
    client = make_client(pipeline)
    assert send(client, padded(LIMIT)).status_code == 200
    over = send(client, padded(LIMIT + 1))
    assert over.status_code == 413
    body = over.json()
    assert body["type"] == "error" and body["source"] is None
    assert body["message"] == MESSAGES.request_invalid.format(max=SETTINGS.max_query_chars)
    assert send(client, padded(100)).status_code == 200  # and the app carries on
    assert len(pipeline.messages) == 2  # the refused one never reached it


def test_the_refusal_has_the_security_headers_and_is_not_cached(make_client):
    over = send(make_client(), padded(LIMIT + 1))
    assert over.status_code == 413
    assert over.headers["Cache-Control"] == "no-store"
    assert over.headers["Content-Security-Policy"] == CONTENT_SECURITY_POLICY
    assert over.headers["X-Content-Type-Options"] == "nosniff"


def test_a_declared_length_over_the_limit_is_enough_to_refuse_it(make_client):
    pipeline = FakePipeline()
    over = send(make_client(pipeline), REQUEST, **{"Content-Length": str(LIMIT + 1)})
    assert over.status_code == 413 and pipeline.messages == []


def test_an_oversized_request_still_counts_against_the_rate_limit(make_client):
    client = make_client(limiter=SlidingWindowLimiter(2))
    assert send(client, padded(LIMIT + 1)).status_code == 413
    assert send(client, padded(LIMIT + 1)).status_code == 413
    assert send(client, padded(LIMIT + 1)).status_code == 429  # not read, but not free


def test_the_refusal_is_logged_by_its_reason_and_never_with_the_body(make_client, capsys):
    secret = "ABCDE1234F-in-a-body-that-is-too-big"
    body = b'{"message": "' + secret.encode() + b'"}'
    send(make_client(), body.ljust(LIMIT + 1))
    err = capsys.readouterr().err
    rejected = [e for e in logged(err) if e["event"] == "api.rejected"]
    assert [e["reason"] for e in rejected] == ["too_large"] and "request_id" in rejected[0]
    assert secret not in err


def drive(chunks, *, declared=None, method="POST", path=CHAT_PATH, limit=100, goes_away=False):
    """Call a ChatGuard (around an app that records the body it is given) with a request whose
    body arrives in ``chunks``. Returns the bodies the app was given, the statuses sent and how
    many times the guard or the app asked for a message."""
    given: list[bytes] = []
    statuses: list[int] = []
    asked = 0
    pending = list(chunks)

    async def receive():
        nonlocal asked
        asked += 1
        if pending:
            chunk = pending.pop(0)
            return {"type": "http.request", "body": chunk, "more_body": bool(pending) or goes_away}
        return {"type": "http.disconnect"}

    async def send_message(message):
        if message["type"] == "http.response.start":
            statuses.append(message["status"])

    async def inner(scope, receive, send):
        body = b""
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            body += message["body"]
            if not message["more_body"]:
                break
        given.append(body)
        assert (await receive())["type"] == "http.disconnect"  # the real receive is still behind it
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    guard = ChatGuard(
        inner,
        limiter=SlidingWindowLimiter(1000),
        reject=lambda retry_after: JSONResponse({}, 429),
        reject_large=lambda: JSONResponse({}, 413),
        max_body=limit,
    )
    headers = [] if declared is None else [(b"content-length", declared.encode())]
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": headers,
        "client": ("testclient", 1),
    }
    asyncio.run(guard(scope, receive, send_message))
    return given, statuses, asked


def test_a_body_that_arrives_in_pieces_is_put_together_for_the_app():
    given, statuses, _ = drive([b"a" * 40, b"b" * 40, b"c" * 20])  # exactly the limit
    assert given == [b"a" * 40 + b"b" * 40 + b"c" * 20] and statuses == [200]


def test_a_chunked_body_over_the_limit_is_refused_and_not_read_to_the_end():
    given, statuses, asked = drive([b"x" * 40] * 50)  # 2000 bytes, with no declared length
    assert given == [] and statuses == [413]
    assert asked == 3  # it stopped at the piece that crossed the limit: nothing more was held


def test_a_declared_length_over_the_limit_is_refused_before_a_byte_is_read():
    given, statuses, asked = drive([b"x"], declared="101")
    assert given == [] and statuses == [413] and asked == 0


def test_a_length_that_is_declared_smaller_than_what_arrives_is_not_believed():
    given, statuses, _ = drive([b"x" * 60, b"y" * 60], declared="10")
    assert given == [] and statuses == [413]


def test_a_length_that_is_not_a_number_is_ignored_and_what_arrives_is_counted():
    assert drive([b"x" * 60, b"y" * 60], declared="abc")[1] == [413]
    assert drive([b"x" * 60], declared="abc")[1] == [200]


def test_a_client_that_goes_away_mid_body_does_not_break_the_guard():
    given, statuses, _ = drive([b"abc"], goes_away=True)  # "more to come", then a disconnect
    assert given == [b"abc"] and statuses == [200]


@pytest.mark.parametrize(
    ("method", "path"), [("GET", CHAT_PATH), ("POST", "/api/meta"), ("GET", "/")]
)
def test_only_a_post_to_chat_is_read_by_the_guard(method, path):
    # the app is handed the real receive, so the guard asked for nothing itself
    given, statuses, asked = drive([b"x" * 500], method=method, path=path, declared="500")
    assert given == [b"x" * 500] and statuses == [200] and asked == 2

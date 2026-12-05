"""Phase 6: the demo-script gate (``scripts/check_demo.py``). Each way a prompt, the app or the log
can be wrong is shown to be caught, and the whole check passes on the real pages and index."""

from __future__ import annotations

import importlib.util
import json
import sys

import pytest

from common.errors import IndexMismatch
from common.models import DISCLAIMER
from config.settings import PROJECT_ROOT
from eval.demo import DEMO
from ingest.sources import SOURCES
from tests.test_demo import DOCS, good_reply

_spec = importlib.util.spec_from_file_location(
    "check_demo_script", PROJECT_ROOT / "scripts" / "check_demo.py"
)
check = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = check
_spec.loader.exec_module(check)

PROMPTS = {demo.prompt: demo for demo in DEMO}


class Reply:
    """What a ``TestClient`` call returns, as far as the script reads it."""

    def __init__(self, body, status: int = 200) -> None:
        self.body, self.status_code = body, status

    def json(self):
        return self.body


class StubClient:
    def __init__(self, replies=None, routes=None, fail_on: str | None = None) -> None:
        self.replies = replies if replies is not None else {}
        self.routes = routes or {}
        self.fail_on = fail_on
        self.sent: list[str] = []

    def post(self, path: str, json: dict) -> Reply:
        assert path == "/api/chat"
        message = json["message"]
        self.sent.append(message)
        if message == self.fail_on:
            raise RuntimeError("the connection broke")
        override = self.replies.get(message)
        if isinstance(override, Reply):
            return override
        return Reply(override or good_reply(PROMPTS[message]))

    def get(self, path: str) -> Reply:
        return self.routes[path]


def healthy_routes() -> dict[str, Reply]:
    return {
        "/api/meta": Reply(
            {
                "examples": ["a", "b", "c"],
                "disclaimer": DISCLAIMER,
                "corpus": [
                    {"source_id": sid, "last_updated": str(DOCS[sid].scraped_at)} for sid in SOURCES
                ],
            }
        ),
        "/api/health": Reply({"status": "degraded", "index_count": 105, "llm": "disabled"}),
    }


# --- the prompts ------------------------------------------------------------------------------


def test_every_prompt_is_sent_and_judged():
    client = StubClient()
    outcomes = check.run(client, DOCS)
    assert client.sent == [demo.prompt for demo in DEMO]  # the PAN too: the server must block it
    assert len(outcomes) == 11 and all(outcome.ok for outcome in outcomes)


def test_one_wrong_reply_fails_that_prompt_and_only_that_prompt():
    wrong = {**good_reply(PROMPTS["Should I buy HDFC Mid Cap Fund?"]), "type": "answer"}
    outcomes = check.run(StubClient({"Should I buy HDFC Mid Cap Fund?": wrong}), DOCS)
    failed = [outcome for outcome in outcomes if not outcome.ok]
    assert [outcome.demo.prompt for outcome in failed] == ["Should I buy HDFC Mid Cap Fund?"]
    assert "type is 'answer'" in failed[0].problems[0]


def test_a_reply_that_is_not_a_200_fails_even_if_it_looks_right():
    prompt = "Expense ratio of HDFC Mid Cap Fund?"
    outcomes = check.run(StubClient({prompt: Reply(good_reply(PROMPTS[prompt]), 500)}), DOCS)
    assert outcomes[0].problems == ("HTTP 500",)


def test_a_prompt_that_raises_is_reported_and_the_rest_still_run():
    client = StubClient(fail_on="ELSS lock-in period?")
    outcomes = check.run(client, DOCS)
    assert outcomes[1].problems == ("raised RuntimeError",) and outcomes[1].reply is None
    assert all(outcome.ok for index, outcome in enumerate(outcomes) if index != 1)
    assert len(client.sent) == 11


def test_the_table_shows_the_kind_and_the_page_and_says_what_failed():
    wrong = {**good_reply(PROMPTS["ELSS lock-in period?"]), "message": "It is 99 years."}
    text = check.render(check.run(StubClient({"ELSS lock-in period?": wrong}), DOCS))
    line = next(line for line in text.splitlines() if line.startswith("ELSS lock-in period?"))
    assert "answer" in line and "hdfc-elss" in line and "FAIL: the reply lacks" in line
    assert text.splitlines()[1].endswith("ok") and "hdfc-mid-cap" in text.splitlines()[1]


# --- the app ----------------------------------------------------------------------------------


def test_the_meta_and_health_of_a_good_app_raise_no_problem():
    assert check.app_problems(StubClient(routes=healthy_routes()), DOCS) == []


@pytest.mark.parametrize(
    ("route", "change", "problem"),
    [
        ("/api/meta", {"examples": ["a", "b"]}, "does not list exactly three examples"),
        ("/api/meta", {"disclaimer": "No advice."}, "wrong disclaimer"),
        ("/api/meta", {"corpus": []}, "other pages or dates"),
    ],
)
def test_a_meta_that_does_not_match_what_was_loaded_is_reported(route, change, problem):
    routes = healthy_routes()
    routes[route] = Reply({**routes[route].body, **change})
    assert any(problem in found for found in check.app_problems(StubClient(routes=routes), DOCS))


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"status": "ok", "index_count": 105, "llm": "disabled"}, 200),
        ({"status": "degraded", "index_count": 0, "llm": "disabled"}, 200),
        ({"status": "degraded", "index_count": 105, "llm": "ok"}, 200),
        ({"status": "unhealthy", "index_count": 105, "llm": "disabled"}, 503),
    ],
)
def test_a_health_report_that_is_not_degraded_without_a_model_is_reported(body, status):
    routes = healthy_routes()
    routes["/api/health"] = Reply(body, status)
    assert check.app_problems(StubClient(routes=routes), DOCS)


# --- the log ----------------------------------------------------------------------------------


def test_a_clean_log_passes_and_the_progress_bar_is_not_mistaken_for_a_log_line():
    log = "\n".join(
        [
            json.dumps({"event": "app.started"}),
            "Loading weights: 100%|██████████| 103/103 [00:00<00:00, 3554.20it/s]",
            json.dumps({"event": "pipeline.request", "type": "answer"}),
            "",
        ]
    )
    assert check.log_problems(log) == []


@pytest.mark.parametrize("typed", [demo.prompt for demo in DEMO])
def test_a_prompt_in_the_log_is_reported_in_any_case(typed):
    line = json.dumps({"event": "x", "detail": typed.upper()})
    assert "the log contains what was typed" in check.log_problems(line)


def test_the_pan_in_the_log_is_reported_even_without_its_prompt():
    assert "the log contains what was typed" in check.log_problems(
        '{"event": "x", "id": "abcde1234f"}'
    )


def test_a_log_line_that_is_not_json_is_reported():
    assert check.log_problems('{"event": "broken"') == ["a log line is not JSON"]


# --- the real thing ---------------------------------------------------------------------------


def test_the_whole_check_passes_on_the_real_pages_and_index(capsys):
    """The same run `make gate-6` makes (skipped where the index has not been built)."""
    from common.chroma import get_client, get_collection
    from config.settings import Settings
    from rag.retrieve import Retriever

    settings = Settings(_env_file=None)
    try:
        collection = get_collection(get_client(settings.chroma_path), settings.collection)
        Retriever(collection=collection, settings=settings).warm()
    except IndexMismatch as exc:
        pytest.skip(f"no usable index here: {exc}")
    assert check.main() == 0
    out = capsys.readouterr().out
    assert "OK: all 11 prompts behave as listed (facts only)" in out and "FAIL" not in out

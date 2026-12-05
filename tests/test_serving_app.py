"""Phase 8: the serving app (``app/serving.py``) and the Vercel entry point (``api/index.py``).

These use the real serving files (the exported index and the ONNX model) and the real pages, with
no language model: the app must start from them, answer, count visitors by Vercel's header and
refuse to start when it should."""

from __future__ import annotations

import importlib.util
import json
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import main as main_module
from app.ratelimit import SlidingWindowLimiter
from app.serving import VERCEL_CLIENT_HEADER, build_serving_app, serving_settings
from common.errors import StartupError
from config.settings import PROJECT_ROOT, Settings, get_settings
from ingest.sources import SOURCES

pytestmark = pytest.mark.skipif(
    not (PROJECT_ROOT / "serving" / "model" / "model.onnx").exists()
    or not (PROJECT_ROOT / "serving" / "index" / "index.json").exists(),
    reason="needs serving/index and serving/model: make export serving-assets",
)
ASK = "Expense ratio of HDFC Mid Cap Fund?"


def settings(**changes) -> Settings:
    return Settings(_env_file=None, allow_no_llm=True, **changes)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(build_serving_app(settings()), raise_server_exceptions=False)


def test_the_serving_settings_are_the_files_backend_and_vercels_header_unless_set():
    chosen = serving_settings(Settings(_env_file=None))
    assert chosen.vector_backend == "files" and chosen.client_ip_header == VERCEL_CLIENT_HEADER
    own = serving_settings(
        Settings(_env_file=None, vector_backend="chroma", client_ip_header="x-a")
    )
    assert own.vector_backend == "chroma" and own.client_ip_header == "x-a"  # what is set wins


def test_the_environment_wins_over_the_serving_defaults(monkeypatch):
    monkeypatch.setenv("VECTOR_BACKEND", "chroma")
    monkeypatch.setenv("CLIENT_IP_HEADER", "x-real-ip")
    chosen = serving_settings(Settings(_env_file=None))
    assert chosen.vector_backend == "chroma" and chosen.client_ip_header == "x-real-ip"


def test_the_app_starts_from_the_files_and_reports_what_it_has(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {
        "status": "degraded",  # no language model here
        "index_count": 105,
        "embedding_model": "sentence-transformers/all-MiniLM-L6-v2",
        "llm": "disabled",
    }
    meta = client.get("/api/meta").json()
    assert len(meta["corpus"]) == 5 and len(meta["examples"]) == 3


def test_it_answers_a_question_with_the_stored_figure_and_one_source(client):
    page = json.loads(
        (PROJECT_ROOT / "data" / "processed" / "hdfc-mid-cap.json").read_text("utf-8")
    )
    reply = client.post("/api/chat", json={"message": ASK}).json()
    assert reply["type"] == "answer"
    assert page["facts"]["expense_ratio"].split()[0] in reply["message"]
    assert reply["source"]["url"] == SOURCES["hdfc-mid-cap"].url
    assert reply["last_updated"] == str(page["scraped_at"])[:10]
    assert reply["disclaimer"] == "Facts-only. No investment advice."


def test_refusals_and_personal_data_work_as_everywhere(client):
    assert (
        client.post("/api/chat", json={"message": "Should I buy HDFC Mid Cap Fund?"}).json()["type"]
        == "refusal"
    )
    blocked = client.post("/api/chat", json={"message": "My PAN is ABCDE1234F"}).json()
    assert blocked["type"] == "pii_blocked" and "ABCDE1234F" not in blocked["message"]


def test_a_visitor_is_counted_by_the_header_vercel_writes():
    served = build_serving_app(settings(rate_limit_per_min=1))
    client = TestClient(served, raise_server_exceptions=False)

    def ask(address: str | None) -> int:
        headers = {} if address is None else {VERCEL_CLIENT_HEADER: address}
        return client.post("/api/chat", json={"message": ASK}, headers=headers).status_code

    assert ask("198.51.100.1") == 200
    assert ask("198.51.100.2") == 200  # another visitor, a fresh allowance
    assert ask("198.51.100.1") == 429
    assert ask("198.51.100.2") == 429


def test_without_a_key_it_will_not_start_unless_facts_only_is_allowed():
    with pytest.raises(StartupError, match="GROQ_API_KEY is not set"):
        build_serving_app(Settings(_env_file=None, groq_api_key=None, allow_no_llm=False))


def test_it_starts_and_answers_when_the_page_folder_is_not_shipped(monkeypatch, tmp_path):
    # Vercel's CDN serves the page, so the function may not hold the folder at all
    monkeypatch.setattr(main_module, "STATIC_DIR", tmp_path / "no-public")
    served = TestClient(build_serving_app(settings()), raise_server_exceptions=False)
    assert served.get("/api/health").status_code == 200
    assert served.post("/api/chat", json={"message": ASK}).json()["type"] == "answer"
    assert served.get("/").status_code == 404  # the function has no page to give


def test_the_entry_module_exposes_the_app(monkeypatch):
    monkeypatch.setenv("ALLOW_NO_LLM", "true")
    get_settings.cache_clear()
    spec = importlib.util.spec_from_file_location("vercel_entry", PROJECT_ROOT / "api" / "index.py")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop("vercel_entry", None)
        get_settings.cache_clear()
    assert isinstance(module.app, FastAPI)
    entry = TestClient(module.app, raise_server_exceptions=False)
    assert entry.get("/api/health").json()["index_count"] == 105
    assert entry.post("/api/chat", json={"message": ASK}).json()["type"] == "answer"


def test_the_limiter_the_app_uses_is_the_ordinary_one():
    served = build_serving_app(settings())
    assert isinstance(served.state.limiter, SlidingWindowLimiter)

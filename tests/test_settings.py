"""Phase 0: settings defaults, env overrides, secret handling, validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from config.settings import PROJECT_ROOT, Settings, get_settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch):
    """Isolate every test from the developer's real environment and cached settings."""
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def make(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_defaults():
    s = make()
    assert s.groq_api_key is None
    assert s.groq_model == "qwen/qwen3.8-27b"
    assert s.llm_extra_params == {}
    assert s.llm_timeout_s == 15
    assert s.allow_no_llm is False
    assert s.llm_router is False
    assert s.embed_model == "sentence-transformers/all-MiniLM-L6-v2"
    assert s.embed_model_path == PROJECT_ROOT / "models" / "all-MiniLM-L6-v2"
    assert s.chroma_path == PROJECT_ROOT / "data" / "chroma"
    assert s.collection == "hdfc_mf_faq"
    assert s.top_k == 4
    assert s.min_sim == 0.36
    assert s.max_query_chars == 300
    assert s.rate_limit_per_min == 20
    assert s.debug is False
    assert s.log_queries is False
    assert s.vector_backend == "chroma"
    assert s.serving_dir == PROJECT_ROOT / "serving"
    assert s.client_ip_header is None


def test_the_serving_settings_come_from_the_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VECTOR_BACKEND", "files")
    monkeypatch.setenv("SERVING_DIR", "elsewhere")
    monkeypatch.setenv("CLIENT_IP_HEADER", "x-vercel-forwarded-for")
    s = Settings(_env_file=None)
    assert s.vector_backend == "files"
    assert s.serving_dir == PROJECT_ROOT / "elsewhere"  # relative paths start at the project root
    assert s.client_ip_header == "x-vercel-forwarded-for"


def test_a_backend_that_does_not_exist_is_refused():
    with pytest.raises(ValidationError):
        make(vector_backend="sqlite")


def test_an_empty_header_name_means_none_is_trusted(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CLIENT_IP_HEADER", "")
    assert Settings(_env_file=None).client_ip_header is None


def test_derived_data_locations():
    s = make()
    assert s.raw_dir == PROJECT_ROOT / "data" / "raw"
    assert s.processed_dir == PROJECT_ROOT / "data" / "processed"
    assert s.reports_dir == PROJECT_ROOT / "data" / "reports"
    assert s.chunks_path == PROJECT_ROOT / "data" / "chunks.jsonl"


def test_env_override(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TOP_K", "7")
    monkeypatch.setenv("MIN_SIM", "0.5")
    monkeypatch.setenv("GROQ_MODEL", "some/other-model")
    monkeypatch.setenv("ALLOW_NO_LLM", "true")
    monkeypatch.setenv("LLM_TIMEOUT_S", "2.5")
    s = make()
    assert (s.top_k, s.min_sim, s.groq_model) == (7, 0.5, "some/other-model")
    assert s.allow_no_llm is True
    assert s.llm_timeout_s == 2.5


def test_secret_never_appears_in_repr_or_dumps():
    s = make(groq_api_key="gsk_super_secret_value")
    assert s.groq_api_key.get_secret_value() == "gsk_super_secret_value"
    for rendered in (repr(s), str(s), s.model_dump_json(), str(s.model_dump())):
        assert "gsk_super_secret_value" not in rendered


def test_llm_extra_params_parsed_from_json_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LLM_EXTRA_PARAMS", '{"reasoning_effort": "low", "n": 1}')
    assert make().llm_extra_params == {"reasoning_effort": "low", "n": 1}


def test_empty_values_mean_unset(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("GROQ_API_KEY", "")
    assert make().groq_api_key is None

    monkeypatch.delenv("GROQ_API_KEY")
    env_file = tmp_path / ".env"
    env_file.write_text("GROQ_API_KEY=\nTOP_K=9\n", encoding="utf-8")
    s = Settings(_env_file=env_file)
    assert s.groq_api_key is None
    assert s.top_k == 9


@pytest.mark.parametrize(
    "bad",
    [
        {"top_k": 0},
        {"min_sim": 1.5},
        {"min_sim": -0.1},
        {"llm_timeout_s": 0},
        {"max_query_chars": 0},
        {"rate_limit_per_min": 0},
        # ChromaDB collection names: 3-512 characters, [a-zA-Z0-9._-], alphanumeric at both ends.
        {"collection": "ab"},
        {"collection": "-leading-dash"},
        {"collection": "trailing_"},
        {"collection": "has space"},
        {"collection": "café-index"},
        {"collection": "a" * 501},
    ],
)
def test_invalid_values_rejected(bad: dict):
    with pytest.raises(ValidationError):
        make(**bad)


def test_relative_paths_anchor_to_project_root(tmp_path: Path):
    s = make(chroma_path=Path("data/other"), embed_model_path="models/x")
    assert s.chroma_path == PROJECT_ROOT / "data" / "other"
    assert s.embed_model_path == PROJECT_ROOT / "models" / "x"
    assert make(chroma_path=tmp_path).chroma_path == tmp_path  # absolute paths untouched


def test_get_settings_is_cached():
    first = get_settings()
    assert get_settings() is first
    get_settings.cache_clear()
    assert get_settings() is not first


def test_env_example_matches_settings():
    """.env.example documents every setting, and loading it gives the defaults."""
    example = PROJECT_ROOT / ".env.example"
    names = {
        line.split("=", 1)[0].strip()
        for line in example.read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    }
    assert names == {field.upper() for field in Settings.model_fields}
    assert Settings(_env_file=example) == make()

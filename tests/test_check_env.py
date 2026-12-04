"""Phase 0: scripts/check_env.py classifies hosts correctly and never prints the API key."""

from __future__ import annotations

import importlib.util
import sys

import httpx
import pytest

from config.settings import PROJECT_ROOT, Settings

# scripts/ is not a package, so load the script by path. It must be registered in sys.modules
# before it runs, or @dataclass cannot resolve the module on Python 3.11.
_spec = importlib.util.spec_from_file_location(
    "check_env_script", PROJECT_ROOT / "scripts" / "check_env.py"
)
check_env = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = check_env
_spec.loader.exec_module(check_env)

ALWAYS_UP = {"pypi.org", "huggingface.co"}


def client_where(reachable: set[str], status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host in reachable:
            return httpx.Response(status)
        raise httpx.ProxyError("403 Forbidden")

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_any_http_response_counts_as_reachable():
    host = check_env.HOSTS[0]
    result = check_env.probe(host, client_where({host.name}, status=403))
    assert result.reachable and result.detail == "HTTP 403"


def test_transport_error_counts_as_blocked():
    result = check_env.probe(check_env.HOSTS[0], client_where(set()))
    assert not result.reachable
    assert result.detail.startswith("ProxyError")


def test_strict_exit_codes_depend_on_phase(capsys: pytest.CaptureFixture[str]):
    client = client_where(ALWAYS_UP)
    assert check_env.run(client, phase=0, strict=True) == 0
    assert check_env.run(client, phase=1, strict=True) == 1  # groww.in is blocked
    assert "groww.in" in capsys.readouterr().out
    assert check_env.run(client, phase=1, strict=False) == 0  # informational by default


def test_never_prints_the_key(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    secret = Settings(_env_file=None, groq_api_key="gsk_super_secret_value")
    monkeypatch.setattr(check_env, "get_settings", lambda: secret)
    check_env.run(client_where(ALWAYS_UP))
    out = capsys.readouterr().out
    assert "GROQ_API_KEY: set" in out
    assert "gsk_super_secret_value" not in out


def test_reports_missing_key(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    monkeypatch.setattr(check_env, "get_settings", lambda: Settings(_env_file=None))
    check_env.run(client_where(ALWAYS_UP))
    assert "GROQ_API_KEY: not set" in capsys.readouterr().out

"""Phase 0: JSON logging refuses fields that could carry raw user text."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from common.logging import BANNED_KEYS, LOGGER_NAME, _StderrHandler, get_logger, log_event


def last_json_line(err: str) -> dict:
    lines = [line for line in err.splitlines() if line.strip()]
    return json.loads(lines[-1])


def test_log_event_emits_valid_json(capsys: pytest.CaptureFixture[str]):
    log_event("pipeline_done", response_type="answer", llm_ms=12, fallback_used=False)
    data = last_json_line(capsys.readouterr().err)
    assert data["event"] == "pipeline_done"
    assert data["level"] == "INFO"
    assert data["response_type"] == "answer"
    assert data["llm_ms"] == 12
    assert data["fallback_used"] is False
    assert data["ts"].endswith("+00:00")


def test_logs_go_to_stderr_not_stdout(capsys: pytest.CaptureFixture[str]):
    log_event("x", a=1)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip()


@pytest.mark.parametrize("key", sorted(BANNED_KEYS))
def test_banned_keys_raise(key: str, capsys: pytest.CaptureFixture[str]):
    with pytest.raises(ValueError, match="raw user text"):
        log_event("x", **{key: "Should I buy HDFC Mid Cap?"})
    assert capsys.readouterr().err == ""  # nothing was written


def test_banned_keys_are_case_insensitive():
    with pytest.raises(ValueError):
        log_event("x", **{"Query": "hello"})


def test_banned_keys_rejected_when_nested():
    with pytest.raises(ValueError):
        log_event("x", meta={"question": "hello"})
    with pytest.raises(ValueError):
        log_event("x", items=[{"ok": 1}, {"text": "hello"}])


def test_reserved_keys_raise():
    for key in ("ts", "level", "event"):
        with pytest.raises(ValueError, match="reserved"):
            log_event("x", **{key: "boom"})


def test_non_json_values_are_stringified(capsys: pytest.CaptureFixture[str]):
    log_event("x", path=Path("data/raw"), note="₹100 SIP")
    data = last_json_line(capsys.readouterr().err)
    assert data["path"] == "data/raw"
    assert data["note"] == "₹100 SIP"  # not escaped to ₹


def test_logger_configured_once():
    first = get_logger()
    second = get_logger()
    assert first is second
    assert first.name == LOGGER_NAME
    # pytest attaches its own capture handlers; only count ours.
    assert len([h for h in first.handlers if isinstance(h, _StderrHandler)]) == 1
    assert first.propagate is False
    assert first.level == logging.INFO

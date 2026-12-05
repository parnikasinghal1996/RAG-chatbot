"""The offline switch keeps Hugging Face libraries off the network; an explicit choice wins."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from common.offline import OFFLINE_VARS, enforce_offline
from config.settings import PROJECT_ROOT


def test_enforce_offline_sets_both_switches(monkeypatch: pytest.MonkeyPatch):
    for name in OFFLINE_VARS:
        monkeypatch.delenv(name, raising=False)
    enforce_offline()
    assert all(os.environ[name] == "1" for name in OFFLINE_VARS)


def test_an_explicit_choice_is_never_overridden(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")  # e.g. while running scripts/fetch_model.py
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    enforce_offline()
    assert os.environ["HF_HUB_OFFLINE"] == "0"
    assert os.environ["TRANSFORMERS_OFFLINE"] == "1"


def test_loading_the_model_sets_the_switches_and_never_needs_the_network():
    """A fresh process with no offline flags and a dead proxy: if anything reached for the
    network it would fail or hang. It must load, and leave both switches on."""
    env = {k: v for k, v in os.environ.items() if k not in OFFLINE_VARS}
    dead = "http://127.0.0.1:1"
    env.update(PYTHONPATH=str(PROJECT_ROOT), HTTPS_PROXY=dead, HTTP_PROXY=dead, ALL_PROXY=dead)
    code = (
        "import os; from ingest.embed import load_model; m = load_model(); "
        "print(os.environ['HF_HUB_OFFLINE'], os.environ['TRANSFORMERS_OFFLINE'], m.max_seq_length)"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert proc.returncode == 0, proc.stderr[-1500:]
    assert proc.stdout.strip().splitlines()[-1] == "1 1 256"

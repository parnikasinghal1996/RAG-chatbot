"""Phase 8: the serving path never needs torch, Chroma or the scraping libraries.

On Vercel only ``requirements.txt`` is installed, so one stray import of a library from
``requirements-build.txt`` would break every request. This starts a fresh interpreter in which
importing any of those libraries raises, builds the serving app, asks it a question over HTTP and
reads its health, and the whole of it must work."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from config.settings import PROJECT_ROOT

pytestmark = pytest.mark.skipif(
    not (PROJECT_ROOT / "serving" / "model" / "model.onnx").exists()
    or not (PROJECT_ROOT / "serving" / "index" / "index.json").exists(),
    reason="needs serving/index and serving/model: make export serving-assets",
)

HEAVY = (
    "torch",
    "sentence_transformers",
    "transformers",
    "chromadb",
    "bs4",
    "lxml",
    "scipy",
    "sklearn",
    "playwright",
    "kubernetes",
)
MODULES = (
    "app.main",
    "app.runtime",
    "app.pipeline",
    "app.serving",
    "app.schemas",
    "app.ratelimit",
    "rag.retrieve",
    "rag.embedder",
    "rag.router",
    "rag.generate",
    "rag.compose",
    "rag.llm",
    "rag.guardrails",
    "rag.query_prep",
    "rag.fallback",
    "rag.prompts",
    "common.corpus",
    "common.vectorstore",
    "common.chroma",
    "common.models",
    "common.logging",
    "ingest.chunk",
    "ingest.embed",
    "ingest.sources",
    "ingest.tokenizer",
)

SCRIPT = f"""
import importlib, json, sys

HEAVY = {HEAVY!r}


class Blocker:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in HEAVY:
            raise ImportError("blocked: " + name + " is not installed on the serving path")
        return None


sys.meta_path.insert(0, Blocker())
sys.path.insert(0, {str(PROJECT_ROOT)!r})
for module in {MODULES!r}:
    importlib.import_module(module)

from fastapi.testclient import TestClient

from app.serving import build_serving_app
from config.settings import Settings

client = TestClient(build_serving_app(Settings(_env_file=None, allow_no_llm=True)))
health = client.get("/api/health").json()
reply = client.post("/api/chat", json={{"message": "Expense ratio of HDFC Mid Cap Fund?"}}).json()
refusal = client.post("/api/chat", json={{"message": "Should I buy HDFC Mid Cap Fund?"}}).json()
print(json.dumps({{
    "health": health["status"],
    "answer": reply["type"],
    "refusal": refusal["type"],
    "heavy": sorted(m for m in sys.modules if m.split(".")[0] in HEAVY),
}}))
"""


def test_the_serving_app_runs_with_none_of_the_build_libraries_importable():
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result == {"health": "degraded", "answer": "answer", "refusal": "refusal", "heavy": []}


def test_the_blocker_in_that_script_would_notice_a_stray_import():
    # the guard guards nothing if it cannot fail: importing the build libraries is refused
    probe = SCRIPT.split("for module in")[0] + "\nimport chromadb\n"
    done = subprocess.run(
        [sys.executable, "-c", probe], cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=60
    )
    assert done.returncode != 0 and "blocked: chromadb" in done.stderr


def test_the_build_path_still_uses_them():
    # and the other way round: the modules that build the index do need the heavy libraries
    done = subprocess.run(
        [sys.executable, "-c", "from ingest.embed import load_model; load_model()"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr[-2000:]

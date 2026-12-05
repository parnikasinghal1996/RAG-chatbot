"""Phase 6: the demo script through the real app, as the gate runs it.

    python scripts/check_demo.py

Builds the app on the real index and the real pages with the model switched off, sends each of the
eleven prompts of ``eval/demo.py`` to ``POST /api/chat`` (through the ASGI test client: the same
code as over HTTP, without a socket) and judges every reply: the right kind, the right page, one
link inside the allowlist, its date, at most three sentences, and the figures read from
``data/processed``. The prompt the page blocks before sending (the PAN) is sent too, because the
server must block it as well. It also checks that ``/api/meta`` and ``/api/health`` describe what
was loaded, and that nothing that was typed reached the log. Exits 1 if anything fails.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import CHAT_PATH, create_app  # noqa: E402
from app.runtime import build_runtime  # noqa: E402
from common.models import DISCLAIMER, ProcessedDoc  # noqa: E402
from config.settings import Settings, get_settings  # noqa: E402
from eval.demo import DEMO, Outcome, judge  # noqa: E402
from ingest.sources import SOURCES  # noqa: E402


def load_docs(settings: Settings) -> dict[str, ProcessedDoc]:
    return {
        source_id: ProcessedDoc.model_validate_json(
            (settings.processed_dir / f"{source_id}.json").read_text(encoding="utf-8")
        )
        for source_id in SOURCES
    }


def app_problems(client: TestClient, docs: dict[str, ProcessedDoc]) -> list[str]:
    """``/api/meta`` and ``/api/health`` against what was loaded."""
    problems: list[str] = []
    meta = client.get("/api/meta").json()
    if len(meta["examples"]) != 3:
        problems.append("/api/meta does not list exactly three examples")
    if meta["disclaimer"] != DISCLAIMER:
        problems.append("/api/meta has the wrong disclaimer")
    expected = {source_id: str(doc.scraped_at) for source_id, doc in docs.items()}
    listed = {page["source_id"]: page["last_updated"] for page in meta["corpus"]}
    if listed != expected:
        problems.append("/api/meta lists other pages or dates than data/processed")
    health = client.get("/api/health")
    report = health.json()
    if report["index_count"] <= 0 or report["llm"] != "disabled":
        problems.append(f"/api/health reports {report}")
    if health.status_code != 200 or report["status"] != "degraded":
        problems.append(
            f"/api/health is {health.status_code} {report['status']}, expected degraded"
        )
    return problems


def run(client: TestClient, docs: dict[str, ProcessedDoc]) -> list[Outcome]:
    outcomes = []
    for demo in DEMO:
        try:
            response = client.post(CHAT_PATH, json={"message": demo.prompt})
            reply = response.json()
            problems = judge(demo, reply, docs)
            if response.status_code != 200:
                problems.insert(0, f"HTTP {response.status_code}")
            outcomes.append(Outcome(demo, reply, tuple(problems)))
        except Exception as exc:  # noqa: BLE001 - one broken prompt must not hide the rest
            outcomes.append(Outcome(demo, None, (f"raised {type(exc).__name__}",)))
    return outcomes


def log_problems(log: str) -> list[str]:
    """Our log lines must be JSON, and nothing that was typed may be in any of the output."""
    problems = []
    for line in log.splitlines():
        if not line.startswith("{"):
            continue  # not ours: the embedding model's progress bar also writes to stderr
        try:
            json.loads(line)
        except ValueError:
            problems.append("a log line is not JSON")
            break
    lowered = log.lower()
    typed = [demo.prompt for demo in DEMO]
    if any(prompt.lower() in lowered for prompt in typed) or "abcde1234f" in lowered:
        problems.append("the log contains what was typed")
    return problems


def render(outcomes: list[Outcome]) -> str:
    lines = [f"{'prompt':<50} {'type':<12} {'cites':<16} result"]
    for outcome in outcomes:
        reply = outcome.reply or {}
        url = (reply.get("source") or {}).get("url", "")
        cited = next((sid for sid, source in SOURCES.items() if source.url == url), "-")
        verdict = "ok" if outcome.ok else "FAIL: " + "; ".join(outcome.problems)
        lines.append(
            f"{outcome.demo.prompt[:49]:<50} {reply.get('type', '-'):<12} {cited:<16} {verdict}"
        )
    return "\n".join(lines)


def main() -> int:
    base = get_settings()
    settings = Settings(
        _env_file=None,
        allow_no_llm=True,  # the gate never depends on a key or the network
        chroma_path=base.chroma_path,
        collection=base.collection,
        rate_limit_per_min=1000,
    )
    log = io.StringIO()
    try:
        docs = load_docs(settings)
        with contextlib.redirect_stderr(log):
            runtime = build_runtime(settings, llm=None)
            client = TestClient(create_app(runtime))
            outcomes = run(client, docs)
            extra = app_problems(client, docs)
    except Exception as exc:  # noqa: BLE001
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(render(outcomes))
    problems = [*extra, *log_problems(log.getvalue())]
    failed = [outcome for outcome in outcomes if not outcome.ok]
    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    if failed or problems:
        print(
            f"\nFAIL: {len(failed)} of {len(outcomes)} prompts, {len(problems)} other problem(s)",
            file=sys.stderr,
        )
        return 1
    print(f"\nOK: all {len(outcomes)} prompts behave as listed (facts only)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

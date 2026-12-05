"""The real app as a process, for the tests that need one (the browser tests and the drills).

``run_server`` starts ``python -m app.main`` on a free port with the environment it is given, waits
until ``/api/health`` answers (the app is up, whether or not it is healthy) and stops it at the end.
Its log goes to a file, so a test can read what was written to it. ``GROQ_API_KEY`` is taken out of
the environment it inherits: a test that wants a key (a made-up one, for a simulated Groq) passes it
in ``env``.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from config.settings import PROJECT_ROOT

START_TIMEOUT_S = 150  # the first start loads the embedding model


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def call(url: str, payload: Any = None) -> tuple[int, Any]:
    """GET ``url``, or POST ``payload`` to it as JSON. The status and the decoded body, whatever
    the status is."""
    data = None if payload is None else json.dumps(payload).encode()
    headers = {} if data is None else {"Content-Type": "application/json"}
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:  # 4xx and 5xx still carry a body
        return error.code, json.loads(error.read())


def _health(url: str) -> tuple[int, str] | None:
    try:
        with urllib.request.urlopen(f"{url}/api/health", timeout=2) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:  # 503: up, but not healthy
        return error.code, error.read().decode()
    except (urllib.error.URLError, OSError):
        return None


@dataclass
class Server:
    url: str
    log_path: Path
    process: subprocess.Popen

    def log(self) -> str:
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    def get(self, path: str) -> tuple[int, Any]:
        return call(f"{self.url}{path}")

    def post(self, path: str, payload: Any) -> tuple[int, Any]:
        return call(f"{self.url}{path}", payload)


@contextmanager
def run_server(
    log_path: Path,
    *,
    env: dict[str, str] | None = None,
    args: Sequence[str] = ("--no-llm",),
    expect: str = '"degraded"',
    hint: str = "",
) -> Iterator[Server]:
    """The app on a free port. ``expect`` is what its first health reply must contain (``degraded``
    is a healthy app that has no model; ``unhealthy`` one with no index)."""
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    environment = {k: v for k, v in os.environ.items() if k != "GROQ_API_KEY"}
    environment["RATE_LIMIT_PER_MIN"] = "10000"  # the tests ask a lot of questions from one address
    environment.update(env or {})
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "app.main", *args, "--port", str(port)],
            cwd=PROJECT_ROOT,
            env=environment,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + START_TIMEOUT_S
            while True:
                if process.poll() is not None:
                    pytest.fail(f"the server stopped at start-up:\n{log_path.read_text()[-3000:]}")
                found = _health(url)
                if found is not None:
                    break
                if time.monotonic() > deadline:
                    pytest.fail(f"the server did not start in {START_TIMEOUT_S}s")
                time.sleep(0.5)
            if expect not in found[1]:
                pytest.fail(
                    f"the first health reply should hold {expect}, but it is {found[1]}. {hint}"
                )
            yield Server(url=url, log_path=log_path, process=process)
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()

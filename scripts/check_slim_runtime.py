"""Phase 8: run the serving app the way Vercel will, in a clean environment, and measure it.

    python scripts/check_slim_runtime.py                    # a fresh venv from requirements.txt
    python scripts/check_slim_runtime.py --python python3.12
    python scripts/check_slim_runtime.py --venv /tmp/slim   # reuse a venv built from it (faster)

Vercel installs ``requirements.txt`` and nothing else, so this builds a virtual environment from
that file alone (no torch, no sentence-transformers, no Chroma, no pytest), starts the entry point
(``api/index.py``) in it under uvicorn and checks what can be checked without Vercel: the libraries
are absent and never imported, the app starts from the files and answers, the rate limit counts
visitors by Vercel's header, the security headers and the size limit hold, and the bundle (the
packages plus the project files ``vercel.json`` and ``.vercelignore`` let through) is under the
500 MB that Vercel's changelog gives for Python functions. (Vercel's own build held the first
deployment to 225 MB and counted this bundle as 297 MB against the 259 MB here: see the README,
"The size limit".) It prints the start-up time and the memory the process uses.
Only the standard library is used here.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
LIMIT_MB = 500  # the changelog's limit; a Hobby build was held to 225 MB (see the README)
BUDGET_MB = 400  # what this check allows, so another platform's wheels cannot tip it over
MEMORY_BUDGET_MB = 600  # a Hobby function has 2 GB; this is a tripwire, not the limit
START_BUDGET_S = 60
BUILD_ONLY = (
    "torch",
    "sentence_transformers",
    "transformers",
    "chromadb",
    "bs4",
    "lxml",
    "scipy",
    "sklearn",
    "pytest",
    "playwright",
)
NOT_SHIPPED = {"pip", "setuptools", "wheel", "pkg_resources", "_distutils_hack", "__pycache__"}
PASSED: list[str] = []


def fail(message: str) -> None:
    print(f"FAIL: {message}", file=sys.stderr)
    raise SystemExit(1)


def check(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    PASSED.append(message)
    print(f"  ok  {message}")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def megabytes(size: int) -> float:
    return size / (1024 * 1024)


# --- the bundle --------------------------------------------------------------------------------


def brace_expand(pattern: str) -> list[str]:
    match = re.fullmatch(r"\{([^}]*)\}(/.*)", pattern)
    if not match:
        return [pattern]
    return [name + match.group(2) for name in match.group(1).split(",")]


def excluded(path: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        for one in brace_expand(pattern):
            folder = one.removesuffix("/**")
            if path == folder or path.startswith(folder + "/"):
                return True
    return False


def project_files() -> dict[str, int]:
    """The project files a deployment would carry: not ignored, not excluded from the function."""
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    function = config["functions"]["api/index.py"]
    ignored = [
        line.strip().rstrip("/")
        for line in (ROOT / ".vercelignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith(("#", "!"))
    ]
    sizes: dict[str, int] = {}
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT).as_posix()
        if "__pycache__" in path.parts or relative.startswith(".git/"):
            continue
        if excluded(relative, [function["excludeFiles"], *ignored]):
            continue
        sizes[relative] = path.stat().st_size
    return sizes


def packages_size(site_packages: Path) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for entry in site_packages.iterdir():
        if entry.name.split(".")[0].split("-")[0] in NOT_SHIPPED:
            continue
        files = [entry] if entry.is_file() else [p for p in entry.rglob("*") if p.is_file()]
        sizes[entry.name] = sum(p.stat().st_size for p in files if "__pycache__" not in p.parts)
    return sizes


# --- the environment and the app --------------------------------------------------------------


def build_venv(python: str, folder: Path) -> Path:
    if not (folder / "bin" / "python").exists():
        print(f"building a clean environment in {folder} with {python} ...")
        subprocess.run([python, "-m", "venv", str(folder)], check=True)
        subprocess.run(
            [
                str(folder / "bin" / "python"),
                "-m",
                "pip",
                "install",
                "--quiet",
                "--disable-pip-version-check",
                "-r",
                str(ROOT / "requirements.txt"),
            ],
            check=True,
        )
    return folder / "bin" / "python"


def rss_mb(pid: int) -> float:
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS"):
            return int(line.split()[1]) / 1024
    return 0.0


def lowered(response: Any) -> dict[str, str]:
    """The response's headers with lower-case names, as HTTP lets a server write them."""
    return {name.lower(): value for name, value in response.headers.items()}


def call(
    base: str, path: str, payload: Any = None, headers: dict[str, str] | None = None, raw=None
):
    data = raw if raw is not None else (None if payload is None else json.dumps(payload).encode())
    request = urllib.request.Request(base + path, data=data, headers=headers or {})
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read() or b"null"), lowered(response)
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"null"), lowered(error)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--python", default="python3.12", help="the interpreter for the new venv")
    parser.add_argument("--venv", type=Path, default=None, help="reuse (or create) this venv")
    args = parser.parse_args(argv)
    if not (ROOT / "serving" / "model" / "model.onnx").exists():
        fail("serving/model is not fetched: run `make serving-assets`")
    python = args.python if shutil.which(args.python) else sys.executable
    temporary = None if args.venv else Path(tempfile.mkdtemp(prefix="hdfc-slim-"))
    folder = args.venv or temporary
    try:
        interpreter = build_venv(python, folder)
        version = subprocess.run(
            [str(interpreter), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        print(f"the clean environment runs Python {version}")
        check(
            tuple(map(int, version.split("."))) >= (3, 12), f"Python {version} is one Vercel runs"
        )

        site = next((folder / "lib").glob("python*/site-packages"))
        installed = {
            p.name.split("-")[0].replace("_", "-").lower() for p in site.glob("*.dist-info")
        }
        present = [name for name in BUILD_ONLY if name.replace("_", "-") in installed]
        check(
            not present,
            f"none of the build libraries is installed ({', '.join(BUILD_ONLY[:4])}, ...)",
        )

        packages, project = packages_size(site), project_files()
        total = megabytes(sum(packages.values()) + sum(project.values()))
        biggest = sorted(packages.items(), key=lambda item: -item[1])[:3]
        parts = ", ".join(f"{name} {megabytes(size):.0f}" for name, size in biggest)
        print(
            f"  the bundle: packages {megabytes(sum(packages.values())):.0f} MB ({parts}), "
            f"project files {megabytes(sum(project.values())):.0f} MB "
            f"(model {megabytes(project['serving/model/model.onnx']):.0f}) = {total:.0f} MB"
        )
        check(
            total < BUDGET_MB,
            f"the bundle is {total:.0f} MB: under {BUDGET_MB} MB (limit {LIMIT_MB})",
        )

        port = free_port()
        base = f"http://127.0.0.1:{port}"
        env = {"PATH": "/usr/bin:/bin", "ALLOW_NO_LLM": "true", "RATE_LIMIT_PER_MIN": "3"}
        started = time.monotonic()
        process = subprocess.Popen(
            [str(interpreter), "-m", "uvicorn", "api.index:app", "--port", str(port)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            while True:
                if process.poll() is not None:
                    fail(f"the app stopped at start-up:\n{process.stderr.read()[-3000:]}")
                try:
                    status, health, headers = call(base, "/api/health")
                    break
                except (urllib.error.URLError, OSError):
                    if time.monotonic() - started > START_BUDGET_S:
                        fail(f"the app did not start in {START_BUDGET_S} s")
                    time.sleep(0.2)
            start_s = time.monotonic() - started
            check(start_s < START_BUDGET_S, f"it starts and answers in {start_s:.1f} s")
            check(
                status == 200
                and health["status"] == "degraded"
                and health["index_count"] == 105
                and health["llm"] == "disabled",
                f"/api/health: {health}",
            )

            vercel = {"x-vercel-forwarded-for": "198.51.100.1"}
            status, answer, headers = call(
                base, "/api/chat", {"message": "Expense ratio of HDFC Mid Cap Fund?"}, vercel
            )
            check(status == 200 and answer["type"] == "answer", "a fact question is answered")
            check(
                headers.get("cache-control") == "no-store"
                and "default-src 'self'" in headers.get("content-security-policy", "")
                and headers.get("x-content-type-options") == "nosniff",
                "the answer carries the security headers and is not cached",
            )
            _, refusal, _ = call(
                base, "/api/chat", {"message": "Should I buy HDFC Mid Cap?"}, vercel
            )
            check(refusal["type"] == "refusal", "advice is refused")
            status, blocked, _ = call(
                base, "/api/chat", {"message": "My PAN is ABCDE1234F"}, vercel
            )
            check(blocked["type"] == "pii_blocked", "personal data is blocked")
            status, _, _ = call(base, "/api/chat", {"message": "ELSS lock-in period?"}, vercel)
            check(status == 429, "the fourth question from one address is rate limited")
            other = {"x-vercel-forwarded-for": "198.51.100.2"}
            status, _, _ = call(base, "/api/chat", {"message": "ELSS lock-in period?"}, other)
            check(status == 200, "another address, in Vercel's header, has its own allowance")
            status, large, _ = call(
                base, "/api/chat", raw=b'{"message": "' + b"a" * 100_000 + b'"}', headers=other
            )
            check(status == 413 and large["type"] == "error", "a huge request is refused with 413")

            memory = rss_mb(process.pid)
            print(f"  the process uses {memory:.0f} MB")
            check(
                memory < MEMORY_BUDGET_MB, f"memory {memory:.0f} MB is under {MEMORY_BUDGET_MB} MB"
            )
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()

        probe = "; ".join(
            [
                f"import sys; sys.path.insert(0, {str(ROOT)!r})",
                "from app.serving import build_serving_app",
                "from config.settings import Settings",
                "build_serving_app(Settings(_env_file=None, allow_no_llm=True))",
                f"print(sorted(m for m in sys.modules if m.split('.')[0] in {BUILD_ONLY!r}))",
            ]
        )
        loaded = subprocess.run(
            [str(interpreter), "-c", probe], cwd=ROOT, capture_output=True, text=True, timeout=120
        )
        check(
            loaded.returncode == 0 and loaded.stdout.strip() == "[]",
            f"building the app imports none of the build libraries ({loaded.stdout.strip()})",
        )
    finally:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)
    print(f"\nOK: {len(PASSED)} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

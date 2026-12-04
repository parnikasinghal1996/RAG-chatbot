"""Phase 0: no secret values are committed, and .env stays out of git."""

from __future__ import annotations

import re
import subprocess

import pytest

from config.settings import PROJECT_ROOT

GROQ_KEY = re.compile(r"gsk_[A-Za-z0-9]{20,}")
# A non-empty value assigned to GROQ_API_KEY (empty "GROQ_API_KEY=" in .env.example is fine).
KEY_ASSIGNMENT = re.compile(r"^[ \t]*GROQ_API_KEY[ \t]*=[ \t]*[^\s#]", re.MULTILINE)
MAX_BYTES = 1_000_000


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=PROJECT_ROOT, capture_output=True, text=True, check=False
    )


@pytest.fixture(scope="module")
def project_files() -> list[str]:
    listing = git("ls-files", "-co", "--exclude-standard")
    if listing.returncode != 0:
        pytest.skip("not a git checkout")
    return [line for line in listing.stdout.splitlines() if line]


def test_no_secret_values_in_project_files(project_files: list[str]):
    offenders: list[str] = []
    for name in project_files:
        path = PROJECT_ROOT / name
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if GROQ_KEY.search(text) or KEY_ASSIGNMENT.search(text):
            offenders.append(name)
    assert not offenders, f"possible secret values in: {offenders}"


def test_dotenv_is_ignored_and_not_tracked(project_files: list[str]):
    assert git("check-ignore", "-q", ".env").returncode == 0, ".env must be in .gitignore"
    assert ".env" not in project_files


def test_env_example_has_an_empty_key():
    example = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^GROQ_API_KEY=$", example, re.MULTILINE)

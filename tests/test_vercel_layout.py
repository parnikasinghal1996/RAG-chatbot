"""Phase 8: the files that make this a Vercel project agree with each other and with the code.

None of this can be proved by running the app, because Vercel is not here: it is the configuration
that decides what is uploaded, built, bundled, served and sent as headers. So each statement the
configuration makes is checked against the thing it is about: the headers against the ones the app
sets, the bundle against the files the code reads, the build command against the script it runs, the
Python version against the ones Vercel offers, the requirements against the libraries the serving
path may use."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app.main import SECURITY_HEADERS
from config.settings import PROJECT_ROOT

ROOT = PROJECT_ROOT
CONFIG = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
FUNCTION = CONFIG["functions"]["api/index.py"]
BUILD_ONLY = {
    "torch",
    "sentence-transformers",
    "transformers",
    "chromadb",
    "beautifulsoup4",
    "lxml",
    "playwright",
    "pytest",
    "ruff",
    "respx",
}
SERVING = {
    "fastapi",
    "uvicorn",
    "pydantic",
    "pydantic-settings",
    "pyyaml",
    "groq",
    "httpx",
    "numpy",
    "onnxruntime",
    "tokenizers",
}


def expand(pattern: str) -> list[str]:
    """``{a,b}/**`` -> ``["a/**", "b/**"]``: the only shapes vercel.json uses here."""
    match = re.fullmatch(r"\{([^}]*)\}(/.*)", pattern)
    if not match:
        return [pattern]
    return [name + match.group(2) for name in match.group(1).split(",")]


def covered(pattern: str, path: str) -> bool:
    for one in expand(pattern):
        folder = one.removesuffix("/**")
        if path == folder or path.startswith(folder + "/"):
            return True
    return False


def requirement_names(path: Path) -> list[str]:
    names = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if line and not line.startswith("-"):
            names.append(re.split(r"[=<>~!\[; ]", line)[0].lower().replace("_", "-"))
    return names


def files_under(*folders: str) -> list[str]:
    found = []
    for folder in folders:
        for path in sorted((ROOT / folder).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                found.append(path.relative_to(ROOT).as_posix())
    return found


# --- vercel.json -----------------------------------------------------------------------------


def test_the_project_is_other_with_one_function_that_everything_under_api_reaches():
    assert CONFIG["framework"] is None  # "Other": the entry is api/index.py, not a detected preset
    assert CONFIG["rewrites"] == [{"source": "/api/(.*)", "destination": "/api/index"}]
    assert (ROOT / "api" / "index.py").is_file()
    assert 10 <= FUNCTION["maxDuration"] <= 300  # the model's timeout and a retry fit; Hobby's cap


def test_the_headers_for_the_page_are_exactly_the_ones_the_app_sets_on_its_own_answers():
    (rule,) = CONFIG["headers"]
    assert re.search(r"api", rule["source"]) and "?!" in rule["source"]  # not for /api/*
    assert {h["key"]: h["value"] for h in rule["headers"]} == SECURITY_HEADERS
    # the page is the only thing these headers are for: the app sets them itself on /api/*
    assert len(rule["headers"]) == len(SECURITY_HEADERS)


def test_the_function_bundle_holds_every_file_the_code_reads():
    needed = files_under("config", "data/processed", "public", "serving/index")
    needed += ["serving/model/model.onnx", "serving/model/tokenizer.json"]
    missing = [p for p in needed if not covered(FUNCTION["includeFiles"], p)]
    assert missing == []


def test_nothing_the_code_imports_is_left_out_of_the_bundle():
    code = files_under("app", "rag", "common", "config", "ingest", "api")
    left_out = [p for p in code if covered(FUNCTION["excludeFiles"], p)]
    assert left_out == []
    for folder in ("tests", "docs", "eval", "models", "data/chroma", "data/raw"):
        assert covered(FUNCTION["excludeFiles"], folder + "/x")  # and the weight stays out


def test_nothing_the_build_or_the_function_needs_is_left_out_of_the_upload():
    ignored = [
        line.strip().rstrip("/")
        for line in (ROOT / ".vercelignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith(("#", "!"))
    ]
    needed = (
        files_under(
            "app", "rag", "common", "config", "ingest", "api", "public", "scripts", "serving"
        )
        + files_under("data/processed")
        + ["vercel.json", "requirements.txt", ".python-version"]
    )
    wrongly = [p for p in needed if any(p == i or p.startswith(i + "/") for i in ignored)]
    # serving/model is fetched into the build, so it may be absent from a checkout and is not listed
    assert wrongly == []
    for heavy in (".venv", "models", "data/chroma"):
        assert heavy in ignored


def test_the_build_command_runs_a_script_that_needs_nothing_installed():
    assert CONFIG["buildCommand"] == "python3 scripts/fetch_serving_assets.py"
    script = ROOT / "scripts" / "fetch_serving_assets.py"
    tree = ast.parse(script.read_text(encoding="utf-8"))
    imported = {
        (node.module if isinstance(node, ast.ImportFrom) else alias.name).split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in (node.names if isinstance(node, ast.Import) else [None])
    }
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}, imported


def test_the_build_script_uses_no_syntax_newer_than_python_3_9():
    # the build command runs whatever `python3` the build image has, which may be old
    source = (ROOT / "scripts" / "fetch_serving_assets.py").read_text(encoding="utf-8")
    ast.parse(source, feature_version=(3, 9))
    assert "from __future__ import annotations" in source  # so `X | None` is never evaluated
    with pytest.raises(SyntaxError):  # and the check itself can fail
        ast.parse("match x:\n    case 1:\n        pass\n", feature_version=(3, 9))


# --- the Python version and the requirements -----------------------------------------------------


def test_the_python_version_is_one_that_vercel_runs():
    major, minor = (
        int(part) for part in (ROOT / ".python-version").read_text().strip().split(".")[:2]
    )
    assert (major, minor) >= (3, 12)  # 3.12, 3.13 and 3.14 are what Vercel offers; 3.11 is not


def test_the_requirements_vercel_installs_are_the_serving_libraries_and_none_of_the_build_ones():
    names = requirement_names(ROOT / "requirements.txt")
    assert set(names) == SERVING
    assert not set(names) & BUILD_ONLY
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            assert "==" in line, f"{line!r} is not pinned"


def test_the_build_requirements_add_to_the_serving_ones_and_say_so():
    text = (ROOT / "requirements-build.txt").read_text(encoding="utf-8")
    assert "-r requirements.txt" in text
    assert {"torch", "sentence-transformers", "chromadb", "beautifulsoup4", "lxml"} <= set(
        requirement_names(ROOT / "requirements-build.txt")
    )
    assert "requirements-build.txt" in (ROOT / "Makefile").read_text(encoding="utf-8")


# --- the rest of the layout ------------------------------------------------------------------


def test_the_page_is_where_vercel_serves_static_files_from():
    for name in ("index.html", "app.js", "styles.css", "favicon.svg"):
        assert (ROOT / "public" / name).is_file(), name
    assert not (ROOT / "app" / "static").exists()


def test_the_entry_file_does_nothing_but_build_the_serving_app():
    tree = ast.parse((ROOT / "api" / "index.py").read_text(encoding="utf-8"))
    imports = [
        (node.module, [a.name for a in node.names])
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
    ]
    assert ("app.serving", ["build_serving_app"]) in imports
    assigned = {
        target.id: ast.unparse(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    assert assigned == {"app": "build_serving_app()"}


def git_ignores(path: str) -> bool | None:
    try:
        done = subprocess.run(
            ["git", "check-ignore", "-q", path], cwd=ROOT, capture_output=True, timeout=30
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {0: True, 1: False}.get(done.returncode)


def test_the_model_is_fetched_not_committed_and_the_index_is_committed():
    ignored = git_ignores("serving/model/model.onnx")
    if ignored is None:
        pytest.skip("git is not available")
    assert ignored is True  # 90 MB: fetched by the build command, never committed
    assert git_ignores("serving/index/vectors.npy") is False  # 160 KB: part of the checkout
    assert git_ignores("serving/assets.json") is False


def test_the_makefile_has_the_targets_the_documents_name():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    for target in ("export", "serving-assets", "serve-files", "gate-8"):
        assert re.search(rf"^{target}:", makefile, re.MULTILINE), target


def test_the_vercel_link_folder_is_ignored_because_it_holds_account_ids():
    ignored = git_ignores(".vercel/project.json")
    if ignored is None:
        pytest.skip("git is not available")
    assert ignored is True


def test_the_documents_tell_the_reader_to_switch_on_large_functions():
    # the serving path is 297 MB as Vercel counts it; a build without the variable stops at 225 MB
    for name in ("README.md", "docs/ARCHITECTURE.md"):
        assert "VERCEL_SUPPORT_LARGE_FUNCTIONS" in (ROOT / name).read_text(encoding="utf-8"), name
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "LAMBDA_SIZE_EXCEEDED" in readme  # the symptom of the variable's absence is in the table
    # `build.env` in vercel.json was tried and does not switch it on: the file must not pretend to
    assert '"build"' not in (ROOT / "vercel.json").read_text(encoding="utf-8")

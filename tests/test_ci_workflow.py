"""Phase 9: the continuous-integration workflow says what it should, and names only what exists.

The workflow cannot be run here, so these tests read it: its triggers, its permissions, the
commands a clean checkout needs and the order they come in, and that every script it names is in
the repository. The first real run is on GitHub; what this guards is the file drifting from the
repository after that."""

from __future__ import annotations

import re

import pytest
import yaml

from config.settings import PROJECT_ROOT

ROOT = PROJECT_ROOT
WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"
JOB_NAMES = ("tests (Python 3.11)", "tests (Python 3.12)", "serving path (clean Python 3.12)")


@pytest.fixture(scope="module")
def text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def workflow(text) -> dict:
    return yaml.safe_load(text)


def commands(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


def position(haystack: str, needle: str) -> int:
    found = haystack.find(needle)
    assert found >= 0, f"{needle!r} is not run"
    return found


def test_it_runs_on_every_push_and_pull_request_and_by_hand(workflow):
    triggers = workflow.get("on", workflow.get(True))  # YAML 1.1 reads a bare `on` as true
    assert {"push", "pull_request", "workflow_dispatch"} <= set(triggers)


def test_it_can_only_read_the_repository_and_uses_no_secrets(workflow, text):
    assert workflow["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in workflow["jobs"].values())
    assert "secrets." not in text  # nothing here needs a key, so none reaches a pull request's code
    assert "GROQ_API_KEY" not in text  # the real model is never called from CI


def test_a_hung_job_cannot_run_for_hours(workflow):
    for name, job in workflow["jobs"].items():
        assert 0 < job["timeout-minutes"] <= 60, name


def test_a_newer_push_cancels_the_older_run_of_the_same_ref(workflow):
    assert workflow["concurrency"]["cancel-in-progress"] is True
    assert "github.ref" in workflow["concurrency"]["group"]


def test_the_tests_run_on_the_pythons_the_project_supports(workflow):
    matrix = workflow["jobs"]["tests"]["strategy"]["matrix"]["python"]
    deployed = (ROOT / ".python-version").read_text(encoding="utf-8").strip()
    assert deployed in matrix  # what Vercel runs
    assert "3.11" in matrix  # what `make setup` prefers (BOOTSTRAP_PY)
    assert workflow["jobs"]["tests"]["strategy"]["fail-fast"] is False


def test_the_steps_are_the_ones_a_clean_checkout_needs_in_the_order_it_needs_them(workflow):
    run = commands(workflow["jobs"]["tests"])
    order = [
        "requirements-build.txt -r requirements-dev.txt",
        "scripts/fetch_model.py",
        "scripts/fetch_serving_assets.py",
        "-m ingest.embed",  # the index is git-ignored: it is built from the committed chunks
        "ruff check .",
        "ruff format --check .",
        "pytest -q",
    ]
    positions = [position(run, step) for step in order]
    assert positions == sorted(positions)


def test_the_torch_it_installs_is_the_pinned_one_and_the_cpu_build(workflow):
    run = commands(workflow["jobs"]["tests"])
    assert "grep -E '^torch==' requirements-build.txt" in run  # one pin, read from the file
    assert (
        "https://download.pytorch.org/whl/cpu" in run
    )  # the default wheel is several GB of GPU libraries
    pinned = re.findall(
        r"^torch==\S+", (ROOT / "requirements-build.txt").read_text(encoding="utf-8"), re.M
    )
    assert len(pinned) == 1


def test_every_script_it_runs_exists(text):
    named = set(re.findall(r"scripts/[\w./-]+\.py", text))
    assert {
        "scripts/fetch_model.py",
        "scripts/fetch_serving_assets.py",
        "scripts/check_slim_runtime.py",
    } <= named
    for script in sorted(named):
        assert (ROOT / script).is_file(), script


def test_the_suite_checks_the_committed_serving_index_against_the_index_it_builds(workflow):
    # Not a step of its own: tests/test_export_serving.py runs `export_serving.py --check` after
    # the workflow has built the Chroma index. That check compares content (rows and settings,
    # vectors to float rounding, not the build time), because a fresh build has a new time and, on
    # another machine, vectors that differ in the last bit; byte for byte it could never pass here.
    run = commands(workflow["jobs"]["tests"])
    assert position(run, "-m ingest.embed") < position(run, "pytest -q")
    suite = (ROOT / "tests" / "test_export_serving.py").read_text(encoding="utf-8")
    assert "def test_the_committed_serving_index_is_what_the_chroma_index_gives" in suite
    assert 'script.main(["--check"]) == 0' in suite


def test_the_browser_tests_and_the_serving_path_run_where_they_belong(workflow):
    steps = workflow["jobs"]["tests"]["steps"]
    browser = [step for step in steps if "tests/e2e" in step.get("run", "")]
    assert len(browser) == 1 and browser[0]["run"].strip().endswith("-m e2e")
    assert browser[0]["if"] == "matrix.python == '3.12'"  # 80 tests are not run twice
    serving = workflow["jobs"]["serving-path"]
    setup = next(
        step for step in serving["steps"] if step.get("uses", "").startswith("actions/setup-python")
    )
    assert setup["with"]["python-version"] == "3.12"
    assert "check_slim_runtime.py --python python" in commands(serving)


def test_the_models_are_cached_by_what_decides_them(workflow):
    for job in workflow["jobs"].values():
        caches = [step for step in job["steps"] if step.get("uses", "").startswith("actions/cache")]
        assert caches, "the model downloads are cached"
        for cache in caches:
            assert "hashFiles(" in cache["with"]["key"]
    serving = workflow["jobs"]["serving-path"]["steps"]
    cache = next(step for step in serving if step.get("uses", "").startswith("actions/cache"))
    assert (
        "serving/assets.json" in cache["with"]["key"]
    )  # the model is pinned there: a new pin, a new key


def test_every_action_is_pinned_to_a_major_version(text):
    used = re.findall(r"uses:\s*(\S+)", text)
    assert used
    for action in used:
        assert re.fullmatch(r"[\w-]+/[\w.-]+@v\d+", action), action


def test_the_readme_names_the_workflow_and_the_checks_to_require(workflow):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert ".github/workflows/tests.yml" in readme
    names = [workflow["jobs"]["serving-path"]["name"]]
    names += [
        f"tests (Python {version})"
        for version in workflow["jobs"]["tests"]["strategy"]["matrix"]["python"]
    ]
    assert sorted(names) == sorted(JOB_NAMES)  # the names the README tells a reader to require
    for name in JOB_NAMES:
        assert name in readme, name

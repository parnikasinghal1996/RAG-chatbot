"""Phase 8: the parts of ``scripts/check_slim_runtime.py`` that decide how big the bundle is.

The script itself is the gate (``make gate-8`` runs it in a clean environment), but its arithmetic
is what says "259 MB, under the limit", so the helpers that count the bundle are tested here."""

from __future__ import annotations

import importlib.util
import sys
from types import SimpleNamespace

import pytest

from config.settings import PROJECT_ROOT

_spec = importlib.util.spec_from_file_location(
    "check_slim_runtime_script", PROJECT_ROOT / "scripts" / "check_slim_runtime.py"
)
script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = script
_spec.loader.exec_module(script)


def test_a_brace_pattern_is_expanded_into_one_per_folder():
    assert script.brace_expand("{tests,docs}/**") == ["tests/**", "docs/**"]
    assert script.brace_expand("{data/raw,data/chroma}/**") == ["data/raw/**", "data/chroma/**"]
    assert script.brace_expand("models/**") == ["models/**"]


def test_a_path_is_excluded_when_it_is_the_folder_or_inside_it_and_not_a_lookalike():
    patterns = ["{tests,docs}/**", "eval/**"]
    assert script.excluded("tests/test_x.py", patterns) and script.excluded("docs/a/b.md", patterns)
    assert script.excluded("eval/run_eval.py", patterns) and script.excluded("tests", patterns)
    assert not script.excluded("testsuite/x.py", patterns)  # a folder that only starts the same
    assert not script.excluded("app/main.py", patterns)
    assert not script.excluded("app/tests_helper.py", patterns)


def test_the_bundle_holds_the_code_and_the_data_and_none_of_the_weight():
    if not (PROJECT_ROOT / "serving" / "model" / "model.onnx").exists():
        pytest.skip("serving/model is not fetched: make serving-assets")
    files = script.project_files()
    assert "app/main.py" in files and "api/index.py" in files and "public/index.html" in files
    assert "serving/index/vectors.npy" in files and "serving/model/model.onnx" in files
    assert "data/processed/hdfc-mid-cap.json" in files and "config/aliases.yaml" in files
    for left_out in ("tests/", "docs/", "eval/", "models/", "scripts/", "data/raw/", ".git/"):
        assert not [path for path in files if path.startswith(left_out)], left_out
    assert not [path for path in files if path.startswith("data/chroma/")]
    assert not [path for path in files if "__pycache__" in path or path.endswith(".pyc")]
    for needed in ("app/main.py", "serving/index/vectors.npy", "serving/model/model.onnx"):
        assert files[needed] > 0  # (an empty .gitkeep may be in the bundle; these may not be empty)
    assert 80 < script.megabytes(sum(files.values())) < 120  # the model is most of it


def test_the_packages_are_counted_without_the_installer_and_the_bytecode(tmp_path):
    site = tmp_path / "site-packages"
    (site / "numpy" / "__pycache__").mkdir(parents=True)
    (site / "numpy" / "core.so").write_bytes(b"x" * 1000)
    (site / "numpy" / "__pycache__" / "core.pyc").write_bytes(b"y" * 5000)
    (site / "pip").mkdir()
    (site / "pip" / "big.py").write_bytes(b"z" * 9000)
    (site / "setuptools-80.0.dist-info").mkdir()
    (site / "setuptools-80.0.dist-info" / "RECORD").write_bytes(b"r" * 700)
    (site / "single.py").write_bytes(b"s" * 40)
    assert script.packages_size(site) == {"numpy": 1000, "single.py": 40}


def test_a_megabyte_is_a_megabyte():
    assert script.megabytes(1024 * 1024) == 1.0 and script.megabytes(0) == 0.0


def test_headers_are_compared_by_lower_case_names():
    response = SimpleNamespace(
        headers=SimpleNamespace(items=lambda: [("Cache-Control", "no-store")])
    )
    assert script.lowered(response) == {"cache-control": "no-store"}


def test_a_failed_check_stops_the_run_and_a_passed_one_is_counted(capsys):
    script.PASSED.clear()
    script.check(True, "it is fine")
    assert script.PASSED == ["it is fine"] and "ok  it is fine" in capsys.readouterr().out
    with pytest.raises(SystemExit) as stopped:
        script.check(False, "it is not")
    assert stopped.value.code == 1 and "FAIL: it is not" in capsys.readouterr().err
    script.PASSED.clear()


def test_the_limits_are_vercels_and_a_margin_under_them():
    assert script.LIMIT_MB == 500 and script.BUDGET_MB < script.LIMIT_MB
    assert script.MEMORY_BUDGET_MB < 2048  # a Hobby function has 2 GB

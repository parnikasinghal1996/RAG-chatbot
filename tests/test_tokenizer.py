"""Phase 2: token counting uses the embedding model's own tokenizer, offline, without truncating."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from config.settings import PROJECT_ROOT, get_settings
from ingest.tokenizer import (
    MAX_TOKENS,
    count_tokens,
    count_wordpieces,
    get_tokenizer,
    model_max_seq_length,
)


def test_count_tokens_includes_the_two_special_tokens():
    assert count_tokens("") == 2
    assert count_wordpieces("") == 0
    for text in ("expense ratio", "HDFC Mid Cap Fund Direct Growth", "₹1,00,687.07 Cr"):
        assert count_tokens(text) == count_wordpieces(text) + 2


def test_counts_grow_with_text_and_are_never_truncated():
    one = count_tokens("expense ratio")
    many = count_tokens("expense ratio " * 400)
    assert many > 700 and many > MAX_TOKENS * 2  # far past the model's own limit: not cut off
    assert one < many


def test_max_tokens_matches_the_models_own_limit():
    assert model_max_seq_length() == MAX_TOKENS == 256
    # An independent read of the file sentence-transformers 6 takes the limit from. (Phase 0's
    # test_model_cache separately asserts that SentenceTransformer itself reports 256.)
    config = get_settings().embed_model_path / "tokenizer_config.json"
    assert json.loads(config.read_text(encoding="utf-8"))["model_max_length"] == MAX_TOKENS


def test_the_counting_tokenizer_itself_is_uncapped():
    assert get_tokenizer().model_max_length > 10**6  # lengths are measured, never cut


def test_model_max_seq_length_is_none_when_the_tokenizer_has_no_limit(tmp_path: Path, monkeypatch):
    # Copy the tokenizer files but drop model_max_length: Hugging Face then reports "unlimited".
    source = get_settings().embed_model_path
    for name in ("tokenizer.json", "tokenizer_config.json"):
        shutil.copy(source / name, tmp_path / name)
    config = json.loads((tmp_path / "tokenizer_config.json").read_text(encoding="utf-8"))
    config.pop("model_max_length")
    (tmp_path / "tokenizer_config.json").write_text(json.dumps(config), encoding="utf-8")
    assert model_max_seq_length(str(tmp_path)) is None


def test_the_tokenizer_is_loaded_once_and_lowercases():
    assert get_tokenizer() is get_tokenizer()
    assert get_tokenizer().tokenize("HDFC") == get_tokenizer().tokenize("hdfc")


def test_the_rupee_sign_is_not_an_unknown_token():
    tokenizer = get_tokenizer()
    ids = tokenizer.encode("₹1,00,687.07 Cr", add_special_tokens=False)
    assert tokenizer.unk_token_id not in ids  # amounts keep their information


def test_a_missing_model_folder_explains_how_to_fix_it(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="make setup"):
        get_tokenizer(str(tmp_path))


def test_counting_works_in_a_fresh_offline_process():
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from ingest.tokenizer import count_tokens; print(count_tokens('expense ratio'))",
        ],
        env=env,
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-1500:]
    assert int(proc.stdout.strip().splitlines()[-1]) == count_tokens("expense ratio")

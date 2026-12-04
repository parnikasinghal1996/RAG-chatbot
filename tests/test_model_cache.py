"""Phase 0: the embedding model is cached locally and loads without any network."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from config.settings import get_settings

CHECK = """
import sys
from sentence_transformers import SentenceTransformer
from transformers import AutoTokenizer

path = sys.argv[1]
model = SentenceTransformer(path, device="cpu")
dim = model.encode("expense ratio").shape[0]
assert dim == 384, f"dimension {dim}"
assert model.max_seq_length == 256, f"max_seq_length {model.max_seq_length}"
tokenizer = AutoTokenizer.from_pretrained(path)
assert len(tokenizer.encode("expense ratio", add_special_tokens=True)) > 2
print("ok", dim, model.max_seq_length)
"""


def test_model_loads_offline():
    path = get_settings().embed_model_path
    if not (path / "modules.json").is_file():
        pytest.fail(
            f"embedding model is not cached at {path}. "
            "Run `make setup` (or `python scripts/fetch_model.py`); see implementation/README.md "
            "section 7 if huggingface.co is blocked."
        )
    # A fresh process with the Hugging Face offline switches set from the start proves that
    # loading never touches the network.
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
    proc = subprocess.run(
        [sys.executable, "-c", CHECK, str(path)],
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert proc.stdout.startswith("ok 384 256")

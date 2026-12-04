"""Phase 2: count tokens with the embedding model's own tokenizer.

all-MiniLM-L6-v2 silently truncates its input at 256 tokens, special tokens included. Chunks
must therefore be measured exactly as the model will see them: ``count_tokens`` includes the
[CLS] and [SEP] tokens and never truncates, so a count above ``MAX_TOKENS`` means text would
be lost. The tokenizer is loaded from the local model folder only; no network is used.

Where the limit lives: sentence-transformers 6 reads ``max_seq_length`` from the tokenizer's
``model_max_length`` (``tokenizer_config.json``), not from ``sentence_bert_config.json`` as
earlier versions did. ``model_max_seq_length`` reports that value.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from config.settings import get_settings

MAX_TOKENS = 256  # the model's max_seq_length; a test asserts it matches the model folder
_UNSET = 10**6  # Hugging Face uses a huge number when a tokenizer has no length limit


@dataclass(frozen=True)
class _Loaded:
    tokenizer: Any
    max_seq_length: int | None


@lru_cache(maxsize=4)
def _load(model_dir: str | None) -> _Loaded:
    path = Path(model_dir) if model_dir else get_settings().embed_model_path
    if not (path / "tokenizer.json").is_file():
        raise FileNotFoundError(
            f"tokenizer not found in {path}. Run `make setup` "
            "(or `python scripts/fetch_model.py`); see implementation/README.md section 7 "
            "if huggingface.co is blocked."
        )
    from transformers import AutoTokenizer  # heavy import: only when first needed

    tokenizer = AutoTokenizer.from_pretrained(str(path), local_files_only=True)
    limit = tokenizer.model_max_length
    tokenizer.model_max_length = 10**9  # we measure lengths ourselves; mute the length warning
    return _Loaded(tokenizer, limit if limit < _UNSET else None)


def get_tokenizer(model_dir: str | None = None) -> Any:
    """The tokenizer, loaded once. ``model_dir`` defaults to ``EMBED_MODEL_PATH``."""
    return _load(model_dir).tokenizer


def model_max_seq_length(model_dir: str | None = None) -> int | None:
    """The model's own input limit, as its tokenizer config records it (None if unset)."""
    return _load(model_dir).max_seq_length


def count_tokens(text: str) -> int:
    """Tokens the model sees for ``text``, including [CLS] and [SEP] (an empty string is 2)."""
    return len(get_tokenizer().encode(text, add_special_tokens=True))


def count_wordpieces(text: str) -> int:
    """Tokens in ``text`` itself, without the two special tokens."""
    return len(get_tokenizer().encode(text, add_special_tokens=False))

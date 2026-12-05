"""Keep Hugging Face libraries off the network once the embedding model is cached locally."""

from __future__ import annotations

import os

OFFLINE_VARS = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")


def enforce_offline() -> None:
    """Switch Hugging Face libraries to local files only, unless the caller chose otherwise.

    Those libraries read the switches when they are first imported, so call this before the
    first import of ``huggingface_hub``, ``transformers`` or ``sentence_transformers`` in a
    process. The index builder and (from Phase 6) the serving app call it; only
    ``scripts/fetch_model.py``, which has to download, does not.
    """
    for name in OFFLINE_VARS:
        os.environ.setdefault(name, "1")

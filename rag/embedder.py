"""Phase 8: the embedding model for the serving path, without torch.

``OnnxEmbedder`` runs all-MiniLM-L6-v2 from its official ONNX export with onnxruntime,
``tokenizers`` and numpy, so a serving environment needs neither torch nor sentence-transformers
(about 1 GB of libraries between them). It answers the one method the retriever calls, ``encode``,
with the arguments and the result of ``SentenceTransformer.encode``. The pipeline is the model's
own: tokens cut at 256 (special tokens included), the mean of the token vectors over the attention
mask, then unit length. ``tests/test_embedder.py`` shows its vectors agree with sentence-
transformers' to about 1e-7, so an index built with one can be searched with the other.

The files come from ``serving/assets.json`` (``scripts/fetch_serving_assets.py``).
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from common.chroma import EMBEDDING_DIM
from common.errors import IndexMismatch
from ingest.tokenizer import MAX_TOKENS

MODEL_FILE = "model.onnx"
TOKENIZER_FILE = "tokenizer.json"
REQUIRED_INPUTS = {"input_ids", "attention_mask"}


class OnnxEmbedder:
    """``encode(texts)`` as a SentenceTransformer does it, from the ONNX export of the model."""

    max_seq_length = MAX_TOKENS

    def __init__(self, model_dir: Path | str, *, threads: int | None = None) -> None:
        folder = Path(model_dir)
        missing = [name for name in (MODEL_FILE, TOKENIZER_FILE) if not (folder / name).is_file()]
        if missing:
            raise FileNotFoundError(
                f"serving model file(s) {', '.join(missing)} not found in {folder}. "
                "Run `python scripts/fetch_serving_assets.py`."
            )
        # imported here, not at the top: the module can be imported anywhere, the libraries only
        # matter where a model is loaded
        import numpy
        import onnxruntime
        from tokenizers import Tokenizer

        self._np = numpy
        self._tokenizer = Tokenizer.from_file(str(folder / TOKENIZER_FILE))
        self._tokenizer.enable_truncation(max_length=MAX_TOKENS)
        self._tokenizer.enable_padding()  # to the longest in a batch; the mask hides the padding
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads or min(2, os.cpu_count() or 1)
        options.inter_op_num_threads = 1
        self._session = onnxruntime.InferenceSession(
            str(folder / MODEL_FILE), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self._inputs = {item.name for item in self._session.get_inputs()}
        self._probe()

    def _probe(self) -> None:
        """Refuse a model that is not the one the index was built with."""
        if not REQUIRED_INPUTS <= self._inputs:
            raise IndexMismatch(
                f"the ONNX model takes {sorted(self._inputs)}, expected at least "
                f"{sorted(REQUIRED_INPUTS)}"
            )
        dim = int(self.encode("dimension probe").shape[0])
        if dim != EMBEDDING_DIM:
            raise IndexMismatch(f"embedding model has dimension {dim}, expected {EMBEDDING_DIM}")

    def encode(
        self,
        texts: str | Sequence[str],
        batch_size: int = 32,
        normalize_embeddings: bool = True,
        show_progress_bar: bool = False,  # accepted for the sake of the same call; never shown
        **_ignored: Any,
    ) -> Any:
        """Vectors for ``texts``: one row each (float32), or one vector for a single string."""
        single = isinstance(texts, str)
        items = [texts] if single else list(texts)
        np = self._np
        rows = [
            self._embed(items[start : start + batch_size], normalize_embeddings)
            for start in range(0, len(items), max(1, batch_size))
        ]
        vectors = np.concatenate(rows) if rows else np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
        return vectors[0] if single else vectors

    def _embed(self, batch: list[str], normalize: bool) -> Any:
        np = self._np
        encoded = self._tokenizer.encode_batch(batch)
        ids = np.array([item.ids for item in encoded], dtype=np.int64)
        mask = np.array([item.attention_mask for item in encoded], dtype=np.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self._inputs:
            feeds["token_type_ids"] = np.zeros_like(ids)
        hidden = self._session.run(None, feeds)[0]  # (batch, tokens, 384)
        weights = mask[..., None].astype(np.float32)
        pooled = (hidden * weights).sum(axis=1) / np.clip(weights.sum(axis=1), 1e-9, None)
        if normalize:
            pooled = pooled / np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12, None)
        return pooled.astype(np.float32)

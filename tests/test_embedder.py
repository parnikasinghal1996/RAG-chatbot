"""Phase 8: the serving embedder (``rag/embedder.py``) gives the vectors the index was built with.

The index was built with sentence-transformers (torch). The serving path embeds questions with the
ONNX export through onnxruntime, so the two must agree: these tests compare them on every chunk of
the index, every golden question and a set of strings picked to be awkward (other scripts, emoji,
control characters, special tokens written as text, text far past the 256-token limit)."""

from __future__ import annotations

import json
import threading

import numpy as np
import pytest

from common.chroma import EMBEDDING_DIM
from common.errors import IndexMismatch
from config.settings import PROJECT_ROOT
from eval.golden import load_golden
from ingest.embed import embed_texts, load_model
from rag.embedder import OnnxEmbedder

MODEL_DIR = PROJECT_ROOT / "serving" / "model"
pytestmark = pytest.mark.skipif(
    not (MODEL_DIR / "model.onnx").exists(),
    reason="serving/model is not fetched here: python scripts/fetch_serving_assets.py",
)

AWKWARD = [
    "What is the expense ratio of HDFC Mid Cap Fund?",
    "₹1,00,000 SIP; NAV 231.60 on 04 Dec 2026!",
    "Déjà vu Zürich naïve café ÉCOLE",
    "日本語のテキスト 中文 한국어",
    "नमस्ते दुनिया مرحبا بالعالم",
    "emoji \U0001f600\U0001f680 and ​ zero​width",
    "tabs\tand\nnewlines  and   spaces",
    "UPPER lower MiXeD",
    "[CLS] [SEP] [MASK] [PAD] special tokens written in the text",
    "http://example.com/a?b=c&d=e#f",
    "don't can't it's 'quoted' \"double\"",
    "\x00\x01\x02 control characters",
    "ﷺ",
    "word " * 600,  # far past 256 tokens
    "a" * 5000,
    "x",
    " ",
]
CHUNKS = [json.loads(line)["text"] for line in (PROJECT_ROOT / "data" / "chunks.jsonl").open()]
QUESTIONS = [item.question for item in load_golden()]
TEXTS = AWKWARD + CHUNKS + QUESTIONS


@pytest.fixture(scope="module")
def embedder() -> OnnxEmbedder:
    return OnnxEmbedder(MODEL_DIR)


@pytest.fixture(scope="module")
def torch_vectors() -> np.ndarray:
    return np.array(embed_texts(TEXTS, load_model()), dtype=np.float32)


def test_the_vectors_are_the_ones_sentence_transformers_gives(embedder, torch_vectors):
    ours = embedder.encode(TEXTS)
    assert ours.shape == torch_vectors.shape == (len(TEXTS), EMBEDDING_DIM)
    assert ours.dtype == np.float32
    assert np.abs(ours - torch_vectors).max() < 1e-5
    assert (ours * torch_vectors).sum(axis=1).min() > 0.99999


def test_each_vector_is_a_unit_vector(embedder):
    norms = np.linalg.norm(embedder.encode(TEXTS), axis=1)
    assert np.abs(norms - 1).max() < 1e-5


def test_without_normalising_the_direction_is_the_same(embedder):
    raw = embedder.encode(AWKWARD[:6], normalize_embeddings=False)
    unit = embedder.encode(AWKWARD[:6])
    assert np.linalg.norm(raw, axis=1).min() > 1.01  # not unit length: it was left alone
    assert np.allclose(raw / np.linalg.norm(raw, axis=1, keepdims=True), unit, atol=1e-6)


def test_a_vector_does_not_depend_on_what_it_is_batched_with(embedder):
    texts = AWKWARD[:8] + CHUNKS[:8]
    alone = embedder.encode(texts, batch_size=1)
    together = embedder.encode(texts, batch_size=64)
    assert np.abs(alone - together).max() < 1e-5


def test_text_past_the_limit_is_cut_like_the_model_cuts_it(embedder):
    # the model sees 256 tokens: what comes after them cannot matter
    base = "word " * 400
    one, two = embedder.encode([base + "alpha beta", base + "gamma delta"])
    assert np.abs(one - two).max() < 1e-6


def test_one_string_gives_one_vector_and_no_text_gives_no_rows(embedder):
    assert embedder.encode("one question").shape == (EMBEDDING_DIM,)
    nothing = embedder.encode([])
    assert nothing.shape == (0, EMBEDDING_DIM) and nothing.dtype == np.float32


def test_it_takes_the_arguments_the_retriever_gives_a_sentence_transformer(embedder):
    vectors = embed_texts(["Expense ratio?", "ELSS lock-in period?"], embedder)
    assert len(vectors) == 2 and all(len(row) == EMBEDDING_DIM for row in vectors)
    assert np.allclose(vectors, embedder.encode(["Expense ratio?", "ELSS lock-in period?"]))


def test_the_same_embedder_can_be_used_from_several_threads(embedder):
    texts = (AWKWARD + CHUNKS[:20]) * 2
    expected = embedder.encode(texts, batch_size=1)
    results: dict[int, np.ndarray] = {}

    def work(number: int) -> None:
        results[number] = embedder.encode(texts[number::8], batch_size=1)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for number, got in results.items():
        assert np.abs(got - expected[number::8]).max() < 1e-6


def test_the_model_is_checked_when_it_is_loaded(embedder):
    wrong = object.__new__(OnnxEmbedder)
    wrong._np = np
    wrong._inputs = {"input_ids", "attention_mask"}
    wrong._embed = lambda batch, normalize: np.zeros((len(batch), 128), dtype=np.float32)
    with pytest.raises(IndexMismatch, match="dimension 128, expected 384"):
        wrong._probe()
    nameless = object.__new__(OnnxEmbedder)
    nameless._inputs = {"something_else"}
    with pytest.raises(IndexMismatch, match="takes"):
        nameless._probe()


def test_a_folder_without_the_files_says_how_to_get_them(tmp_path):
    with pytest.raises(FileNotFoundError, match="fetch_serving_assets"):
        OnnxEmbedder(tmp_path)
    (tmp_path / "tokenizer.json").write_text("{}", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="model.onnx"):
        OnnxEmbedder(tmp_path)


def test_it_loads_quickly_and_asks_for_no_heavy_library():
    import subprocess
    import sys

    code = (
        "import sys, time; t = time.perf_counter(); "
        "from rag.embedder import OnnxEmbedder; "
        f"e = OnnxEmbedder({str(MODEL_DIR)!r}); e.encode('probe'); "
        "heavy = [m for m in ('torch', 'sentence_transformers', 'transformers', 'chromadb') "
        "if m in sys.modules]; "
        "print(round(time.perf_counter() - t, 1), heavy)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=120
    )
    seconds, heavy = done.stdout.strip().split(" ", 1)
    assert done.returncode == 0, done.stderr[-2000:]
    assert heavy == "[]" and float(seconds) < 30  # a cold disk is slow; this is only a sanity bound

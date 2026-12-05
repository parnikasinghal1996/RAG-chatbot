"""Phase 8: the serving path (ONNX model, index in files) behaves as the built path (sentence-
transformers, Chroma) on every question this repository holds.

Two retrievers, one on each backend, are asked the golden questions, the retrieval golden set and
the demo prompts: they must find the same chunks, in the same order, with the same scores, and the
whole pipeline, with no language model, must give the same replies word for word. That is what
lets the evaluation, the thresholds and the browser tests of the earlier phases stand for the
serving path too."""

from __future__ import annotations

import json

import numpy as np
import pytest

from app.pipeline import Pipeline
from app.runtime import build_runtime
from common.corpus import load_corpus_info
from config.settings import PROJECT_ROOT, Settings
from eval.demo import DEMO
from eval.golden import load_golden
from rag.query_prep import prepare
from rag.retrieve import Retriever

SETTINGS = Settings(_env_file=None)
FILES = Settings(_env_file=None, vector_backend="files")
pytestmark = pytest.mark.skipif(
    not (SETTINGS.chroma_path / "chroma.sqlite3").exists()
    or not (PROJECT_ROOT / "serving" / "model" / "model.onnx").exists()
    or not (PROJECT_ROOT / "serving" / "index" / "index.json").exists(),
    reason="needs the Chroma index, the serving index and the serving model: make ingest setup",
)

RETRIEVAL_GOLDEN = [
    json.loads(line)["query"]
    for line in (PROJECT_ROOT / "eval" / "retrieval_golden.jsonl").read_text("utf-8").splitlines()
    if line.strip()
]
QUESTIONS = list(
    dict.fromkeys(
        [item.question for item in load_golden()] + RETRIEVAL_GOLDEN + [d.prompt for d in DEMO]
    )
)


@pytest.fixture(scope="module")
def retrievers():
    built, served = Retriever(settings=SETTINGS), Retriever(settings=FILES)
    built.warm()
    served.warm()
    return built, served


def test_there_are_a_good_many_questions_to_compare():
    assert len(QUESTIONS) > 190


def test_both_backends_find_the_same_chunks_in_the_same_order_with_the_same_scores(retrievers):
    built, served = retrievers
    differences = []
    worst = 0.0
    for question in QUESTIONS:
        prep = prepare(question)
        a, b = built.retrieve(prep), served.retrieve(prep)
        ids_a = [hit.chunk.chunk_id for hit in a.chunks]
        ids_b = [hit.chunk.chunk_id for hit in b.chunks]
        if (ids_a, a.source_id, a.confident, a.missing_facts) != (
            ids_b,
            b.source_id,
            b.confident,
            b.missing_facts,
        ):
            differences.append(question)
            continue
        for hit_a, hit_b in zip(a.chunks, b.chunks, strict=True):
            worst = max(worst, abs(hit_a.score - hit_b.score))
            assert hit_a.chunk == hit_b.chunk  # the text and the metadata too
    assert differences == []
    assert worst < 1e-4


def test_the_pipeline_gives_the_same_replies_without_a_model(retrievers):
    built, served = retrievers
    corpus = load_corpus_info()
    one = Pipeline(built, None, SETTINGS, corpus)
    other = Pipeline(served, None, FILES, corpus)
    differences = [
        question
        for question in QUESTIONS
        if one.answer(question).model_dump() != other.answer(question).model_dump()
    ]
    assert differences == []


def test_the_files_backend_starts_healthy_and_counts_the_same_chunks(retrievers):
    built, served = retrievers
    assert served.count() == built.count() == 105
    runtime = build_runtime(FILES.model_copy(update={"allow_no_llm": True}), llm=None)
    health = runtime.health()
    assert health["status"] == "degraded" and health["index_count"] == 105  # no model, so degraded
    assert health["embedding_model"] == "sentence-transformers/all-MiniLM-L6-v2"


def test_the_files_backend_really_reads_the_files_and_uses_the_onnx_model(retrievers):
    from common.vectorstore import ArrayCollection
    from rag.embedder import OnnxEmbedder

    built, served = retrievers
    assert isinstance(served._collection, ArrayCollection)
    assert isinstance(served._model, OnnxEmbedder)
    assert not isinstance(built._collection, ArrayCollection)  # and the other one does not
    assert not isinstance(built._model, OnnxEmbedder)


def test_both_backends_embed_a_question_to_the_same_vector(retrievers):
    from ingest.embed import embed_texts

    built, served = retrievers
    texts = [prepare(question).expanded for question in QUESTIONS[:60]]
    one = np.array(embed_texts(texts, built._model), dtype=np.float32)
    other = np.array(embed_texts(texts, served._model), dtype=np.float32)
    assert np.abs(one - other).max() < 1e-5

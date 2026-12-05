"""Phase 3: embeddings, the index build, verification, the run and its command line."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from common.chroma import (
    EMBEDDING_DIM,
    assert_config_match,
    assert_model_match,
    collection_names,
    get_client,
    get_collection,
    space_of,
)
from common.errors import GateFailed, IndexMismatch
from common.models import Chunk
from config.settings import get_settings
from ingest import chunk as chunking
from ingest import embed
from ingest.chunk import read_chunks
from ingest.tokenizer import MAX_TOKENS
from tests.processed_builders import FIXTURE_FILES

FIXTURES = Path(__file__).parent / "fixtures"
CFG = "c0ffee" * 6 + "c0ff"  # a stand-in chunk config hash
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
LATER = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)


# --- fixtures and helpers ---------------------------------------------------------------


@pytest.fixture(scope="session")
def model():
    return embed.load_model()


@pytest.fixture(scope="session")
def chunks() -> list[Chunk]:
    return read_chunks(FIXTURES / "chunks_golden.jsonl")  # chunks of the synthetic documents


@pytest.fixture
def chroma(tmp_path: Path) -> Path:
    return tmp_path / "chroma"


@pytest.fixture(scope="module")
def built(tmp_path_factory, chunks, model):
    """One shared index, for tests that only read it."""
    path = tmp_path_factory.mktemp("shared-index") / "chroma"
    stats = embed.build_index(chunks, chunk_cfg_hash=CFG, chroma_path=path, model=model, now=NOW)
    return path, stats


def build(chunks, model, chroma: Path, **kwargs) -> embed.IndexStats:
    kwargs.setdefault("now", NOW)
    kwargs.setdefault("chunk_cfg_hash", CFG)
    return embed.build_index(chunks, chroma_path=chroma, model=model, **kwargs)


def live(chroma: Path):
    return get_collection(get_client(chroma), get_settings().collection)


def first_fact(chunks: list[Chunk]) -> Chunk:
    return next(c for c in chunks if c.metadata.kind == "fact")


def chunk_inputs(tmp_path: Path) -> dict:
    """Chunk the synthetic documents into a temp folder (a real chunks file and report)."""
    input_dir = tmp_path / "docs"
    input_dir.mkdir(parents=True)
    for name in FIXTURE_FILES:
        shutil.copy(FIXTURES / name, input_dir / name)
    chunks_path, report_path = tmp_path / "chunks.jsonl", tmp_path / "chunks_report.json"
    chunking.run_chunking(input_dir, chunks_path, report_path)
    return {"chunks_path": chunks_path, "chunks_report_path": report_path}


def run(tmp_path: Path, model, inputs: dict, **kwargs) -> embed.EmbedRun:
    return embed.run_embedding(
        **inputs,
        index_report_path=tmp_path / "index.json",
        chroma_path=tmp_path / "chroma",
        model=model,
        now=NOW,
        **kwargs,
    )


def cli(tmp_path: Path, inputs: dict, *extra: str) -> list[str]:
    return [
        "--chunks", str(inputs["chunks_path"]),
        "--chunks-report", str(inputs["chunks_report_path"]),
        "--index-report", str(tmp_path / "index.json"),
        "--chroma", str(tmp_path / "chroma"),
        *extra,
    ]  # fmt: skip


# --- the model --------------------------------------------------------------------------


def test_the_model_is_384_dimensional_with_a_256_token_limit(model):
    assert model.max_seq_length == MAX_TOKENS == 256
    assert len(embed.embed_texts(["x"], model)[0]) == EMBEDDING_DIM == 384


def test_vectors_are_unit_length(model):
    texts = ["expense ratio", "ELSS lock-in", "₹1,00,687.07 Cr"]
    vectors = np.array(embed.embed_texts(texts, model))
    assert vectors.shape == (3, 384)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-3)


def test_the_same_text_gives_the_same_vector_alone_or_in_a_batch(model):
    texts = [f"chunk number {i} about the fund" for i in range(40)]
    batch = np.array(embed.embed_texts(texts, model))
    alone = np.array(embed.embed_texts([texts[7]], model))[0]
    assert np.allclose(batch[7], alone, atol=1e-5)
    assert np.array_equal(batch, np.array(embed.embed_texts(texts, model)))  # and run to run


def test_nothing_in_gives_nothing_out(model):
    assert embed.embed_texts([], model) == []


def test_related_texts_are_closer_than_unrelated_ones(model):
    texts = ["expense ratio of the fund", "total expense ratio", "riskometer very high"]
    a, b, c = (np.array(v) for v in embed.embed_texts(texts, model))
    assert a @ b > a @ c


def test_load_model_is_cached_and_a_missing_folder_explains_itself(tmp_path: Path, model):
    assert embed.load_model() is embed.load_model()
    with pytest.raises(FileNotFoundError, match="make setup"):
        embed.load_model(str(tmp_path))


def test_a_model_with_the_wrong_dimension_or_limit_is_refused(monkeypatch):
    """Uses an explicit path so it gets its own cache entry (and the shared model stays cached)."""
    path = str(get_settings().embed_model_path)
    monkeypatch.setattr(embed, "EMBEDDING_DIM", 100)
    with pytest.raises(IndexMismatch, match="dimension 384, expected 100"):
        embed.load_model(path)
    monkeypatch.undo()
    monkeypatch.setattr(embed, "MAX_TOKENS", 128)
    with pytest.raises(IndexMismatch, match="max_seq_length is 256"):
        embed.load_model(path)


# --- build_index ------------------------------------------------------------------------


def test_every_chunk_is_stored_with_its_text_vector_and_metadata(built, chunks, model):
    path, stats = built
    collection = live(path)
    assert stats.count == collection.count() == len(chunks)
    stored = collection.get(include=["documents", "metadatas", "embeddings"])
    by_id = {
        cid: (doc, meta, vec)
        for cid, doc, meta, vec in zip(
            stored["ids"],
            stored["documents"],
            stored["metadatas"],
            stored["embeddings"],
            strict=True,
        )
    }
    assert set(by_id) == {c.chunk_id for c in chunks}
    for chunk in chunks:
        document, metadata, vector = by_id[chunk.chunk_id]
        assert document == chunk.text
        assert metadata == chunk.metadata.model_dump()
        assert all(isinstance(v, str | int) for v in metadata.values())
        assert np.linalg.norm(vector) == pytest.approx(1.0, abs=1e-3)
        assert np.allclose(vector, embed.embed_texts([chunk.text], model)[0], atol=1e-5)


def test_the_collection_records_model_hash_dimension_and_cosine_space(built):
    path, stats = built
    collection = live(path)
    settings = get_settings()
    assert collection.metadata == {
        "embedding_model": settings.embed_model,
        "chunk_cfg_hash": CFG,
        "dim": EMBEDDING_DIM,
        "built_at": "2026-12-05T09:00:00+00:00",
    }
    assert space_of(collection) == "cosine"
    assert collection.configuration["embedding_function"] is None
    assert (stats.collection, stats.dim, stats.chunk_cfg_hash) == (
        settings.collection,
        EMBEDDING_DIM,
        CFG,
    )
    assert_model_match(collection, settings)
    assert_config_match(collection, CFG)


def test_the_collection_cannot_embed_text_itself(built):
    path, _ = built
    with pytest.raises(ValueError, match="embedding function"):
        live(path).query(query_texts=["chroma's own embedder must never be used"], n_results=1)


def test_each_chunk_finds_itself_first_when_queried_by_its_own_vector(built, chunks, model):
    path, _ = built
    collection = live(path)
    vectors = embed.embed_texts([c.text for c in chunks], model)
    found = collection.query(query_embeddings=vectors, n_results=1, include=["distances"])
    assert [ids[0] for ids in found["ids"]] == [c.chunk_id for c in chunks]
    assert all(distance[0] < 0.01 for distance in found["distances"])


def test_a_rebuild_is_a_full_rebuild_with_no_duplicates_stale_entries_or_leftovers(
    chunks, model, chroma
):
    build(chunks, model, chroma, now=NOW)
    smaller = chunks[:10]
    stats = build(smaller, model, chroma, now=LATER)
    collection = live(chroma)
    assert stats.count == collection.count() == 10
    assert set(collection.get()["ids"]) == {c.chunk_id for c in smaller}  # stale ids are gone
    assert collection.metadata["built_at"] == "2026-12-05T10:00:00+00:00"
    assert collection_names(get_client(chroma)) == [get_settings().collection]  # no staging left


def test_rebuilding_the_same_chunks_twice_leaves_the_same_index(chunks, model, chroma):
    build(chunks, model, chroma)
    first = live(chroma).get(include=["documents", "embeddings"])
    build(chunks, model, chroma, now=LATER)
    second = live(chroma).get(include=["documents", "embeddings"])
    assert live(chroma).count() == len(chunks)
    assert sorted(first["ids"]) == sorted(second["ids"])
    order_a = np.argsort(first["ids"])
    order_b = np.argsort(second["ids"])
    assert np.allclose(
        np.array(first["embeddings"])[order_a], np.array(second["embeddings"])[order_b]
    )


def test_chunks_are_written_in_batches(chunks, model, chroma):
    stats = build(chunks, model, chroma, batch_size=7)
    assert stats.count == len(chunks) == live(chroma).count()


def test_a_leftover_staging_collection_from_a_crashed_build_is_replaced(chunks, model, chroma):
    client = get_client(chroma)
    junk = client.create_collection(
        get_settings().collection + "__staging",
        configuration={"hnsw": {"space": "cosine"}},
        embedding_function=None,
    )
    junk.add(ids=["junk"], embeddings=[[1.0] + [0.0] * (EMBEDDING_DIM - 1)])
    build(chunks, model, chroma)
    assert collection_names(get_client(chroma)) == [get_settings().collection]
    assert "junk" not in live(chroma).get()["ids"]


def test_empty_and_duplicate_inputs_raise_and_leave_the_live_index_alone(chunks, model, chroma):
    build(chunks, model, chroma)
    with pytest.raises(GateFailed, match="no chunks"):
        build([], model, chroma, now=LATER)
    duplicated = [*chunks, chunks[0]]
    with pytest.raises(GateFailed) as caught:
        build(duplicated, model, chroma, now=LATER)
    assert caught.value.problems == [f"duplicate chunk id {chunks[0].chunk_id}"]
    collection = live(chroma)
    assert collection.count() == len(chunks)
    assert collection.metadata["built_at"] == "2026-12-05T09:00:00+00:00"  # untouched


def test_a_failed_verification_never_replaces_the_live_index(chunks, model, chroma, monkeypatch):
    build(chunks, model, chroma, now=NOW)

    def refuse(*args, **kwargs):
        raise GateFailed("index verification failed", ["simulated corruption"])

    monkeypatch.setattr(embed, "verify_index", refuse)
    with pytest.raises(GateFailed, match="verification failed"):
        build(chunks[:5], model, chroma, now=LATER)
    collection = live(chroma)
    assert collection.count() == len(chunks)
    assert collection.metadata["built_at"] == "2026-12-05T09:00:00+00:00"
    assert collection_names(get_client(chroma)) == [get_settings().collection]


def test_an_interrupted_build_cleans_up_its_staging_collection(chunks, model, chroma, monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(embed, "verify_index", interrupt)
    with pytest.raises(KeyboardInterrupt):
        build(chunks, model, chroma)
    assert collection_names(get_client(chroma)) == []  # nothing half-built is left behind


def test_chunks_with_identical_text_but_different_ids_still_index_and_verify(chunks, model, chroma):
    twin = chunks[0].model_copy(update={"chunk_id": "twin:fact:copy"})
    stats = build([*chunks, twin], model, chroma)
    assert stats.count == len(chunks) + 1 and stats.verified.min_similarity >= 0.99


# --- verify_index -----------------------------------------------------------------------


def test_verify_passes_on_a_good_index_and_reports_what_it_checked(built, chunks, model):
    path, _ = built
    result = embed.verify_index(live(path), chunks, model=model)
    assert result.checked == result.count == len(chunks)
    assert result.min_similarity >= embed.MIN_SELF_SIMILARITY


def test_sampling_is_seeded_bounded_and_can_be_turned_off(built, chunks, model, monkeypatch):
    path, _ = built
    seen: list[list[str]] = []
    original = embed.embed_texts
    monkeypatch.setattr(
        embed,
        "embed_texts",
        lambda texts, m=None: (seen.append(list(texts)), original(texts, m))[1],
    )
    collection = live(path)
    first = embed.verify_index(collection, chunks, model=model, sample=5)
    second = embed.verify_index(collection, chunks, model=model, sample=5)
    other = embed.verify_index(collection, chunks, model=model, sample=5, seed=1)
    assert first.checked == second.checked == other.checked == 5
    assert seen[0] == seen[1]  # the same seed picks the same chunks
    assert seen[0] != seen[2]  # a different seed picks different ones
    assert embed.verify_index(collection, chunks, model=model, sample=10_000).checked == len(chunks)
    assert embed.verify_index(collection, chunks, model=model).checked == len(chunks)


def test_verify_catches_a_missing_vector(chunks, model, chroma):
    build(chunks, model, chroma)
    collection = live(chroma)
    collection.delete(ids=[chunks[3].chunk_id])
    with pytest.raises(GateFailed) as caught:
        embed.verify_index(collection, chunks, model=model)
    assert any(
        f"holds {len(chunks) - 1} vectors but there are {len(chunks)} chunks" in p
        for p in caught.value.problems
    )


def test_verify_catches_a_vector_that_belongs_to_other_text(chunks, model, chroma):
    build(chunks, model, chroma)
    collection = live(chroma)
    wrong = embed.embed_texts([chunks[0].text], model)[0]
    collection.update(ids=[chunks[1].chunk_id], embeddings=[wrong])
    with pytest.raises(GateFailed) as caught:
        embed.verify_index(collection, chunks, model=model)
    assert any(chunks[1].chunk_id in p for p in caught.value.problems)


def test_verify_catches_a_vector_that_has_drifted_even_if_it_is_still_nearest(
    chunks, model, chroma
):
    """The right chunk still comes back first, so only the similarity threshold can notice."""
    build(chunks, model, chroma)
    collection = live(chroma)
    target = chunks[4]
    original = np.array(embed.embed_texts([target.text], model)[0])
    noise = np.random.default_rng(0).normal(size=original.shape)
    drifted = original + 0.35 * noise / np.linalg.norm(noise)
    drifted /= np.linalg.norm(drifted)
    assert (
        0.9 < float(original @ drifted) < embed.MIN_SELF_SIMILARITY
    )  # close, but not close enough
    collection.update(ids=[target.chunk_id], embeddings=[drifted.tolist()])
    with pytest.raises(GateFailed) as caught:
        embed.verify_index(collection, chunks, model=model)
    drift = f"{target.chunk_id}: self-similarity {float(original @ drifted):.4f} < 0.99"
    # Exactly one problem about the drifted chunk, and it is the similarity, not "did not come
    # back first". Chroma's update of a vector can, in about 1 run in 50, leave a different chunk
    # hard to find (the graph search misses it); that is the index, not what this checks, so the
    # other chunks are not compared.
    assert [p for p in caught.value.problems if p.startswith(f"{target.chunk_id}:")] == [drift]


def test_verify_catches_altered_document_text(chunks, model, chroma):
    build(chunks, model, chroma)
    collection = live(chroma)
    target = chunks[2].chunk_id
    stored = collection.get(ids=[target], include=["embeddings"])["embeddings"][0]
    # Chroma would try to re-embed a changed document, and has no embedder, so keep the vector.
    collection.update(ids=[target], documents=["something else entirely"], embeddings=[stored])
    with pytest.raises(GateFailed, match="1 problem") as caught:
        embed.verify_index(collection, chunks, model=model)
    assert "did not come back first" in caught.value.problems[0]


def test_verify_catches_altered_metadata(chunks, model, chroma):
    build(chunks, model, chroma)
    collection = live(chroma)
    target = first_fact(chunks)
    collection.update(
        ids=[target.chunk_id],
        metadatas=[{**target.metadata.model_dump(), "fact_value": "tampered"}],
    )
    with pytest.raises(GateFailed) as caught:
        embed.verify_index(collection, chunks, model=model)
    assert caught.value.problems == [f"{target.chunk_id}: stored metadata differs from the chunk's"]


# --- assert_model_match against a real build --------------------------------------------


def test_altering_the_collection_metadata_makes_the_model_check_fail(chunks, model, chroma):
    build(chunks, model, chroma)
    collection = live(chroma)
    assert_model_match(collection, get_settings())
    collection.modify(
        metadata={"embedding_model": "other/model", "dim": EMBEDDING_DIM, "chunk_cfg_hash": CFG}
    )
    with pytest.raises(IndexMismatch, match="other/model"):
        assert_model_match(live(chroma), get_settings())


# --- the run ----------------------------------------------------------------------------


def test_run_embedding_builds_verifies_and_writes_the_index_report(tmp_path: Path, model):
    inputs = chunk_inputs(tmp_path)
    result = run(tmp_path, model, inputs)
    chunk_report = json.loads(inputs["chunks_report_path"].read_text(encoding="utf-8"))
    collection = live(tmp_path / "chroma")

    assert collection.count() == chunk_report["totals"]["chunks"] == result.stats.count
    assert collection.metadata["chunk_cfg_hash"] == chunk_report["chunk_cfg_hash"]
    report = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert report == result.report
    assert report["count"] == result.stats.count and report["dim"] == EMBEDDING_DIM
    assert report["embedding_model"] == get_settings().embed_model
    assert report["distance_space"] == "cosine"
    assert report["built_at"] == "2026-12-05T09:00:00+00:00"
    assert report["chunk_cfg_hash"] == chunk_report["chunk_cfg_hash"]
    assert report["chunks"] == {
        "fact": chunk_report["totals"]["fact"],
        "section": chunk_report["totals"]["section"],
    }
    assert report["verified"]["checked"] == report["count"]
    assert report["verified"]["min_similarity"] >= embed.MIN_SELF_SIMILARITY


def test_the_run_refuses_missing_failed_or_inconsistent_chunk_inputs(tmp_path: Path, model):
    inputs = chunk_inputs(tmp_path)
    report_path, chunks_path = inputs["chunks_report_path"], inputs["chunks_path"]
    good_report = json.loads(report_path.read_text(encoding="utf-8"))

    def write_report(**changes):
        report_path.write_text(json.dumps({**good_report, **changes}), encoding="utf-8")

    write_report(ok=False)
    with pytest.raises(GateFailed, match="last chunking run failed"):
        run(tmp_path, model, inputs)

    write_report(totals={**good_report["totals"], "chunks": 999})
    with pytest.raises(GateFailed, match="stale") as caught:
        run(tmp_path, model, inputs)
    assert "has 44 chunks but its report says 999" in caught.value.problems[0]

    write_report(chunk_cfg_hash="0" * 40)
    with pytest.raises(GateFailed, match="stale") as caught:
        run(tmp_path, model, inputs)
    assert "older chunk config" in caught.value.problems[0]

    report_path.unlink()
    with pytest.raises(GateFailed, match="chunks report not found"):
        run(tmp_path, model, inputs)

    write_report()
    chunks_path.unlink()
    with pytest.raises(GateFailed, match="chunks file not found"):
        run(tmp_path, model, inputs)
    assert not (tmp_path / "chroma").exists()  # every refusal happened before the index was touched


# --- check_index and the command line ---------------------------------------------------


def test_check_index_passes_on_a_fresh_build_and_finds_every_kind_of_damage(tmp_path: Path, model):
    inputs = chunk_inputs(tmp_path)
    run(tmp_path, model, inputs)
    where = {**inputs, "chroma_path": tmp_path / "chroma", "model": model}
    assert embed.check_index(**where) == []

    collection = live(tmp_path / "chroma")
    victim = read_chunks(inputs["chunks_path"])[5]
    collection.delete(ids=[victim.chunk_id])
    problems = embed.check_index(**where)
    assert any("vectors but there are" in p for p in problems)

    other_hash = embed.build_index(
        read_chunks(inputs["chunks_path"]),
        chunk_cfg_hash="1" * 40,
        chroma_path=tmp_path / "chroma",
        model=model,
    )
    assert other_hash.count == len(read_chunks(inputs["chunks_path"]))
    assert any("make ingest" in p for p in embed.check_index(**where))

    live(tmp_path / "chroma").modify(
        metadata={"embedding_model": "other/model", "dim": EMBEDDING_DIM}
    )
    assert any("other/model" in p for p in embed.check_index(**where))


def test_check_index_reports_a_missing_index(tmp_path: Path, model):
    inputs = chunk_inputs(tmp_path)
    problems = embed.check_index(**inputs, chroma_path=tmp_path / "empty-chroma", model=model)
    assert len(problems) == 1 and "make embed" in problems[0]


def test_cli_builds_prints_stats_and_check_confirms(tmp_path: Path, capsys):
    inputs = chunk_inputs(tmp_path)
    assert embed.main(cli(tmp_path, inputs)) == 0
    out = capsys.readouterr().out
    for label in (
        "collection",
        "vectors",
        "embedding model",
        "chunk_cfg_hash",
        "built_at",
        "verified",
    ):
        assert label in out
    assert "(384-d, cosine)" in out
    assert (tmp_path / "index.json").is_file()

    assert embed.main(cli(tmp_path, inputs, "--check")) == 0
    assert "up to date and verified" in capsys.readouterr().out
    assert embed.main(cli(tmp_path, inputs, "--sample", "5")) == 0


def test_cli_check_fails_when_the_index_is_damaged(tmp_path: Path, capsys):
    inputs = chunk_inputs(tmp_path)
    assert embed.main(cli(tmp_path, inputs)) == 0
    live(tmp_path / "chroma").delete(ids=[read_chunks(inputs["chunks_path"])[0].chunk_id])
    capsys.readouterr()
    assert embed.main(cli(tmp_path, inputs, "--check")) == 1
    assert "PROBLEM" in capsys.readouterr().err


def test_cli_exit_codes_for_failures(tmp_path: Path, capsys, monkeypatch):
    inputs = chunk_inputs(tmp_path)
    inputs["chunks_path"].unlink()
    assert embed.main(cli(tmp_path, inputs)) == 1  # a refused input is a failed gate
    assert "GATE FAILED" in capsys.readouterr().err

    inputs = chunk_inputs(tmp_path / "again")
    monkeypatch.setattr(
        embed, "load_model", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("no model"))
    )
    assert (
        embed.main(cli(tmp_path / "again", inputs)) == 2
    )  # a missing model is an environment error
    assert "no model" in capsys.readouterr().err

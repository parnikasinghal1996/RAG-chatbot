"""Phase 3: the shared ChromaDB helpers refuse anything that is not built the way queries assume."""

from __future__ import annotations

from pathlib import Path

import pytest

from common.chroma import (
    EMBEDDING_DIM,
    assert_config_match,
    assert_model_match,
    collection_names,
    get_client,
    get_collection,
    space_of,
    to_similarity,
)
from common.errors import IndexMismatch, IndexMissing
from config.settings import Settings

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
SETTINGS = Settings(_env_file=None)


def make_collection(
    client,
    name: str = "test-collection",
    *,
    model: str | None = MODEL,
    dim: int | None = EMBEDDING_DIM,
    space: str = "cosine",
    cfg_hash: str | None = "abc123",
):
    metadata: dict = {}
    if model is not None:
        metadata["embedding_model"] = model
    if dim is not None:
        metadata["dim"] = dim
    if cfg_hash is not None:
        metadata["chunk_cfg_hash"] = cfg_hash
    return client.create_collection(
        name,
        configuration={"hnsw": {"space": space}},
        metadata=metadata or None,
        embedding_function=None,
    )


@pytest.fixture
def client(tmp_path: Path):
    return get_client(tmp_path / "chroma")


# --- the client -------------------------------------------------------------------------


def test_telemetry_is_off(client):
    assert client.get_settings().anonymized_telemetry is False


def test_the_index_persists_on_disk_across_clients(tmp_path: Path):
    path = tmp_path / "chroma"
    first = make_collection(get_client(path), "kept")
    first.add(ids=["a"], documents=["alpha"], embeddings=[[1.0] + [0.0] * (EMBEDDING_DIM - 1)])
    assert (path / "chroma.sqlite3").is_file()
    assert get_collection(get_client(path), "kept").count() == 1


def test_collection_names_lists_what_exists(client):
    assert collection_names(client) == []
    make_collection(client, "one")
    make_collection(client, "two")
    assert sorted(collection_names(client)) == ["one", "two"]


# --- collections have no embedding function ---------------------------------------------


def test_a_collection_cannot_embed_text_so_chromas_own_embedder_is_never_used(client):
    make_collection(client, "plain")
    collection = get_collection(client, "plain")
    with pytest.raises(ValueError, match="embedding function"):
        collection.query(query_texts=["this would need a built-in embedder"], n_results=1)


def test_a_missing_collection_is_reported_as_a_missing_index(client):
    with pytest.raises(IndexMissing, match="make embed"):
        get_collection(client, "never-built")
    assert issubclass(IndexMissing, IndexMismatch)  # callers can catch both at once


# --- distance ---------------------------------------------------------------------------


def test_cosine_distance_converts_back_to_similarity(client):
    assert to_similarity(0.0) == 1.0
    assert to_similarity(1.0) == 0.0
    assert to_similarity(0.25) == pytest.approx(0.75)
    collection = make_collection(client, "geometry")
    collection.add(
        ids=["x", "y"],
        embeddings=[[1.0] + [0.0] * (EMBEDDING_DIM - 1), [0.0, 1.0] + [0.0] * (EMBEDDING_DIM - 2)],
    )
    found = collection.query(
        query_embeddings=[[1.0] + [0.0] * (EMBEDDING_DIM - 1)], n_results=2, include=["distances"]
    )
    assert [round(to_similarity(d), 6) for d in found["distances"][0]] == [1.0, 0.0]


def test_space_of_reads_the_distance_space(client):
    assert space_of(make_collection(client, "cos-space", space="cosine")) == "cosine"
    assert space_of(make_collection(client, "l2-space", space="l2")) == "l2"


# --- assert_model_match -----------------------------------------------------------------


def test_a_correctly_built_collection_matches(client):
    assert_model_match(make_collection(client), SETTINGS)


def test_the_wrong_embedding_model_is_refused(client):
    collection = make_collection(client, model="some/other-model")
    with pytest.raises(IndexMismatch, match="some/other-model") as caught:
        assert_model_match(collection, SETTINGS)
    assert "make embed" in str(caught.value) and MODEL in str(caught.value)


def test_the_wrong_dimension_is_refused(client):
    with pytest.raises(IndexMismatch, match="dimension 768"):
        assert_model_match(make_collection(client, dim=768), SETTINGS)


def test_a_non_cosine_index_is_refused_because_similarity_would_be_wrong(client):
    with pytest.raises(IndexMismatch, match="distance space 'l2'"):
        assert_model_match(make_collection(client, space="l2"), SETTINGS)


def test_a_collection_with_no_metadata_is_refused(client):
    collection = client.create_collection("bare", embedding_function=None)
    with pytest.raises(IndexMismatch, match="embedding model None"):
        assert_model_match(collection, SETTINGS)


def test_every_problem_is_reported_together(client):
    collection = make_collection(client, model="x/y", dim=10, space="l2")
    with pytest.raises(IndexMismatch) as caught:
        assert_model_match(collection, SETTINGS)
    message = str(caught.value)
    assert "x/y" in message and "dimension 10" in message and "'l2'" in message


def test_the_check_follows_the_configured_model_name(client):
    collection = make_collection(client, model="some/other-model")
    assert_model_match(collection, Settings(_env_file=None, embed_model="some/other-model"))


# --- assert_config_match ----------------------------------------------------------------


def test_the_chunk_config_hash_must_match(client):
    collection = make_collection(client, cfg_hash="abc123")
    assert_config_match(collection, "abc123")
    with pytest.raises(IndexMismatch, match="make ingest") as caught:
        assert_config_match(collection, "def456")
    assert "abc123" in str(caught.value) and "def456" in str(caught.value)


def test_a_collection_without_a_recorded_hash_does_not_match(client):
    with pytest.raises(IndexMismatch):
        assert_config_match(make_collection(client, cfg_hash=None), "abc123")

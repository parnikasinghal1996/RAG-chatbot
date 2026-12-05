"""Phase 8: the file-based index (``common/vectorstore.py``) searches exactly as Chroma does.

The retriever was written against Chroma's collection. ``ArrayCollection`` replaces it in the
serving path, so these tests put the two side by side: the same vectors, texts and metadata in a
real Chroma collection and in an ``ArrayCollection``, the same queries and the same ``where``
filters the retriever sends, and the answers must agree: ids, order, texts, metadata, distances."""

from __future__ import annotations

import json

import numpy as np
import pytest

from common.chroma import EMBEDDING_DIM, assert_model_match, get_client, get_collection, space_of
from common.errors import IndexMismatch, IndexMissing
from common.vectorstore import ArrayCollection, index_files, write_index
from config.settings import PROJECT_ROOT, Settings

SOURCES = ["s1", "s2", "s3", "s4", "s5"]
META = {"embedding_model": "sentence-transformers/all-MiniLM-L6-v2", "dim": EMBEDDING_DIM}


def unit(rows: np.ndarray) -> np.ndarray:
    return (rows / np.linalg.norm(rows, axis=1, keepdims=True)).astype(np.float32)


def make_data(count: int = 60, seed: int = 7):
    generator = np.random.default_rng(seed)
    vectors = unit(generator.normal(size=(count, EMBEDDING_DIM)))
    ids = [f"{SOURCES[i % 5]}:{'fact' if i % 3 == 0 else 'section'}:{i:03d}" for i in range(count)]
    documents = [f"text of chunk {i} on page {SOURCES[i % 5]}" for i in range(count)]
    metadatas = [
        {
            "source_id": SOURCES[i % 5],
            "kind": "fact" if i % 3 == 0 else "section",
            "fact_key": ["a", "b", "c"][(i // 3) % 3] if i % 3 == 0 else "",
            "section": f"Section {i % 7}",
            "token_count": 20 + i,
        }
        for i in range(count)
    ]
    return ids, documents, metadatas, vectors


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    """A real Chroma collection and an ArrayCollection holding the same data."""
    ids, documents, metadatas, vectors = make_data()
    client = get_client(tmp_path_factory.mktemp("chroma"))
    real = client.create_collection(
        "parity",
        configuration={"hnsw": {"space": "cosine"}},
        metadata=META,
        embedding_function=None,
    )
    real.add(ids=ids, documents=documents, embeddings=vectors.tolist(), metadatas=metadatas)
    ours = ArrayCollection("parity", ids, documents, metadatas, vectors, META)
    return real, ours, vectors


WHERES = [
    None,
    {"source_id": "s2"},
    {"source_id": {"$eq": "s2"}},
    {"kind": "fact"},
    {"$and": [{"kind": "fact"}, {"fact_key": {"$in": ["a", "c"]}}]},
    {"$and": [{"kind": "fact"}, {"fact_key": {"$in": ["a"]}}, {"source_id": "s4"}]},
    {"$or": [{"source_id": "s1"}, {"source_id": "s4"}]},
    {"$and": [{"$or": [{"source_id": "s1"}, {"source_id": "s2"}]}, {"kind": "section"}]},
    {"source_id": "nothing-has-this-page"},
]


@pytest.mark.parametrize("where", WHERES, ids=[json.dumps(w)[:60] for w in WHERES])
@pytest.mark.parametrize("n_results", [1, 4, 8, 100])
def test_a_search_gives_what_chroma_gives(pair, where, n_results):
    real, ours, vectors = pair
    generator = np.random.default_rng(11)
    queries = unit(generator.normal(size=(6, EMBEDDING_DIM)))
    for query in [*queries, vectors[0], vectors[17]]:
        asked = dict(
            query_embeddings=[query.tolist()],
            n_results=n_results,
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        want, got = real.query(**asked), ours.query(**asked)
        assert got["ids"] == want["ids"]
        assert got["documents"] == want["documents"] and got["metadatas"] == want["metadatas"]
        assert np.allclose(got["distances"], want["distances"], atol=1e-5)


def test_a_query_that_is_not_unit_length_is_read_as_its_direction(pair):
    real, ours, vectors = pair
    stretched = (vectors[5] * 9.5).tolist()
    want = real.query(query_embeddings=[stretched], n_results=4, include=["distances"])
    got = ours.query(query_embeddings=[stretched], n_results=4, include=["distances"])
    assert got["ids"] == want["ids"] and np.allclose(got["distances"], want["distances"], atol=1e-5)


def test_several_queries_in_one_call_give_one_answer_each(pair):
    _, ours, vectors = pair
    answer = ours.query(query_embeddings=[vectors[0].tolist(), vectors[1].tolist()], n_results=2)
    assert len(answer["ids"]) == 2 and answer["ids"][0][0].endswith(":000")
    assert answer["ids"][1][0].endswith(":001") and answer["distances"][0][0] < 1e-5


def test_only_what_is_asked_for_comes_back(pair):
    _, ours, vectors = pair
    answer = ours.query(query_embeddings=[vectors[3].tolist()], n_results=3, include=["distances"])
    assert answer["documents"] is None and answer["metadatas"] is None and answer["distances"]
    assert len(answer["ids"][0]) == 3


def test_a_tie_goes_to_the_chunk_that_comes_first():
    # enough equal vectors that a sort which is not stable would reorder them
    vector = unit(np.ones((1, EMBEDDING_DIM)))[0]
    ids = [f"chunk-{n:03d}" for n in range(200)]
    ours = ArrayCollection("t", ids, ["x"] * 200, [{}] * 200, np.stack([vector] * 200), META)
    assert ours.query(query_embeddings=[vector.tolist()], n_results=200)["ids"][0] == ids
    assert ours.query(query_embeddings=[vector.tolist()], n_results=5)["ids"][0] == ids[:5]


def test_equal_scores_among_many_different_ones_are_always_in_index_order():
    # ten distinct vectors, a thousand rows: a sort that is not stable reorders such groups
    generator = np.random.default_rng(1)
    base = unit(generator.normal(size=(10, EMBEDDING_DIM)))
    vectors = base[generator.integers(0, 10, size=1000)]
    ids = [f"chunk-{n:04d}" for n in range(1000)]
    ours = ArrayCollection("t", ids, ["x"] * 1000, [{}] * 1000, vectors, META)
    query = base[3]
    similarity = vectors @ query
    expected = sorted(range(1000), key=lambda row: (-float(similarity[row]), row))
    got = ours.query(query_embeddings=[query.tolist()], n_results=1000)["ids"][0]
    assert got == [ids[row] for row in expected]


def test_it_looks_like_chroma_to_the_checks_the_retriever_makes(pair):
    real, ours, _ = pair
    assert ours.count() == real.count() == 60
    assert ours.metadata == dict(real.metadata) and ours.name == real.name == "parity"
    assert space_of(ours) == space_of(real) == "cosine"
    assert_model_match(ours, Settings(_env_file=None))


def test_the_checks_refuse_an_index_for_another_model_or_size():
    ids, documents, metadatas, vectors = make_data(4)
    other = ArrayCollection(
        "x", ids, documents, metadatas, vectors, {**META, "embedding_model": "z"}
    )
    with pytest.raises(IndexMismatch, match="embedding model"):
        assert_model_match(other, Settings(_env_file=None))
    odd = ArrayCollection("x", ids, documents, metadatas, vectors, {**META, "dim": 99})
    with pytest.raises(IndexMismatch, match="dimension"):
        assert_model_match(odd, Settings(_env_file=None))


def test_get_returns_chunks_by_id_and_by_filter_in_index_order(pair):
    real, ours, _ = pair
    by_where = ours.get(where={"$and": [{"kind": "fact"}, {"source_id": "s1"}]})
    assert (
        by_where["ids"] == real.get(where={"$and": [{"kind": "fact"}, {"source_id": "s1"}]})["ids"]
    )
    assert ours.get(ids=["s2:section:001"], include=["documents"])["documents"] == [
        "text of chunk 1 on page s2"
    ]
    assert ours.get(ids=["no-such-id"])["ids"] == []
    assert ours.get(include=["embeddings"])["embeddings"].shape == (60, EMBEDDING_DIM)


@pytest.mark.parametrize(
    "where",
    [
        {"a": 1, "b": 2},  # two keys
        {"$and": []},
        {"$not": [{"a": 1}]},
        {"x": {"$gt": 1}},
        {"x": {"$ne": 1}},
        {"x": {"$in": [1], "$eq": 1}},
    ],
)
def test_a_filter_that_is_not_understood_is_refused_not_ignored(pair, where):
    _, ours, vectors = pair
    with pytest.raises(ValueError):
        ours.query(query_embeddings=[vectors[0].tolist()], n_results=3, where=where)


# --- the files ---------------------------------------------------------------------------------


def files_for(count: int = 12):
    ids, documents, metadatas, vectors = make_data(count)
    return index_files("demo", ids, documents, metadatas, vectors, META), (ids, vectors)


def test_the_files_read_back_as_they_were_written(tmp_path):
    files, (ids, vectors) = files_for()
    write_index(tmp_path / "index", files)
    loaded = ArrayCollection.load(tmp_path / "index")
    assert loaded.count() == 12 and loaded.name == "demo" and loaded.metadata == META
    answer = loaded.query(query_embeddings=[vectors[4].tolist()], n_results=1)
    assert answer["ids"][0] == [sorted(ids)[sorted(ids).index(ids[4])]]


def test_the_same_data_always_gives_the_same_bytes_whatever_the_order(tmp_path):
    ids, documents, metadatas, vectors = make_data(12)
    first = index_files("demo", ids, documents, metadatas, vectors, META)
    shuffled = list(np.random.default_rng(3).permutation(12))
    second = index_files(
        "demo",
        [ids[i] for i in shuffled],
        [documents[i] for i in shuffled],
        [metadatas[i] for i in shuffled],
        vectors[shuffled],
        META,
    )
    assert first == second


def test_no_index_is_missing_and_says_what_to_run(tmp_path):
    with pytest.raises(IndexMissing, match="make export"):
        ArrayCollection.load(tmp_path / "nowhere")
    (tmp_path / "empty").mkdir()
    with pytest.raises(IndexMissing, match="make export"):
        ArrayCollection.load(tmp_path / "empty")


def damaged(tmp_path, change):
    files, _ = files_for()
    write_index(tmp_path / "index", files)
    change(tmp_path / "index")
    return tmp_path / "index"


def test_a_damaged_file_is_refused(tmp_path):
    def flip(folder):
        data = bytearray((folder / "vectors.npy").read_bytes())
        data[-1] ^= 0xFF
        (folder / "vectors.npy").write_bytes(bytes(data))

    with pytest.raises(IndexMismatch, match="damaged"):
        ArrayCollection.load(damaged(tmp_path, flip))


def test_an_edited_text_is_refused(tmp_path):
    def edit(folder):
        text = (folder / "chunks.json").read_text(encoding="utf-8")
        (folder / "chunks.json").write_text(text.replace("text of chunk", "TEXT OF CHUNK", 1))

    with pytest.raises(IndexMismatch, match="damaged"):
        ArrayCollection.load(damaged(tmp_path, edit))


def test_a_missing_file_is_refused(tmp_path):
    with pytest.raises(IndexMismatch, match="missing"):
        ArrayCollection.load(damaged(tmp_path, lambda folder: (folder / "chunks.json").unlink()))


def test_an_index_that_is_not_json_or_another_format_is_refused(tmp_path):
    with pytest.raises(IndexMismatch, match="cannot be read"):
        ArrayCollection.load(
            damaged(tmp_path, lambda folder: (folder / "index.json").write_text("{not json"))
        )

    def other_format(folder):
        info = json.loads((folder / "index.json").read_text(encoding="utf-8"))
        info["format"] = 99
        (folder / "index.json").write_text(json.dumps(info), encoding="utf-8")

    with pytest.raises(IndexMismatch, match="format"):
        ArrayCollection.load(damaged(tmp_path / "second", other_format))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("dim", "expected"),
        ("norm", "unit length"),
        ("duplicate", "twice"),
        ("length", "same length"),
    ],
)
def test_data_that_could_not_be_searched_is_refused(change, message):
    ids, documents, metadatas, vectors = make_data(6)
    if change == "dim":
        vectors = vectors[:, :100]
    elif change == "norm":
        vectors = vectors * 2
    elif change == "duplicate":
        ids = [ids[0]] + ids[:-1]
    else:
        documents = documents[:-1]
    with pytest.raises(IndexMismatch, match=message):
        ArrayCollection("x", ids, documents, metadatas, vectors, META)


# --- against the real index ------------------------------------------------------------------


def test_the_committed_serving_index_answers_as_the_chroma_index_does():
    settings = Settings(_env_file=None)
    if not (settings.chroma_path / "chroma.sqlite3").exists():
        pytest.skip("no Chroma index here: make ingest")
    real = get_collection(get_client(settings.chroma_path), settings.collection)
    ours = ArrayCollection.load(PROJECT_ROOT / "serving" / "index")
    stored = real.get(include=["embeddings"])
    assert ours.count() == real.count() == len(stored["ids"])
    for where in (None, {"source_id": "hdfc-mid-cap"}, {"kind": "fact"}):
        for query in np.asarray(stored["embeddings"])[::7]:
            asked = dict(query_embeddings=[query.tolist()], n_results=4, where=where)
            assert ours.query(**asked)["ids"] == real.query(**asked)["ids"]

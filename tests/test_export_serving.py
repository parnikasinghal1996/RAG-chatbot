"""Phase 8: the export of the Chroma index to the serving files (scripts/export_serving.py).

What matters is that the committed ``serving/index`` is always what the Chroma index gives (so a
changed chunk that is not exported again fails here, while a rebuild alone, with its new build time
and the last-bit differences between machines' float math, does not), that the export refuses an
index that does not match the model or the chunk configuration, and that ``--check`` writes
nothing."""

from __future__ import annotations

import importlib.util
import json
import sys

import numpy as np
import pytest

from common.vectorstore import ArrayCollection, index_files, write_index
from config.settings import PROJECT_ROOT, Settings

_spec = importlib.util.spec_from_file_location(
    "export_serving_script", PROJECT_ROOT / "scripts" / "export_serving.py"
)
script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = script
_spec.loader.exec_module(script)


@pytest.fixture
def synthetic(tiny_retriever, monkeypatch):
    """The script pointed at the synthetic index the test suite builds."""
    settings = Settings(_env_file=None, chroma_path=tiny_retriever.settings.chroma_path)
    monkeypatch.setattr(script, "get_settings", lambda: settings)
    return settings


def test_the_export_is_the_chroma_index_row_for_row(synthetic, tmp_path):
    assert script.main(["--out", str(tmp_path / "index")]) == 0
    exported = ArrayCollection.load(tmp_path / "index")
    from common.chroma import get_client, get_collection

    real = get_collection(get_client(synthetic.chroma_path), synthetic.collection)
    stored = real.get(include=["embeddings", "documents", "metadatas"])
    assert exported.count() == real.count()
    assert exported.metadata == dict(real.metadata)
    by_id = dict(zip(stored["ids"], range(len(stored["ids"])), strict=True))
    got = exported.get(include=["embeddings", "documents", "metadatas"])
    for row, chunk_id in enumerate(got["ids"]):
        source = by_id[chunk_id]
        assert got["documents"][row] == stored["documents"][source]
        assert got["metadatas"][row] == stored["metadatas"][source]
        assert np.array_equal(got["embeddings"][row], np.asarray(stored["embeddings"][source]))
    assert got["ids"] == sorted(got["ids"])  # in a fixed order


def test_the_same_index_gives_the_same_files_and_check_agrees(synthetic, tmp_path, capsys):
    out = tmp_path / "index"
    assert script.main(["--out", str(out)]) == 0
    first = {path.name: path.read_bytes() for path in out.iterdir()}
    assert script.main(["--out", str(out)]) == 0
    assert {path.name: path.read_bytes() for path in out.iterdir()} == first
    capsys.readouterr()
    assert script.main(["--check", "--out", str(out)]) == 0
    assert "is current" in capsys.readouterr().out


def test_check_names_what_differs_and_writes_nothing(synthetic, tmp_path, capsys):
    out = tmp_path / "index"
    script.main(["--out", str(out)])
    (out / "chunks.json").write_text("{}", encoding="utf-8")
    (out / "vectors.npy").unlink()
    before = {path.name: path.read_bytes() for path in out.iterdir()}
    assert script.main(["--check", "--out", str(out)]) == 1
    err = capsys.readouterr().err
    assert "chunks.json" in err and "vectors.npy" in err and "make export" in err
    assert {path.name: path.read_bytes() for path in out.iterdir()} == before


def test_check_on_a_folder_that_is_not_there_fails(synthetic, tmp_path):
    assert script.main(["--check", "--out", str(tmp_path / "never-exported")]) == 1


def committed_like(synthetic, folder, *, drift=0.0, metadata=None):
    """The files an earlier export of this index left, optionally from a machine whose vectors
    differ by ``drift`` in one place, or with other metadata (an earlier build time, a different
    configuration)."""
    from common.chroma import get_client, get_collection

    real = get_collection(get_client(synthetic.chroma_path), synthetic.collection)
    stored = real.get(include=["embeddings", "documents", "metadatas"])
    vectors = np.array(stored["embeddings"], dtype=np.float32)
    vectors[0, 0] += drift
    files = index_files(
        real.name,
        stored["ids"],
        stored["documents"],
        stored["metadatas"],
        vectors,
        {**dict(real.metadata), **(metadata or {})},
    )
    write_index(folder, files)
    return vectors


def test_a_rebuild_alone_is_not_stale_whatever_time_it_was_built(synthetic, tmp_path):
    committed_like(
        synthetic, tmp_path / "index", metadata={"built_at": "2020-01-01T00:00:00+00:00"}
    )
    assert script.main(["--check", "--out", str(tmp_path / "index")]) == 0


def test_vectors_that_differ_in_the_last_bit_are_current_and_the_hashes_are_not_compared(
    synthetic, tmp_path
):
    # another machine's math library: the file, and so the hash in index.json, differ; the index
    # does not
    ours = committed_like(synthetic, tmp_path / "index", drift=1e-7)
    assert (tmp_path / "index" / "vectors.npy").read_bytes() != script.build_files()["vectors.npy"]
    assert abs(float(ours[0, 0]) - float(np.load(tmp_path / "index" / "vectors.npy")[0, 0])) < 1e-6
    assert script.main(["--check", "--out", str(tmp_path / "index")]) == 0


def test_vectors_that_differ_by_more_than_rounding_are_stale(synthetic, tmp_path, capsys):
    committed_like(synthetic, tmp_path / "index", drift=1e-3)
    assert script.main(["--check", "--out", str(tmp_path / "index")]) == 1
    err = capsys.readouterr().err
    assert "vectors.npy" in err and "index.json" not in err and "chunks.json" not in err


def test_a_changed_text_is_stale(synthetic, tmp_path, capsys):
    committed_like(synthetic, tmp_path / "index")
    path = tmp_path / "index" / "chunks.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["documents"][0] += " (edited)"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert script.main(["--check", "--out", str(tmp_path / "index")]) == 1
    assert "chunks.json" in capsys.readouterr().err


def test_another_chunk_configuration_or_model_is_stale(synthetic, tmp_path, capsys):
    for key, value in (("chunk_cfg_hash", "another"), ("embedding_model", "some/other-model")):
        out = tmp_path / key
        committed_like(synthetic, out, metadata={key: value})
        assert script.main(["--check", "--out", str(out)]) == 1, key
        assert "index.json" in capsys.readouterr().err


def test_vectors_with_a_row_missing_or_unreadable_files_are_stale(synthetic, tmp_path, capsys):
    out = tmp_path / "short"
    vectors = committed_like(synthetic, out)
    np.save(out / "vectors.npy", vectors[:-1])
    assert script.main(["--check", "--out", str(out)]) == 1
    assert "vectors.npy" in capsys.readouterr().err
    broken = tmp_path / "broken"
    committed_like(synthetic, broken)
    (broken / "vectors.npy").write_bytes(b"not a numpy file")
    (broken / "index.json").write_bytes(b"not json")
    assert script.main(["--check", "--out", str(broken)]) == 1
    err = capsys.readouterr().err
    assert "vectors.npy" in err and "index.json" in err


def test_vectors_kept_in_another_precision_are_stale(synthetic, tmp_path, capsys):
    out = tmp_path / "index"
    vectors = committed_like(synthetic, out)
    np.save(
        out / "vectors.npy", vectors.astype(np.float64)
    )  # the same numbers, not the same file kind
    assert script.main(["--check", "--out", str(out)]) == 1
    assert "vectors.npy" in capsys.readouterr().err


def test_an_index_for_another_model_is_not_exported(synthetic, monkeypatch, tmp_path, capsys):
    other = synthetic.model_copy(update={"embed_model": "some/other-model"})
    monkeypatch.setattr(script, "get_settings", lambda: other)
    assert script.main(["--out", str(tmp_path / "index")]) == 1
    assert "embedding model" in capsys.readouterr().err
    assert not (tmp_path / "index").exists()


def test_an_index_built_from_another_chunk_configuration_is_not_exported(
    synthetic, monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(script, "config_hash", lambda aliases: "not-the-hash-it-was-built-with")
    assert script.main(["--out", str(tmp_path / "index")]) == 1
    assert "config hash" in capsys.readouterr().err
    assert not (tmp_path / "index").exists()


def test_no_chroma_index_is_an_error_not_a_traceback(monkeypatch, tmp_path, capsys):
    settings = Settings(_env_file=None, chroma_path=tmp_path / "no-chroma")
    monkeypatch.setattr(script, "get_settings", lambda: settings)
    assert script.main(["--out", str(tmp_path / "index")]) == 1
    assert capsys.readouterr().err.startswith("error: ")


def test_the_committed_serving_index_is_what_the_chroma_index_gives():
    settings = Settings(_env_file=None)
    if not (settings.chroma_path / "chroma.sqlite3").exists():
        pytest.skip("no Chroma index here: make ingest")
    assert (
        script.main(["--check"]) == 0
    )  # if not: chunks, aliases or the model changed; `make export`

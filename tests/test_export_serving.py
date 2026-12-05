"""Phase 8: the export of the Chroma index to the serving files (scripts/export_serving.py).

What matters is that the committed ``serving/index`` is always exactly what the Chroma index gives
(so a rebuilt index that is not exported again fails here), that the export refuses an index that
does not match the model or the chunk configuration, and that ``--check`` writes nothing."""

from __future__ import annotations

import importlib.util
import sys

import numpy as np
import pytest

from common.vectorstore import ArrayCollection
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
    assert script.main(["--check"]) == 0  # if not: the index was rebuilt; run `make export`

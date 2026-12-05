"""Builders for retrieval tests: a fake embedding model, a fake Chroma collection whose distances
the test chooses, and chunk constructors. Values are synthetic; nothing here is real fund data."""

from __future__ import annotations

from typing import Any

import numpy as np

from common.models import Chunk, ChunkMeta
from config.aliases import load_aliases
from config.settings import Settings
from ingest.chunk import config_hash
from ingest.sources import SOURCES

SETTINGS = Settings(_env_file=None)
LARGE, FLEXI, ELSS, MID, AMC = (
    "hdfc-large-cap",
    "hdfc-flexi-cap",
    "hdfc-elss",
    "hdfc-mid-cap",
    "hdfc-amc",
)


class FakeModel:
    """Returns the same unit vector for everything, and remembers what it was asked to embed."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def encode(self, texts: list[str], **_: Any) -> np.ndarray:
        self.seen.extend(texts)
        vectors = np.zeros((len(texts), 384), dtype=np.float32)
        vectors[:, 0] = 1.0
        return vectors


def _matches(meta: dict, where: dict | None) -> bool:
    """The subset of Chroma's ``where`` language the retriever uses."""
    if not where:
        return True
    ((op, arg),) = where.items()
    if op == "$and":
        return all(_matches(meta, clause) for clause in arg)
    if isinstance(arg, dict):
        ((comparison, value),) = arg.items()
        assert comparison == "$in", f"the fake does not support {comparison}"
        return meta.get(op) in value
    return meta.get(op) == arg


def good_metadata() -> dict[str, Any]:
    return {
        "embedding_model": SETTINGS.embed_model,
        "dim": 384,
        "chunk_cfg_hash": config_hash(load_aliases()),
    }


class FakeCollection:
    """Chroma's ``query`` over a list of ``(chunk, distance)`` rows, nearest first."""

    name = "fake_collection"
    configuration = {"hnsw": {"space": "cosine"}}  # noqa: RUF012

    def __init__(self, rows: list[tuple[Chunk, float]], metadata: dict | None = None) -> None:
        self.rows = rows
        self.metadata = good_metadata() if metadata is None else metadata
        self.calls: list[dict[str, Any]] = []

    def count(self) -> int:
        return len(self.rows)

    def query(self, *, query_embeddings, n_results, where=None, include=None) -> dict:
        self.calls.append({"n_results": n_results, "where": where, "include": include})
        rows = [row for row in self.rows if _matches(row[0].metadata.model_dump(), where)]
        rows = sorted(rows, key=lambda row: row[1])[:n_results]
        return {
            "ids": [[chunk.chunk_id for chunk, _ in rows]],
            "documents": [[chunk.text for chunk, _ in rows]],
            "metadatas": [[chunk.metadata.model_dump() for chunk, _ in rows]],
            "distances": [[distance for _, distance in rows]],
        }


def _meta(source_id: str, kind: str, section: str, fact_key: str = "") -> ChunkMeta:
    return ChunkMeta(
        source_id=source_id,
        source_url=f"https://example.test/{source_id}",
        scheme_name=SOURCES[source_id].display_name,
        page_type=SOURCES[source_id].page_type,
        category="",
        kind=kind,
        section=section,
        fact_key=fact_key,
        fact_value="a value" if fact_key else "",
        scraped_at="2026-12-05",
        token_count=12,
    )


def fact(source_id: str, key: str) -> Chunk:
    return Chunk(
        chunk_id=f"{source_id}:fact:{key}",
        text=f"{key} of {source_id}",
        metadata=_meta(source_id, "fact", key, key),
    )


def section(source_id: str, title: str, n: int = 0) -> Chunk:
    return Chunk(
        chunk_id=f"{source_id}:section:{title.lower().replace(' ', '-')}:{n}",
        text=f"{title} on {source_id}",
        metadata=_meta(source_id, "section", title),
    )


def glossary(source_id: str, term: str) -> Chunk:
    return section(source_id, f"Understand terms: {term}")

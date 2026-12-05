"""Phase 3: ChromaDB helpers shared by the index builder (Phase 3) and the retriever (Phase 4).

Three guarantees live here:
- Telemetry is off, and no network is used.
- Collections are opened *without* an embedding function, so Chroma's built-in embedder (which
  would download its own model) can never be used by accident: queries must pass vectors.
- ``assert_model_match`` and ``assert_config_match`` refuse an index that was not built the way
  queries assume, instead of silently returning wrong similarities.

``chromadb`` is imported only where it is used (``get_client``, ``get_collection``), so the checks
and constants here can be used by the serving path, which has no Chroma installed (Phase 8).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from common.errors import IndexMismatch, IndexMissing
from config.settings import Settings

EMBEDDING_DIM = 384  # all-MiniLM-L6-v2
DISTANCE_SPACE = "cosine"  # similarity = 1 - distance
STAGING_SUFFIX = "__staging"  # a rebuild is assembled here, then swapped in


def get_client(path: Path | str) -> Any:
    """A persistent client at ``path`` with anonymised telemetry switched off."""
    import chromadb
    from chromadb.config import Settings as ChromaSettings

    return chromadb.PersistentClient(
        path=str(path), settings=ChromaSettings(anonymized_telemetry=False)
    )


def collection_names(client: Any) -> list[str]:
    return [collection.name for collection in client.list_collections()]


def get_collection(client: Any, name: str) -> Any:
    """Open an existing collection, with no embedding function (queries must pass vectors)."""
    from chromadb.errors import NotFoundError

    try:
        return client.get_collection(name, embedding_function=None)
    except NotFoundError as exc:
        raise IndexMissing(f"collection {name!r} does not exist; run `make embed`") from exc


def to_similarity(distance: float) -> float:
    """Cosine distance as Chroma reports it, back to cosine similarity."""
    return 1.0 - distance


def space_of(collection: Any) -> str | None:
    """The distance space the collection was created with (None if it cannot be read)."""
    hnsw = (getattr(collection, "configuration", None) or {}).get("hnsw") or {}
    return hnsw.get("space")


def assert_model_match(collection: Any, settings: Settings) -> None:
    """Raise ``IndexMismatch`` unless queries can safely be embedded for this index.

    The index must record the configured embedding model and the expected dimension, and use
    cosine distance (``similarity = 1 - distance`` is only true there).
    """
    metadata = collection.metadata or {}
    problems: list[str] = []
    if metadata.get("embedding_model") != settings.embed_model:
        problems.append(
            f"it was built with embedding model {metadata.get('embedding_model')!r} but "
            f"EMBED_MODEL is {settings.embed_model!r}"
        )
    if metadata.get("dim") != EMBEDDING_DIM:
        problems.append(f"it records dimension {metadata.get('dim')!r}, expected {EMBEDDING_DIM}")
    if space_of(collection) != DISTANCE_SPACE:
        problems.append(f"it uses distance space {space_of(collection)!r}, expected 'cosine'")
    if problems:
        raise IndexMismatch(
            f"index {collection.name!r} cannot be used: {'; '.join(problems)}. "
            "Run `make embed` to rebuild it."
        )


def assert_config_match(collection: Any, expected_hash: str) -> None:
    """Raise ``IndexMismatch`` if the index was built from differently configured chunks."""
    built_with = (collection.metadata or {}).get("chunk_cfg_hash")
    if built_with != expected_hash:
        raise IndexMismatch(
            f"index {collection.name!r} was built from chunks with config hash {built_with!r}, "
            f"but the current chunk config hash is {expected_hash!r}. "
            "Run `make ingest` to rebuild the chunks and the index."
        )

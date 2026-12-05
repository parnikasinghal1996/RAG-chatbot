"""Phase 8: the vector index as plain files, for the serving path (no Chroma).

The index is 105 vectors of 384 numbers. ``ArrayCollection`` holds them in memory and answers the
part of Chroma's collection API that ``rag.retrieve`` uses (``query``, ``count``, ``get``,
``metadata``, ``configuration``, ``name``) by exact cosine search, so the retriever runs unchanged
on either. It is read-only; ``scripts/export_serving.py`` writes it from the Chroma index, which
stays the one place the index is built and verified.

On disk (``serving/index``): ``vectors.npy`` (float32, one unit vector per row), ``chunks.json``
(ids, texts and metadata in the same row order) and ``index.json`` (the collection's metadata and
the SHA-256 of the other two files, checked on every load). Nothing here is pickled.

``where`` supports what the retriever sends and no more: a field equal to a value, ``$eq``,
``$in``, ``$and`` and ``$or``. Anything else raises, rather than being ignored: a filter that is
silently dropped would search the wrong pages.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from common.chroma import DISTANCE_SPACE, EMBEDDING_DIM
from common.errors import IndexMismatch, IndexMissing

FORMAT = 1
VECTORS = "vectors.npy"
CHUNKS = "chunks.json"
INFO = "index.json"
UNIT_TOLERANCE = 1e-4
DEFAULT_INCLUDE = ("metadatas", "documents", "distances")


# --- the filter ----------------------------------------------------------------------------


def _matches(meta: Mapping[str, Any], where: Mapping[str, Any]) -> bool:
    """Whether a chunk's metadata satisfies a Chroma-style ``where``."""
    if len(where) != 1:
        raise ValueError(f"a where clause has exactly one key, not {sorted(where)}")
    key, condition = next(iter(where.items()))
    if key in ("$and", "$or"):
        if not isinstance(condition, Sequence) or not condition:
            raise ValueError(f"{key} needs a list of conditions")
        results = (_matches(meta, part) for part in condition)
        return all(results) if key == "$and" else any(results)
    if key.startswith("$"):
        raise ValueError(f"unsupported where operator {key!r}")
    if not isinstance(condition, Mapping):
        return key in meta and meta[key] == condition  # a field equal to a value
    if len(condition) != 1:
        raise ValueError(f"a condition on {key!r} has exactly one operator")
    operator, operand = next(iter(condition.items()))
    if operator == "$eq":
        return key in meta and meta[key] == operand
    if operator == "$in":
        return key in meta and meta[key] in list(operand)
    raise ValueError(f"unsupported where operator {operator!r}")


# --- the collection --------------------------------------------------------------------------


class ArrayCollection:
    """A read-only collection over arrays, with the slice of Chroma's API the retriever calls."""

    def __init__(
        self,
        name: str,
        ids: Sequence[str],
        documents: Sequence[str],
        metadatas: Sequence[Mapping[str, Any]],
        vectors: Any,
        metadata: Mapping[str, Any],
    ) -> None:
        vectors = np.asarray(vectors, dtype=np.float32)
        count = len(ids)
        if vectors.ndim != 2 or vectors.shape != (count, EMBEDDING_DIM):
            raise IndexMismatch(
                f"the vectors are {vectors.shape}, expected ({count}, {EMBEDDING_DIM})"
            )
        if not (len(documents) == len(metadatas) == count):
            raise IndexMismatch("ids, texts and metadata are not the same length")
        if len(set(ids)) != count:
            raise IndexMismatch("the index holds a chunk id twice")
        if count and np.abs(np.linalg.norm(vectors, axis=1) - 1).max() > UNIT_TOLERANCE:
            raise IndexMismatch("the vectors are not unit length, so a dot product is not a cosine")
        self.name = name
        self._ids = list(ids)
        self._documents = list(documents)
        self._metadatas = [dict(meta) for meta in metadatas]
        self._vectors = vectors
        self._metadata = dict(metadata)

    # what Chroma's collection exposes, as far as the retriever and its checks look
    @property
    def metadata(self) -> dict[str, Any]:
        return dict(self._metadata)

    @property
    def configuration(self) -> dict[str, Any]:
        return {"hnsw": {"space": DISTANCE_SPACE}}  # every vector is unit length: cosine

    def count(self) -> int:
        return len(self._ids)

    def _rows(self, where: Mapping[str, Any] | None) -> Any:
        if where is None:
            return np.arange(len(self._ids))
        keep = [i for i, meta in enumerate(self._metadatas) if _matches(meta, where)]
        return np.array(keep, dtype=np.int64)

    def query(
        self,
        query_embeddings: Sequence[Sequence[float]],
        n_results: int = 10,
        where: Mapping[str, Any] | None = None,
        include: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """The ``n_results`` nearest chunks to each query that satisfy ``where``, nearest first.

        Distances are cosine distances (``1 - cosine``), as Chroma reports them. A tie goes to
        the chunk that comes first in the index.
        """
        wanted = set(include if include is not None else DEFAULT_INCLUDE)
        rows = self._rows(where)
        found: dict[str, list[Any]] = {"ids": [], "documents": [], "metadatas": [], "distances": []}
        embeddings: list[Any] = []
        for query in query_embeddings:
            vector = np.asarray(query, dtype=np.float32)
            vector = vector / max(float(np.linalg.norm(vector)), 1e-12)
            similarity = self._vectors[rows] @ vector
            best = np.argsort(-similarity, kind="stable")[: max(0, n_results)]
            picked = rows[best]
            found["ids"].append([self._ids[i] for i in picked])
            found["documents"].append([self._documents[i] for i in picked])
            found["metadatas"].append([dict(self._metadatas[i]) for i in picked])
            found["distances"].append([float(1.0 - similarity[i]) for i in best])
            embeddings.append(self._vectors[picked])
        return {
            "ids": found["ids"],
            "documents": found["documents"] if "documents" in wanted else None,
            "metadatas": found["metadatas"] if "metadatas" in wanted else None,
            "distances": found["distances"] if "distances" in wanted else None,
            "embeddings": embeddings if "embeddings" in wanted else None,
        }

    def get(
        self,
        ids: Sequence[str] | None = None,
        where: Mapping[str, Any] | None = None,
        include: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """The chunks with these ids and satisfying ``where``, in index order."""
        wanted = set(include if include is not None else ("metadatas", "documents"))
        rows = [i for i in self._rows(where) if ids is None or self._ids[i] in set(ids)]
        return {
            "ids": [self._ids[i] for i in rows],
            "documents": [self._documents[i] for i in rows] if "documents" in wanted else None,
            "metadatas": [dict(self._metadatas[i]) for i in rows]
            if "metadatas" in wanted
            else None,
            "embeddings": self._vectors[rows] if "embeddings" in wanted else None,
        }

    @classmethod
    def load(cls, directory: Path | str) -> ArrayCollection:
        """Read ``directory``. ``IndexMissing`` if it holds no index, ``IndexMismatch`` if the
        index is damaged, partial or not the format this code reads."""
        folder = Path(directory)
        info_path = folder / INFO
        if not info_path.is_file():
            raise IndexMissing(
                f"no serving index in {folder}; run `make export` (it writes serving/index "
                "from the Chroma index)"
            )
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
            if info.get("format") != FORMAT:
                raise IndexMismatch(f"{info_path} is format {info.get('format')!r}, not {FORMAT}")
            for name, digest in info["files"].items():
                path = folder / name
                if not path.is_file():
                    raise IndexMismatch(f"{path} is missing")
                if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    raise IndexMismatch(f"{path} is not the file {INFO} describes (damaged?)")
            chunks = json.loads((folder / CHUNKS).read_text(encoding="utf-8"))
            vectors = np.load(folder / VECTORS, allow_pickle=False)
            return cls(
                info["collection"],
                chunks["ids"],
                chunks["documents"],
                chunks["metadatas"],
                vectors,
                info["metadata"],
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if isinstance(exc, IndexMismatch):
                raise
            raise IndexMismatch(f"the serving index in {folder} cannot be read: {exc}") from exc


# --- writing it ------------------------------------------------------------------------------


def _json(data: Any) -> bytes:
    text = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return (text + "\n").encode("utf-8")


def index_files(
    name: str,
    ids: Sequence[str],
    documents: Sequence[str],
    metadatas: Sequence[Mapping[str, Any]],
    vectors: Any,
    metadata: Mapping[str, Any],
) -> dict[str, bytes]:
    """The bytes of every file of an index, rows in the order of ``ids`` sorted. The same input
    always gives the same bytes, so an index that did not change does not change the files."""
    order = sorted(range(len(ids)), key=lambda i: ids[i])
    matrix = np.asarray(vectors, dtype=np.float32)[order]
    ArrayCollection(  # refuses what could not be read back
        name,
        [ids[i] for i in order],
        [documents[i] for i in order],
        [metadatas[i] for i in order],
        matrix,
        metadata,
    )
    buffer = io.BytesIO()
    np.save(buffer, np.ascontiguousarray(matrix), allow_pickle=False)
    files = {
        VECTORS: buffer.getvalue(),
        CHUNKS: _json(
            {
                "ids": [ids[i] for i in order],
                "documents": [documents[i] for i in order],
                "metadatas": [dict(metadatas[i]) for i in order],
            }
        ),
    }
    info = {
        "format": FORMAT,
        "collection": name,
        "count": len(order),
        "dim": EMBEDDING_DIM,
        "space": DISTANCE_SPACE,
        "metadata": dict(metadata),
        "files": {file: hashlib.sha256(data).hexdigest() for file, data in files.items()},
    }
    return {**files, INFO: _json(info)}


def write_index(directory: Path | str, files: Mapping[str, bytes]) -> None:
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)

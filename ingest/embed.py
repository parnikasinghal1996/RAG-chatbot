"""Phase 3: embed every chunk and store vectors plus metadata in ChromaDB (ARCHITECTURE 5.3).

    python -m ingest.embed                # chunks.jsonl -> data/chroma, verified, report written
    python -m ingest.embed --check        # verify the existing index without rebuilding it

The embedding step is explicit: vectors are computed here with all-MiniLM-L6-v2 and handed to
Chroma, whose own embedding function is never used. Queries (Phase 4) must be embedded by the
same ``embed_texts``, with no query/passage prefix (this model uses none).

A rebuild is assembled in a staging collection, verified, and only then swapped in, so a failed
or interrupted build never replaces a good index. The index is a local build artifact (it is
git-ignored); ``data/chunks.jsonl`` is the committed source it is rebuilt from.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from common.chroma import (
    DISTANCE_SPACE,
    EMBEDDING_DIM,
    STAGING_SUFFIX,
    assert_config_match,
    assert_model_match,
    collection_names,
    get_client,
    get_collection,
    to_similarity,
)
from common.errors import GateFailed, IndexMismatch, IndexMissing
from common.models import Chunk
from common.offline import enforce_offline
from config.aliases import load_aliases
from config.settings import get_settings
from ingest.chunk import config_hash, duplicate_ids, read_chunks
from ingest.tokenizer import MAX_TOKENS

ENCODE_BATCH = 32  # texts per forward pass
ADD_BATCH = 64  # chunks per write to Chroma
VERIFY_SEED = 20261205
MIN_SELF_SIMILARITY = 0.99  # a chunk's own text must come back with at least this similarity
INDEX_REPORT_NAME = "index.json"
CHUNKS_REPORT_NAME = "chunks.json"


# --- the model ----------------------------------------------------------------------------


@lru_cache(maxsize=2)
def load_model(model_dir: str | None = None) -> Any:
    """Load all-MiniLM-L6-v2 from the local folder on the CPU (no network)."""
    enforce_offline()
    path = Path(model_dir) if model_dir else get_settings().embed_model_path
    if not (path / "modules.json").is_file():
        raise FileNotFoundError(
            f"embedding model not found in {path}. Run `make setup` "
            "(or `python scripts/fetch_model.py`); see implementation/README.md section 7 "
            "if huggingface.co is blocked."
        )
    from sentence_transformers import SentenceTransformer  # heavy import: only when needed

    model = SentenceTransformer(str(path), device="cpu")
    dim = int(model.encode("dimension probe", show_progress_bar=False).shape[0])
    if dim != EMBEDDING_DIM:
        raise IndexMismatch(f"embedding model has dimension {dim}, expected {EMBEDDING_DIM}")
    if model.max_seq_length != MAX_TOKENS:
        raise IndexMismatch(
            f"embedding model max_seq_length is {model.max_seq_length}, but the chunks are sized "
            f"for {MAX_TOKENS}"
        )
    return model


def embed_texts(texts: Sequence[str], model: Any = None) -> list[list[float]]:
    """Unit-length vectors for ``texts``. Used for chunks here and for queries in Phase 4."""
    if not texts:
        return []
    vectors = (model or load_model()).encode(
        list(texts),
        batch_size=ENCODE_BATCH,
        normalize_embeddings=True,
        show_progress_bar=False,
    )
    return [row.tolist() for row in vectors]


# --- verification -------------------------------------------------------------------------


@dataclass(frozen=True)
class VerifyResult:
    checked: int
    count: int
    min_similarity: float


def verify_index(
    collection: Any,
    chunks: Sequence[Chunk],
    *,
    model: Any = None,
    sample: int | None = None,
    seed: int = VERIFY_SEED,
) -> VerifyResult:
    """Prove the index holds the chunks and finds them.

    The count must equal the number of chunks. Each checked chunk (all of them, or ``sample``
    chosen with a fixed seed) is embedded afresh and queried; its own text must come back first
    with similarity of at least 0.99 and with its stored metadata intact. Raises ``GateFailed``.
    """
    problems: list[str] = []
    count = collection.count()
    if count != len(chunks):
        problems.append(f"the index holds {count} vectors but there are {len(chunks)} chunks")

    picked = list(chunks)
    if sample is not None and sample < len(picked):
        picked = random.Random(seed).sample(picked, sample)
    similarities: list[float] = []
    if picked and count:
        found = collection.query(
            query_embeddings=embed_texts([c.text for c in picked], model),
            n_results=1,
            include=["documents", "metadatas", "distances"],
        )
        for chunk, ids, documents, metadatas, distances in zip(
            picked,
            found["ids"],
            found["documents"],
            found["metadatas"],
            found["distances"],
            strict=True,
        ):
            similarity = to_similarity(distances[0])
            similarities.append(similarity)
            if documents[0] != chunk.text:
                problems.append(
                    f"{chunk.chunk_id}: its own text did not come back first ({ids[0]})"
                )
            elif similarity < MIN_SELF_SIMILARITY:
                problems.append(f"{chunk.chunk_id}: self-similarity {similarity:.4f} < 0.99")
            elif ids[0] == chunk.chunk_id and metadatas[0] != chunk.metadata.model_dump():
                problems.append(f"{chunk.chunk_id}: stored metadata differs from the chunk's")
    if problems:
        raise GateFailed(f"index verification failed ({len(problems)} problem(s))", problems)
    return VerifyResult(
        checked=len(picked), count=count, min_similarity=min(similarities, default=1.0)
    )


# --- building -----------------------------------------------------------------------------


@dataclass(frozen=True)
class IndexStats:
    collection: str
    count: int
    dim: int
    embedding_model: str
    chunk_cfg_hash: str
    built_at: str
    verified: VerifyResult


def _drop_if_exists(client: Any, name: str) -> None:
    if name in collection_names(client):
        client.delete_collection(name)


def build_index(
    chunks: Sequence[Chunk],
    *,
    chunk_cfg_hash: str,
    chroma_path: Path | None = None,
    collection_name: str | None = None,
    model: Any = None,
    now: datetime | None = None,
    batch_size: int = ADD_BATCH,
    verify_sample: int | None = None,
) -> IndexStats:
    """Rebuild the collection from ``chunks``: embed, add, verify, then swap it in.

    Always a full rebuild, so stale entries are impossible. The new collection is assembled under
    a staging name; the live one is replaced only after verification passes. Raises ``GateFailed``
    for empty input, repeated chunk ids, or a failed verification (the live index is untouched).
    """
    chunks = list(chunks)
    if not chunks:
        raise GateFailed("no chunks to index", ["the chunk list is empty; run `make chunk` first"])
    duplicates = duplicate_ids(chunks)
    if duplicates:
        raise GateFailed("duplicate chunk ids", [f"duplicate chunk id {i}" for i in duplicates])

    settings = get_settings()
    name = collection_name or settings.collection
    model = model or load_model()
    vectors = embed_texts([chunk.text for chunk in chunks], model)
    if any(len(vector) != EMBEDDING_DIM for vector in vectors):
        raise IndexMismatch(f"the model produced vectors that are not {EMBEDDING_DIM}-dimensional")

    built_at = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    client = get_client(chroma_path or settings.chroma_path)
    staging_name = name + STAGING_SUFFIX
    _drop_if_exists(client, staging_name)
    staging = client.create_collection(
        staging_name,
        configuration={"hnsw": {"space": DISTANCE_SPACE}},
        metadata={
            "embedding_model": settings.embed_model,
            "built_at": built_at,
            "chunk_cfg_hash": chunk_cfg_hash,
            "dim": EMBEDDING_DIM,
        },
        embedding_function=None,  # vectors are supplied; Chroma's own embedder is never used
    )
    try:
        for start in range(0, len(chunks), batch_size):
            batch = chunks[start : start + batch_size]
            staging.add(
                ids=[chunk.chunk_id for chunk in batch],
                documents=[chunk.text for chunk in batch],
                embeddings=vectors[start : start + batch_size],
                metadatas=[chunk.metadata.model_dump() for chunk in batch],
            )
        verified = verify_index(staging, chunks, model=model, sample=verify_sample)
    except BaseException:
        _drop_if_exists(client, staging_name)  # never leave a half-built index behind
        raise
    _drop_if_exists(client, name)
    staging.modify(name=name)
    return IndexStats(
        collection=name,
        count=staging.count(),
        dim=EMBEDDING_DIM,
        embedding_model=settings.embed_model,
        chunk_cfg_hash=chunk_cfg_hash,
        built_at=built_at,
        verified=verified,
    )


# --- the run ------------------------------------------------------------------------------


def _read_chunk_report(path: Path) -> dict:
    if not path.is_file():
        raise GateFailed("chunks report not found", [f"{path} is missing; run `make chunk` first"])
    report = json.loads(path.read_text(encoding="utf-8"))
    if not report.get("ok"):
        raise GateFailed(
            "the chunks report says the last chunking run failed",
            [f"{path.name} has ok=false; fix Phase 2 first"],
        )
    return report


def _load_inputs(chunks_path: Path | None, report_path: Path | None) -> tuple[list[Chunk], dict]:
    """Chunks and their report, refusing a pair that is stale or inconsistent."""
    settings = get_settings()
    report = _read_chunk_report(report_path or settings.reports_dir / CHUNKS_REPORT_NAME)
    try:
        chunks = read_chunks(chunks_path)
    except FileNotFoundError as exc:
        raise GateFailed("chunks file not found", [str(exc)]) from exc
    problems: list[str] = []
    if report["totals"]["chunks"] != len(chunks):
        problems.append(
            f"the chunks file has {len(chunks)} chunks but its report says "
            f"{report['totals']['chunks']}; run `make chunk`"
        )
    current = config_hash(load_aliases())
    if report["chunk_cfg_hash"] != current:
        problems.append(
            "the chunks were built with an older chunk config (hash "
            f"{report['chunk_cfg_hash'][:10]} vs current {current[:10]}); run `make chunk`"
        )
    if problems:
        raise GateFailed("the chunks are stale", problems)
    return chunks, report


@dataclass
class EmbedRun:
    stats: IndexStats
    report: dict
    seconds: float


def run_embedding(
    chunks_path: Path | None = None,
    chunks_report_path: Path | None = None,
    index_report_path: Path | None = None,
    chroma_path: Path | None = None,
    collection_name: str | None = None,
    model: Any = None,
    now: datetime | None = None,
    verify_sample: int | None = None,
) -> EmbedRun:
    """Read the chunks, rebuild and verify the index, and write ``data/reports/index.json``."""
    started = time.monotonic()
    chunks, chunk_report = _load_inputs(chunks_path, chunks_report_path)
    stats = build_index(
        chunks,
        chunk_cfg_hash=chunk_report["chunk_cfg_hash"],
        chroma_path=chroma_path,
        collection_name=collection_name,
        model=model,
        now=now,
        verify_sample=verify_sample,
    )
    report = {
        "collection": stats.collection,
        "count": stats.count,
        "dim": stats.dim,
        "embedding_model": stats.embedding_model,
        "distance_space": DISTANCE_SPACE,
        "built_at": stats.built_at,
        "chunk_cfg_hash": stats.chunk_cfg_hash,
        "chunks": {
            "fact": sum(c.metadata.kind == "fact" for c in chunks),
            "section": sum(c.metadata.kind == "section" for c in chunks),
        },
        "verified": {
            "checked": stats.verified.checked,
            "min_similarity": round(stats.verified.min_similarity, 6),
        },
    }
    target = index_report_path or get_settings().reports_dir / INDEX_REPORT_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return EmbedRun(stats, report, round(time.monotonic() - started, 1))


def check_index(
    chunks_path: Path | None = None,
    chunks_report_path: Path | None = None,
    chroma_path: Path | None = None,
    collection_name: str | None = None,
    model: Any = None,
    verify_sample: int | None = None,
) -> list[str]:
    """Verify the existing index against the chunks without rebuilding. Returns the problems."""
    settings = get_settings()
    chunks, chunk_report = _load_inputs(chunks_path, chunks_report_path)
    client = get_client(chroma_path or settings.chroma_path)
    try:
        collection = get_collection(client, collection_name or settings.collection)
    except IndexMissing as exc:
        return [str(exc)]
    problems: list[str] = []
    for check in (
        lambda: assert_model_match(collection, settings),
        lambda: assert_config_match(collection, chunk_report["chunk_cfg_hash"]),
    ):
        try:
            check()
        except IndexMismatch as exc:
            problems.append(str(exc))
    try:
        verify_index(collection, chunks, model=model, sample=verify_sample)
    except GateFailed as exc:
        problems.extend(exc.problems)
    return problems


# --- command line -------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--chunks", type=Path, help="chunks file (default data/chunks.jsonl)")
    parser.add_argument("--chunks-report", type=Path, help="default data/reports/chunks.json")
    parser.add_argument("--index-report", type=Path, help="default data/reports/index.json")
    parser.add_argument("--chroma", type=Path, help="index folder (default data/chroma)")
    parser.add_argument("--check", action="store_true", help="verify the existing index only")
    parser.add_argument(
        "--sample", type=int, help="verify only N seeded-random chunks (default: all)"
    )
    args = parser.parse_args(argv)

    try:
        if args.check:
            problems = check_index(
                args.chunks, args.chunks_report, args.chroma, verify_sample=args.sample
            )
            for problem in problems:
                print(f"PROBLEM: {problem}", file=sys.stderr)
            if not problems:
                print("the index is up to date and verified")
            return 1 if problems else 0
        run = run_embedding(
            args.chunks,
            args.chunks_report,
            args.index_report,
            args.chroma,
            verify_sample=args.sample,
        )
    except GateFailed as exc:
        print(f"GATE FAILED: {exc}", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    except IndexMismatch as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    stats = run.stats
    print(f"collection      {stats.collection}")
    print(f"vectors         {stats.count} ({stats.dim}-d, {DISTANCE_SPACE})")
    print(f"embedding model {stats.embedding_model}")
    print(f"chunk_cfg_hash  {stats.chunk_cfg_hash}")
    print(f"built_at        {stats.built_at}")
    print(
        f"verified        {stats.verified.checked} chunks found themselves first "
        f"(min similarity {stats.verified.min_similarity:.4f})"
    )
    print(f"took            {run.seconds}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

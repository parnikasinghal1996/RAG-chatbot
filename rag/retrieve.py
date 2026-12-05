"""Phase 4: find the evidence for a question (ARCHITECTURE 5.4).

    prep = prepare(question)             # rag.query_prep; the pipeline handles prep.clarify first
    result = Retriever().retrieve(prep)  # chunks from ONE page, plus whether to trust them

What ``retrieve`` does, in order:

1. Embeds ``prep.expanded`` and searches only the page the question is about, when it names one.
2. If facts were asked for, also searches *only* the fact chunks for those facts on that page.
   The fact chunk is therefore always found when it exists, however the sections happen to score
   (Phase 3 saw a glossary chunk outscore the fact chunk, 0.866 to 0.863). A fact with no chunk is
   reported in ``missing_facts``; if every asked fact is missing nothing else is returned, so a
   nearby section cannot be mistaken for the answer.
3. Orders the evidence. Asked-for facts come first, in the order asked. For a "what does X mean"
   question the glossary entry for X comes first. Everything else follows, best first.
4. Keeps one page: the first chunk fixes the source and chunks from other pages are dropped.
5. Keeps at most ``top_k`` chunks and judges them against ``min_sim``.

The similarity threshold is a coarse filter for off-topic text. It cannot tell a question about
another fund house, or one asking for advice, from an in-scope one; those are the router's job.
"""

from __future__ import annotations

import threading
from typing import Any

from common.chroma import (
    assert_config_match,
    assert_model_match,
    get_client,
    get_collection,
    to_similarity,
)
from common.models import (
    GLOSSARY_PREFIX,
    Chunk,
    ChunkMeta,
    QueryPrep,
    RetrievalResult,
    RetrievedChunk,
)
from common.text import normalize_query
from config.aliases import load_aliases
from config.settings import Settings, get_settings
from ingest.chunk import config_hash
from ingest.embed import embed_texts, load_model
from ingest.sources import SOURCES
from rag.query_prep import contains_phrase, target_source_id

SEARCH_DEPTH = 8  # candidates fetched before ordering and trimming to top_k

# Where several pages hold the same text (the glossary is the same on every scheme page), the
# page that comes first in the allowlist is used, so the cited page does not depend on wording.
_SOURCE_RANK = {source_id: rank for rank, source_id in enumerate(SOURCES)}


def _source_rank(hit: RetrievedChunk) -> int:
    return _SOURCE_RANK.get(hit.chunk.metadata.source_id, len(_SOURCE_RANK))


def _in_source(source_id: str | None) -> dict[str, Any] | None:
    return {"source_id": source_id} if source_id else None


def _fact_chunks(keys: list[str], source_id: str | None) -> dict[str, Any]:
    clauses: list[dict[str, Any]] = [{"kind": "fact"}, {"fact_key": {"$in": keys}}]
    if source_id:
        clauses.append({"source_id": source_id})
    return {"$and": clauses}


def _glossary_term(meta: ChunkMeta) -> str | None:
    """'Understand terms: Exit load' -> 'exit load'; None for any other chunk."""
    if meta.kind != "section" or not meta.section.startswith(GLOSSARY_PREFIX):
        return None
    return normalize_query(meta.section[len(GLOSSARY_PREFIX) :]) or None


def _merge(*groups: list[RetrievedChunk]) -> list[RetrievedChunk]:
    """All hits, once each (a chunk found by two searches keeps its first copy)."""
    seen: dict[str, RetrievedChunk] = {}
    for group in groups:
        for hit in group:
            seen.setdefault(hit.chunk.chunk_id, hit)
    return list(seen.values())


def _order(hits: list[RetrievedChunk], prep: QueryPrep, asked: list[str]) -> list[RetrievedChunk]:
    """Asked-for facts (in the order asked), or the glossary entries asked about, then the rest."""

    def rank(hit: RetrievedChunk) -> tuple:
        meta = hit.chunk.metadata
        best_first = (-hit.score, _source_rank(hit), hit.chunk.chunk_id)
        if meta.kind == "fact" and meta.fact_key in asked:
            return (0, asked.index(meta.fact_key), *best_first)
        term = _glossary_term(meta) if prep.definitional else None
        if term is not None and contains_phrase(prep.normalized, term):
            # The same definition sits on every scheme page: take it from the first page.
            return (0, 0, _source_rank(hit), -hit.score, hit.chunk.chunk_id)
        return (1, 0, *best_first)

    return sorted(hits, key=rank)


def _one_source(hits: list[RetrievedChunk]) -> list[RetrievedChunk]:
    """The first chunk fixes the page; chunks from other pages are dropped."""
    if not hits:
        return []
    source_id = hits[0].chunk.metadata.source_id
    return [hit for hit in hits if hit.chunk.metadata.source_id == source_id]


def _nothing(prep: QueryPrep, source_id: str | None, missing: list[str]) -> RetrievalResult:
    return RetrievalResult(
        chunks=[],
        top_score=0.0,
        confident=False,
        source_id=source_id,
        prep=prep,
        missing_facts=missing,
    )


def _open_index(settings: Settings) -> Any:
    """The index the settings name: the Chroma one, or the files the serving path reads."""
    if settings.vector_backend == "files":
        from common.vectorstore import ArrayCollection

        return ArrayCollection.load(settings.serving_dir / "index")
    return get_collection(get_client(settings.chroma_path), settings.collection)


def _load_embedder(settings: Settings) -> Any:
    """The embedding model for that index: sentence-transformers, or the ONNX export of it."""
    if settings.vector_backend == "files":
        from rag.embedder import OnnxEmbedder

        return OnnxEmbedder(settings.serving_dir / "model")
    return load_model()


class Retriever:
    """Searches the vector index. The model and the index load on first use, or in ``warm()``."""

    def __init__(
        self, model: Any = None, collection: Any = None, settings: Settings | None = None
    ) -> None:
        self._model = model
        self._collection = collection
        self._settings = settings
        self._ready = False
        self._lock = threading.Lock()

    @property
    def settings(self) -> Settings:
        return self._settings or get_settings()

    def warm(self) -> None:
        """Load the index and the model now, and refuse an index that does not match them.

        Raises ``IndexMissing`` if there is no index and ``IndexMismatch`` if it was built with a
        different embedding model, a different distance, or differently configured chunks. Call
        it at startup so a bad index fails there, not on the first question.
        """
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            settings = self.settings
            collection = self._collection or _open_index(settings)
            assert_model_match(collection, settings)
            assert_config_match(collection, config_hash(load_aliases()))
            # the slow part, after the cheap checks
            self._model = self._model or _load_embedder(settings)
            self._collection = collection
            self._ready = True

    def count(self) -> int:
        """How many vectors the index holds right now (0 before ``warm``): for ``/api/health``."""
        return int(self._collection.count()) if self._collection is not None else 0

    def _search(
        self, vector: list[float], where: dict[str, Any] | None, n_results: int
    ) -> list[RetrievedChunk]:
        found = self._collection.query(
            query_embeddings=[vector],
            n_results=n_results,
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        return [
            RetrievedChunk(
                chunk=Chunk(chunk_id=chunk_id, text=text, metadata=ChunkMeta(**meta)),
                score=to_similarity(distance),
            )
            for chunk_id, text, meta, distance in zip(
                found["ids"][0],
                found["documents"][0],
                found["metadatas"][0],
                found["distances"][0],
                strict=True,
            )
        ]

    def retrieve(self, prep: QueryPrep) -> RetrievalResult:
        """The evidence for ``prep``. The caller has already dealt with ``prep.clarify``."""
        self.warm()
        settings = self.settings
        source_id = target_source_id(prep)
        if not prep.expanded.strip():
            return _nothing(prep, source_id, [])

        vector = embed_texts([prep.expanded], self._model)[0]
        # A "what does X mean" question wants the glossary, not one scheme's figure for X.
        asked = [] if prep.definitional else list(prep.fact_keys)

        hits = self._search(vector, _in_source(source_id), SEARCH_DEPTH)
        missing: list[str] = []
        if asked:
            wanted = self._search(
                vector,
                _fact_chunks(asked, source_id),
                SEARCH_DEPTH if source_id is None else len(asked),
            )
            hits = _merge(hits, wanted)
            if source_id is not None:  # without a page there is nothing to say is missing from it
                present = {hit.chunk.metadata.fact_key for hit in wanted}
                missing = [key for key in asked if key not in present]
                if len(missing) == len(asked):
                    return _nothing(prep, source_id, missing)

        kept = _one_source(_order(hits, prep, asked))[: settings.top_k]
        top_score = max((hit.score for hit in kept), default=0.0)
        return RetrievalResult(
            chunks=kept,
            top_score=top_score,
            confident=bool(kept) and top_score >= settings.min_sim,
            source_id=kept[0].chunk.metadata.source_id if kept else source_id,
            prep=prep,
            missing_facts=missing,
        )

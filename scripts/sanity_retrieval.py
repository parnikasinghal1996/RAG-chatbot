"""Phase 3: ten fixed questions against the new index. Informational; Phase 4 formalises this.

    python scripts/sanity_retrieval.py                 # exit 1 if under 8 of 10 find the page
    python scripts/sanity_retrieval.py --top-k 5 --min-hits 0

For each question it prints the top chunks with their cosine similarity and says whether the
right scheme's chunk is among them (the gate) and whether the exact fact chunk is (stricter).
There is no query rewriting, no scheme filter and no threshold here: this is raw nearest-
neighbour search, so the misses show what Phase 4 has to add.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.chroma import (  # noqa: E402
    assert_model_match,
    get_client,
    get_collection,
    to_similarity,
)
from common.errors import IndexMismatch  # noqa: E402
from config.settings import get_settings  # noqa: E402
from ingest.embed import embed_texts, load_model  # noqa: E402


@dataclass(frozen=True)
class Query:
    text: str
    source_id: str  # the page the answer should come from
    fact_key: str  # the fact chunk that holds it


# One per fact type, spread across the five pages.
QUERIES: list[Query] = [
    Query("What is the expense ratio of HDFC Mid Cap Fund?", "hdfc-mid-cap", "expense_ratio"),
    Query("Exit load of HDFC Large Cap Fund", "hdfc-large-cap", "exit_load"),
    Query("Minimum SIP amount for HDFC Flexi Cap Fund", "hdfc-flexi-cap", "min_sip"),
    Query("ELSS lock-in period", "hdfc-elss", "lock_in"),
    Query("Riskometer of HDFC Mid Cap Fund", "hdfc-mid-cap", "riskometer"),
    Query("What is the benchmark of HDFC Flexi Cap Fund?", "hdfc-flexi-cap", "benchmark"),
    Query("Who is the fund manager of HDFC Large Cap Fund?", "hdfc-large-cap", "fund_manager"),
    Query("Fund size of HDFC ELSS Tax Saver Fund", "hdfc-elss", "aum"),
    Query("Minimum lumpsum investment in HDFC Mid Cap Fund", "hdfc-mid-cap", "min_lumpsum"),
    Query("Total AUM of HDFC Mutual Fund", "hdfc-amc", "aum"),
]


@dataclass(frozen=True)
class Hit:
    rank: int
    chunk_id: str
    similarity: float
    source_id: str
    kind: str


@dataclass(frozen=True)
class QueryResult:
    query: Query
    hits: list[Hit]

    @property
    def scheme_rank(self) -> int | None:
        """Rank of the first hit from the expected page, or None."""
        return next((h.rank for h in self.hits if h.source_id == self.query.source_id), None)

    @property
    def fact_rank(self) -> int | None:
        """Rank of the exact fact chunk, or None."""
        wanted = f"{self.query.source_id}:fact:{self.query.fact_key}"
        return next((h.rank for h in self.hits if h.chunk_id == wanted), None)


def evaluate(
    queries: list[Query], collection: Any, model: Any = None, top_k: int = 3
) -> list[QueryResult]:
    """Run each query as plain nearest-neighbour search and collect the top ``top_k`` hits."""
    found = collection.query(
        query_embeddings=embed_texts([q.text for q in queries], model),
        n_results=top_k,
        include=["metadatas", "distances"],
    )
    results = []
    for query, ids, metadatas, distances in zip(
        queries, found["ids"], found["metadatas"], found["distances"], strict=True
    ):
        hits = [
            Hit(rank, chunk_id, to_similarity(distance), meta["source_id"], meta["kind"])
            for rank, (chunk_id, meta, distance) in enumerate(
                zip(ids, metadatas, distances, strict=True), start=1
            )
        ]
        results.append(QueryResult(query, hits))
    return results


def summarize(results: list[QueryResult]) -> tuple[int, int]:
    """(questions with the right page among the hits, with the exact fact chunk among them)."""
    return (
        sum(r.scheme_rank is not None for r in results),
        sum(r.fact_rank is not None for r in results),
    )


def render(results: list[QueryResult]) -> str:
    lines: list[str] = []
    for number, result in enumerate(results, start=1):
        query = result.query
        lines.append(f"{number:>2}. {query.text}")
        lines.append(f"    expects {query.source_id} / {query.fact_key}")
        for hit in result.hits:
            mark = "*" if hit.source_id == query.source_id else " "
            lines.append(f"    {hit.rank} {mark} {hit.similarity:6.3f}  {hit.chunk_id}")
        scheme = f"rank {result.scheme_rank}" if result.scheme_rank else "NOT FOUND"
        fact = f"rank {result.fact_rank}" if result.fact_rank else "not in the hits"
        lines.append(f"    right page: {scheme} | exact fact chunk: {fact}")
    scheme_hits, fact_hits = summarize(results)
    lines.append("")
    lines.append(f"right page among the hits:   {scheme_hits}/{len(results)}")
    lines.append(f"exact fact chunk among them: {fact_hits}/{len(results)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--chroma", type=Path, help="index folder (default data/chroma)")
    parser.add_argument("--top-k", type=int, default=3, help="hits shown per question")
    parser.add_argument("--min-hits", type=int, default=8, help="exit 1 below this many page hits")
    args = parser.parse_args(argv)

    settings = get_settings()
    try:
        collection = get_collection(
            get_client(args.chroma or settings.chroma_path), settings.collection
        )
        assert_model_match(collection, settings)
    except IndexMismatch as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    results = evaluate(QUERIES, collection, load_model(), top_k=args.top_k)
    print(render(results))
    scheme_hits, _ = summarize(results)
    if scheme_hits < args.min_hits:
        print(
            f"\nFAIL: only {scheme_hits} of {len(results)} found the right page "
            f"(need {args.min_hits})",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

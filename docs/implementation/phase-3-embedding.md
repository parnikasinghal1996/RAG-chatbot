# Phase 3: Embedding

**Size:** S | **Depends on:** Phase 2 | **Architecture refs:** sections 4, 5.3, 9

## 1. Goal

Embed every chunk with `all-MiniLM-L6-v2` and store vectors plus metadata in a persistent ChromaDB collection. The stage is explicit: embeddings are computed here and handed to Chroma, never produced by Chroma's default function.

## 2. Prerequisites

- Phase 2 gate passed (`data/chunks.jsonl`, `data/reports/chunks.json`).
- The model folder from Phase 0. No network is needed.

## 3. Deliverables

```
ingest/embed.py          common/chroma.py
scripts/sanity_retrieval.py
data/chroma/   data/reports/index.json
tests/test_embed.py
```

## 4. Tasks

1. **`common/chroma.py`.**
   - `get_client(path)` returns `chromadb.PersistentClient(path=..., settings=Settings(anonymized_telemetry=False))`.
   - `get_collection(client, name)` opens with `embedding_function=None`.
   - `assert_model_match(collection, settings)` raises `IndexMismatch` if the collection's `embedding_model` metadata differs from `settings.embed_model`.
2. **`ingest/embed.py`.**
   - `load_model()` loads from `settings.embed_model_path` on CPU; assert dimension 384 and `max_seq_length == 256`.
   - `embed_texts(texts) -> list[list[float]]` using `encode(batch_size=32, normalize_embeddings=True, show_progress_bar=False)`. No query/passage prefix for this model.
   - `build_index(chunks) -> IndexStats`: delete the collection if present, then create it with cosine space and metadata `{embedding_model: settings.embed_model, built_at, chunk_cfg_hash, dim}` (use whichever cosine configuration the pinned chromadb version supports, e.g. `hnsw:space`). Add in batches of 64 with `ids`, `documents`, `embeddings`, `metadatas`. Always a full rebuild, so no stale entries are possible.
   - Raise on empty input. Raise if chunk IDs repeat.
   - `verify_index()`: count equals chunk count; take 5 seeded-random chunks, query by their own embeddings; each must come back at rank 1 with similarity of at least 0.99.
   - Write `data/reports/index.json` (count, model, dim, built_at, cfg hash).
3. **CLI.** `python -m ingest.embed` reads `data/chunks.jsonl` and `data/reports/chunks.json`, rebuilds, verifies, prints stats.
4. **`scripts/sanity_retrieval.py`.** Ten fixed queries (one per fact type across different schemes). Print the top 3 `chunk_id` with similarity (`1 - distance`). Informational here; Phase 4 formalizes it.
5. **Runtime offline flag.** Document and set `HF_HUB_OFFLINE=1` for serving so the app never calls Hugging Face.

## 5. Tests

Use a temporary Chroma path and a small chunk fixture.

- Embedding dimension 384; vector norm is 1 within 1e-3; same text gives the same vector.
- `build_index`: collection count equals chunk count; running it twice leaves the same count and no duplicates; stored metadata is scalar; collection metadata holds model name and cfg hash.
- Self-retrieval: each of the fixture chunks queried by its own vector returns itself at rank 1.
- `assert_model_match` raises `IndexMismatch` after the collection metadata is altered.
- Empty chunk list and duplicate IDs raise.
- Telemetry is disabled in client settings.

## 6. Commands

```bash
make embed
python scripts/sanity_retrieval.py
```

## 7. Exit gate (`make gate-3`)

`make gate-3` = `pytest tests/test_embed.py -q && python -m ingest.embed`, and:
- [ ] Chroma count equals the number of lines in `data/chunks.jsonl`.
- [ ] `verify_index` passes; `data/reports/index.json` written.
- [ ] `sanity_retrieval.py` shows the right scheme's chunk in the top 3 for at least 8 of 10 queries (record misses in PROGRESS for Phase 4).

## 8. Out of scope

Scheme detection, metadata filters, thresholds, any LLM use.

## 9. Handoff to Phase 4

A rebuilt `data/chroma/` collection `hdfc_mf_faq`, with `fact_key`, `fact_value`, `source_id` and the other metadata described in Phase 0.

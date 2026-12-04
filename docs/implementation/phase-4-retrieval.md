# Phase 4: Retrieval

**Size:** M | **Depends on:** Phase 3 | **Architecture refs:** sections 4, 5.4

## 1. Goal

Given a user question, return a small set of chunks from exactly one source page, with a confidence flag. This phase decides which scheme and which facts the question is about (pure text logic), queries Chroma with a metadata filter, orders results by simple rules, and applies a similarity threshold. No LLM is involved.

## 2. Prerequisites

- Phase 3 gate passed.
- `config/aliases.yaml` facts block from Phase 2.

## 3. Deliverables

```
config/aliases.yaml      (add: schemes, amc, definitional blocks)
rag/query_prep.py   rag/retrieve.py
eval/retrieval_golden.jsonl
scripts/{check_retrieval,tune_threshold}.py
tests/{test_query_prep,test_retrieve}.py
```

## 4. Tasks

1. **Aliases.** Add to `aliases.yaml`:
   ```yaml
   schemes:
     hdfc-large-cap:  ["large cap", "largecap", "hdfc large cap"]
     hdfc-flexi-cap:  ["flexi cap", "flexicap", "hdfc equity", "hdfc equity fund"]
     hdfc-elss:       ["elss", "tax saver", "tax saving", "80c"]
     hdfc-mid-cap:    ["mid cap", "midcap", "hdfc mid cap"]
   amc: ["hdfc mutual fund", "hdfc amc", "the amc", "hdfc fund house"]
   definitional: ["what is", "what's", "define", "meaning of", "explain"]
   ```
2. **`rag/query_prep.py`.** `prepare(query) -> QueryPrep` is a pure function.
   - `normalize`: lowercase, collapse whitespace, unify `lock-in` / `lock in`, strip punctuation except `%`.
   - `detect_schemes`: phrase match with word boundaries, longest phrase first, deduplicated, in order of appearance.
   - `detect_fact_keys`: iterate keywords longest first and consume matched spans, so "minimum sip" does not also trigger "minimum investment". Returns a list (a question can ask for two facts).
   - `amc_mentioned` from the `amc` aliases; `definitional` from the definitional phrases.
   - `clarify`: `"multiple_schemes"` if more than one scheme matched; `"no_scheme"` if fact keys were detected, no scheme and no AMC matched, and the query is not definitional; otherwise `None`.
   - `expanded` (the text that gets embedded): `"{scheme display name} {fact labels} {normalized}"`. Prefixing the scheme name aligns the query with the chunk prefix.
3. **`rag/retrieve.py`.** `Retriever(model=None, collection=None, settings=None)` loads lazily; `warm()` loads both at startup and calls `assert_model_match`.
   `retrieve(prep) -> RetrievalResult`:
   1. Embed `prep.expanded` (normalized vector).
   2. `where`: `{"source_id": id}` when exactly one scheme matched (use `$and` for multiple conditions); `{"source_id": "hdfc-amc"}` when only the AMC matched; otherwise none.
   3. `collection.query(query_embeddings=[v], n_results=8, where=where, include=["documents","metadatas","distances"])`; `score = 1 - distance`.
   4. Stable-reorder so chunks whose `fact_key` is in `prep.fact_keys` come first, keeping score order inside each group.
   5. `confident = top_score >= settings.min_sim`; always false when there are no hits.
   6. **Single-source rule:** the first chunk fixes `source_id`; drop chunks from other sources; keep at most `settings.top_k`.
   7. Return `RetrievalResult(chunks, top_score, confident, source_id, prep)`.
   Clarify decisions are not made here; the pipeline checks `prep.clarify` before calling `retrieve`.
4. **`eval/retrieval_golden.jsonl`** (at least 30 lines): `{id, query, expect_source_id, expect_fact_key|null, expect_confident}`. Cover all four schemes and the AMC page, paraphrases of each fact, "ELSS lock-in?" with no HDFC mention, and unrelated negatives ("what's the weather") expected `confident=false`. Queries only, no figures, so these can be hand-written.
5. **`scripts/check_retrieval.py`** (`make check-retrieval`): runs the golden file and prints a table of hit@1 source accuracy, fact chunk in top 3, and negative rejection; exits non-zero below the targets in the gate.
6. **`scripts/tune_threshold.py`:** prints the score distribution for positives vs negatives and a suggested `MIN_SIM`. Record the chosen value in PROGRESS and `.env.example`.

Note: "expense ratio of SBI Bluechip" will score high against HDFC expense-ratio chunks. Rejecting other AMCs is the router's job in Phase 5, not the threshold's.

## 5. Tests

- `query_prep` (table-driven): each scheme alias resolves; "ELSS lock-in?" resolves to `hdfc-elss` and `lock_in`; "riskometer and benchmark of mid cap" gives two fact keys; "minimum SIP" does not also yield `min_lumpsum`; "what is exit load?" is definitional so `clarify` is `None`; "exit load?" gives `no_scheme`; "expense ratio of large cap and mid cap" gives `multiple_schemes`; `prepare` never raises on empty or unicode input.
- `retrieve` (tiny temporary index): the scheme filter is honoured; every returned chunk has the same `source_id`; fact chunks are ordered first; nonsense query gives `confident=False`; score equals `1 - distance`; `top_k` respected; a missing model-match raises `IndexMismatch`.
- Warm query latency under 150 ms on CPU (soft assertion, logged).

## 6. Commands

```bash
make check-retrieval
python scripts/tune_threshold.py
```

## 7. Exit gate (`make gate-4`)

`make gate-4` = `pytest tests/test_query_prep.py tests/test_retrieve.py -q && python scripts/check_retrieval.py`, and:
- [ ] Source hit@1 at least 95% on positive golden queries.
- [ ] Correct fact chunk in the top 3 for at least 90% of fact queries.
- [ ] At least 90% of unrelated negatives rejected.
- [ ] `MIN_SIM` chosen from data and recorded.

## 8. Out of scope

LLM calls, intent routing, PII scanning, answer composition.

## 9. Handoff to Phase 5

`prepare()` and `Retriever.retrieve()` with the contracts in `common/models.py`; a tuned `MIN_SIM`.

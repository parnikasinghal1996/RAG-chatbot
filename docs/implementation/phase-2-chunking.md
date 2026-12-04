# Phase 2: Chunking

**Size:** M | **Depends on:** Phase 1 (or the SYNTHETIC fixtures for early development) | **Architecture refs:** sections 4, 5.2

## 1. Goal

Convert processed docs into small, scheme-labelled chunks that always fit the embedding model's 256-token limit. Output is deterministic so the index can be rebuilt reproducibly.

## 2. Prerequisites

- Phase 0 gate passed (tokenizer available offline in `models/`).
- Phase 1 gate passed. For development before that, use `tests/fixtures/processed_*.json` (SYNTHETIC, fake numbers).

## 3. Deliverables

```
ingest/{tokenizer,chunk}.py
config/aliases.yaml          (facts block; schemes block is added in Phase 4)
data/chunks.jsonl   data/reports/chunks.json
tests/{test_tokenizer,test_chunk}.py   tests/fixtures/processed_*.json
```

## 4. Tasks

1. **`ingest/tokenizer.py`.** Load the HF tokenizer from `settings.embed_model_path` once. `count_tokens(text) -> int` uses `add_special_tokens=True` (conservative; matches what the model sees). `MAX_TOKENS = 256`.
2. **`config/aliases.yaml` facts block.** One entry per fact key with `label`, `synonyms`, `keywords` (keywords are used by Phase 4 detection):
   ```yaml
   facts:
     expense_ratio: {label: "Expense ratio", synonyms: ["total expense ratio", "TER"], keywords: ["expense ratio", "ter", "expense"]}
     exit_load:     {label: "Exit load", synonyms: ["redemption charge"], keywords: ["exit load", "redemption charge"]}
     min_sip:       {label: "Minimum SIP amount", synonyms: ["minimum monthly investment"], keywords: ["minimum sip", "min sip", "sip amount", "minimum monthly"]}
     min_lumpsum:   {label: "Minimum lumpsum investment", synonyms: ["one-time investment"], keywords: ["lumpsum", "lump sum", "one time", "minimum investment"]}
     lock_in:       {label: "Lock-in period", synonyms: ["lock in"], keywords: ["lock in", "lock-in", "lockin"]}
     riskometer:    {label: "Riskometer", synonyms: ["risk level"], keywords: ["riskometer", "risk level", "risk rating"]}
     benchmark:     {label: "Benchmark", synonyms: ["benchmark index"], keywords: ["benchmark"]}
     fund_manager:  {label: "Fund manager", synonyms: [], keywords: ["fund manager", "managed by"]}
     aum:           {label: "AUM (fund size)", synonyms: ["assets under management", "fund size"], keywords: ["aum", "fund size", "assets under management"]}
     launch_date:   {label: "Launch date", synonyms: ["inception date"], keywords: ["launch date", "launched", "inception"]}
   ```
3. **`chunk_facts(doc) -> list[Chunk]`.** One chunk per fact present in `doc.facts`:
   `"{scheme_name} | {label}: {value}."` plus `" Also called: {synonyms}."` when synonyms exist. `kind="fact"`, `section=label`, `fact_key`, `fact_value=value`. Skip empty values. For the AMC doc, `scheme_name` is the AMC name.
4. **`chunk_sections(doc) -> list[Chunk]`.** Constants: `TARGET_MAX=200` tokens including prefix, `OVERLAP=30`, `MIN_TOKENS=20`.
   - Prefix is `"{scheme_name} | {section title}: "` and counts toward the budget.
   - Split a section into units: lines first (keeps "Label: value" lines atomic), then sentences. The sentence splitter must not break on decimals (`0.77%`), `Rs.` or `e.g.`.
   - Greedily pack units up to the budget; start the next chunk with a ~30-token tail of the previous one.
   - A single unit over budget is hard-split on word boundaries.
   - Merge a trailing chunk under `MIN_TOKENS` into the previous one if the result stays within `TARGET_MAX`.
   - `kind="section"`, `fact_key=""`, `fact_value=""`.
5. **IDs and metadata.** `{source_id}:fact:{fact_key}` and `{source_id}:section:{slug(title)}:{n}`; IDs must be unique (raise otherwise). `token_count` is measured on the final stored text. Metadata is scalar only.
6. **`chunk_doc(doc)` and `run_chunking()`.** Read `data/processed/*.json`, chunk, sort by `chunk_id`, write `data/chunks.jsonl` (sorted keys, one JSON per line). Write `data/reports/chunks.json`: counts by kind per source; token min/mean/max; `chunk_cfg_hash` = sha1 of (`TARGET_MAX`, `OVERLAP`, `MIN_TOKENS`, contents of `aliases.yaml` facts block); list of chunks above 200 tokens (warn). Any chunk above `MAX_TOKENS` fails the run.
7. **CLI.** `python -m ingest.chunk [--input data/processed] [--output data/chunks.jsonl]`.

## 5. Tests

- Every chunk is at most 256 tokens and at most 200 for sections; the over-limit case fails the run.
- Prefix present on every chunk; scheme name present in `text`.
- A "Label: value" line is never split across chunks.
- Overlap: consecutive chunks of one section share about 30 tokens.
- Sentence splitter: `0.77%`, `Rs. 100`, `e.g.` stay intact.
- Fact chunks: one per present fact; absent or empty facts produce none; `fact_value` equals the doc value.
- IDs unique and stable; running twice yields byte-identical `chunks.jsonl`.
- An over-long single sentence is hard-split under the cap.
- Metadata passes `ChunkMeta` (scalar-only).

## 6. Commands

```bash
make chunk
python - <<'PY'   # eyeball 10 random chunks
import json,random; L=[json.loads(l) for l in open("data/chunks.jsonl")]
[print(c["chunk_id"],"|",c["text"][:160]) for c in random.sample(L,10)]
PY
```

## 7. Exit gate (`make gate-2`)

`make gate-2` = `pytest tests/test_tokenizer.py tests/test_chunk.py -q && python -m ingest.chunk`, and:
- [ ] `data/reports/chunks.json` shows zero chunks above 256 tokens.
- [ ] Every scheme has a fact chunk for each required fact (ELSS also `lock_in`).
- [ ] Two consecutive runs produce identical `chunks.jsonl`.
- [ ] Ten random chunks read sensibly and carry the right scheme name.

## 8. Out of scope

Embedding, Chroma, retrieval logic, alias-based scheme detection (Phase 4).

## 9. Handoff to Phase 3

`data/chunks.jsonl` valid against `Chunk`; `data/reports/chunks.json` containing `chunk_cfg_hash`.

# Implementation Plan: HDFC MF FAQ Assistant

Turns `ARCHITECTURE.md` into eight build phases (0-7). Each phase has its own brief in this folder and ends at a hard exit gate, so one phase can be built, reviewed and signed off before the next starts.

## 1. How to use

Hand the coding agent one phase at a time:

```
Read PRD.md, ARCHITECTURE.md and implementation/README.md, then implement
implementation/phase-N-<name>.md. Stop at the exit gate and report.
```

Each phase brief is self-contained: goal, prerequisites, deliverables, ordered tasks, interfaces, tests, commands, exit gate, and what is out of scope. Do not start phase N+1 until the phase N gate has passed and you have confirmed.

## 2. Phase index

| Phase | Brief | Builds | Network needed | Gate | Size |
|---|---|---|---|---|---|
| 0 | `phase-0-scaffold.md` | Skeleton, settings, contracts, logging, model cache, Makefile | PyPI, huggingface.co | `make gate-0` | S |
| 1 | `phase-1-loading.md` | Discovery, allowlisted fetch, extraction, validation gate | groww.in | `make gate-1` | L |
| 2 | `phase-2-chunking.md` | Fact + section chunks, token-capped, deterministic | none | `make gate-2` | M |
| 3 | `phase-3-embedding.md` | MiniLM embeddings into ChromaDB, index verification | none (model cached in P0) | `make gate-3` | S |
| 4 | `phase-4-retrieval.md` | Query prep, filtered vector search, threshold, single-source context | none | `make gate-4` | M |
| 5 | `phase-5-guardrails-generation.md` | PII guard, router, Groq client, validators, fallback, pipeline | api.groq.com (smoke only) | `make gate-5` | L |
| 6 | `phase-6-api-ui.md` | FastAPI, rate limit, chat UI, browser smoke test | none | `make gate-6` | L |
| 7 | `phase-7-eval-hardening.md` | Golden set, eval harness, tuning, hardening, release | api.groq.com (LLM metrics) | `make gate-7` | M |

## 3. Dependencies and optional parallel tracks

```
P0 --> P1 --> P2 --> P3 --> P4 --> P5 --> P6 --> P7
       \__ data track (P1-P3) __/
P5 parts that need no data (PII scan, router, output validators) can start right after P0.
P6 static UI can start right after P0 against a mock API.
```

Default is strictly sequential. Use the parallel tracks only if two people or sessions are working at once.

## 4. Agent operating protocol (every phase)

1. Read the phase brief and the sections of `ARCHITECTURE.md` it references.
2. Restate scope and gate in five lines.
3. Check prerequisites. If one is blocked, follow section 7. Do not work around it with invented data.
4. Implement tasks in the listed order, writing the tests alongside.
5. Run the gate command and capture the output.
6. Update `docs/PROGRESS.md` (template in section 9).
7. Commit as `phase-N: <summary>`. Open a PR only if the user asks.
8. Stop and report: what was built, gate output, deviations, open questions.

Hard rules for all phases:
- Fetch only the five allowlisted URLs. Never follow links.
- Never log, store or forward raw user text. Never commit secrets.
- No invented facts in fixtures, golden sets or docs. Synthetic fixtures are labelled SYNTHETIC and use obviously fake numbers (e.g. `9.99%`).
- Ideas outside the phase go to the PROGRESS "Parking lot", not into the code.

## 5. Conventions

- Python 3.11, type hints, `ruff` for lint and format, `pytest`.
- Settings only through `config/settings.py`; no `os.environ` elsewhere.
- Deterministic file output: sorted keys, stable ordering, UTF-8, `ensure_ascii=False`, trailing newline.
- Logging only through `common/logging.py` (JSON). Raw-text keys are rejected.
- Domain errors live in `common/errors.py`: `SourceNotAllowed`, `ExtractionError`, `GateFailed`, `IndexMismatch`, `LLMUnavailable`.
- Every module opens with a docstring naming its phase and the contract it implements.

## 6. Test strategy

- Tests run offline by default. Tests that need groww.in, Hugging Face or Groq carry `@pytest.mark.network` and run only with `--run-network` (`make test-network`).
- Synthetic fixtures live in `tests/fixtures/` and are never copied into `data/`. The golden set (Phase 7) is built only from real loaded pages.
- Fakes in `tests/fakes.py`: `FakeLLM` (scripted responses or exceptions). The real MiniLM model is local, so embedding tests use it via a session-scoped fixture.
- Table-driven tests for PII, router, query prep and sentence splitting, including false-positive cases.
- Each phase adds `make gate-N` that runs that phase's tests and checks.

## 7. Blocker protocol

| Host / secret | Needed by | If blocked |
|---|---|---|
| PyPI | P0 | Stop and ask the user to allow it |
| download.pytorch.org | P0 (CPU torch wheel, optional) | Install torch from PyPI instead (larger download) |
| huggingface.co and us.aws.cdn.hf.co | P0 `fetch_model.py` | Ask the user to allow both (the weights redirect to the CDN host; the script disables the Xet path, so `cas-server.xethub.hf.co` is not needed), or to place the model folder at `models/all-MiniLM-L6-v2` |
| groww.in | P1 | Ask the user to allow it, or to save the 5 pages' HTML (view-source, save as "HTML only") to `data/raw/{source_id}.html`, then run `make load OFFLINE=1` |
| api.groq.com + `GROQ_API_KEY` | P5 smoke, P7 LLM metrics | Unit tests do not need it. Without it, P7 runs `--no-llm` only and marks LLM metrics "not measured" |

Run `make check-env` to see which hosts are reachable. In the design session `groww.in` returned HTTP 403 from the sandbox proxy, so expect to hit this at Phase 1. Never substitute made-up page data to get past a blocker.

## 8. Refinements to ARCHITECTURE.md

| # | Refinement | Why |
|---|---|---|
| 1 | `common/` package: `models.py`, `errors.py`, `logging.py`, `chroma.py`, `corpus.py` | Contracts shared by ingest, rag and app need a neutral home |
| 2 | `ProcessedDoc.provenance`, `ChunkMeta.fact_value` | Extraction is debuggable; fallback answers need the value without re-parsing text |
| 3 | `fact_key` becomes `fact_keys: list[str]` | "Riskometer/benchmark?" asks for two facts |
| 4 | Query prep (pure text) runs before the router; the clarify check runs after it | Refusal links can be scheme-aware, and "which is better, large or mid cap?" is a refusal, not a clarify |
| 5 | Phases 0 and 7 added; the full eval gate moves from P5 to P7 | Scaffolding and tuning are separate concerns; P5 gate is unit tests plus a smoke run |
| 6 | Local model dir `models/`, `HF_HUB_OFFLINE=1` at runtime, Chroma anonymized telemetry off | No network at serve time; privacy |
| 7 | `/api/meta` serves the PII patterns; UI and refusal copy live in `config/messages.yaml` | One source of truth for client and server checks |
| 8 | `scripts/discover_source.py` and `docs/source_schema.md` | Page markup is unverified |

## 9. Progress log (`docs/PROGRESS.md` template)

```markdown
# Progress

| Phase | Status | Gate result | Date | Notes |
|---|---|---|---|---|
| 0 Scaffold | not started | | | |
| 1 Loading | not started | | | |
| 2 Chunking | not started | | | |
| 3 Embedding | not started | | | |
| 4 Retrieval | not started | | | |
| 5 Guardrails + Generation | not started | | | |
| 6 API + UI | not started | | | |
| 7 Eval + Hardening | not started | | | |

## Decisions
## Deviations from ARCHITECTURE.md
## Parking lot
```

## 10. Risk register

| Risk | Phase | Mitigation |
|---|---|---|
| Groww markup changed or bot protection blocks fetch | 1 | Discovery first; ladder of extractors; Playwright fallback; user-supplied HTML |
| JSON keys differ between the five pages | 1 | Per-source overrides in `field_map.py` |
| Statement-download steps are not on the five pages | 5, 7 | `not_found` with AMC link; documented as a known limitation |
| Configured Groq model ID is invalid | 5 | Startup check; `GROQ_MODEL` override; `ALLOW_NO_LLM` |
| MiniLM is weak on short numeric queries | 4 | Scheme-prefixed chunks, fact chunks, alias expansion, metadata filter |
| LLM adds figures, advice or reasoning text | 5 | Strict prompt, sanitizer, numeric grounding check, deterministic fallback |
| Router false positives (e.g. "capital gains" read as performance) | 5 | Table-driven false-positive tests |

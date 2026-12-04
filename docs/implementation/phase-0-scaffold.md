# Phase 0: Scaffold and environment

**Size:** S | **Depends on:** nothing | **Architecture refs:** sections 2, 3, 7, 8

## 1. Goal

A runnable, tested skeleton: pinned dependencies, typed settings, shared data contracts, JSON logging that refuses raw user text, a locally cached embedding model, and a Makefile whose later targets are stubs. No business logic.

## 2. Prerequisites

- Python 3.11+ and git.
- One-time network: PyPI and huggingface.co (optionally download.pytorch.org for the CPU torch wheel). If blocked, see README section 7.

## 3. Deliverables

```
hdfc-mf-faq/
├── .gitignore  .env.example  .python-version  Makefile  pytest.ini
├── requirements.txt  requirements-dev.txt  requirements-playwright.txt
├── config/settings.py
├── common/{models,errors,logging}.py
├── scripts/{check_env,fetch_model}.py
├── tests/{conftest.py,test_settings.py,test_models.py,test_logging.py,test_model_cache.py}
├── docs/{PRD.md,ARCHITECTURE.md,implementation/,PROGRESS.md}
└── app/ ingest/ rag/ eval/ data/  (empty packages with __init__.py)
```

## 4. Tasks

1. **Project root.** Create `/home/user/hdfc-mf-faq/`, run `git init`, copy `PRD.md`, `ARCHITECTURE.md` and `implementation/` into `docs/`. `.gitignore`: `.venv/ .env models/ data/raw/ data/chroma/ __pycache__/ .pytest_cache/ .ruff_cache/`.
2. **Layout.** Create the packages from ARCHITECTURE section 3 plus `common/`. Every package gets an `__init__.py`.
3. **Dependencies.**
   - Runtime: `fastapi`, `uvicorn`, `pydantic>=2`, `pydantic-settings`, `httpx`, `beautifulsoup4`, `lxml`, `pyyaml`, `numpy`, `sentence-transformers`, `torch` (CPU), `chromadb`, `groq`.
   - Dev: `pytest`, `ruff`, `respx` (mocks httpx).
   - Optional: `playwright` (Phase 1 fallback and Phase 6 browser test).
   - After the first successful install, pin exact versions from `pip freeze`. Pin `chromadb` deliberately: the cosine-space configuration API differs between versions.
4. **Settings** (`config/settings.py`). `Settings(BaseSettings)` with `env_file=".env"`, `extra="ignore"`, `get_settings()` cached. Fields and defaults as in ARCHITECTURE section 7, plus `embed_model_path = Path("models/all-MiniLM-L6-v2")`. `groq_api_key` is `SecretStr | None`. `.env.example` lists every variable with an empty `GROQ_API_KEY`.
5. **Contracts** (`common/models.py`, Pydantic v2).
   ```python
   FACT_KEYS = ["expense_ratio","exit_load","min_sip","min_lumpsum","lock_in",
                "riskometer","benchmark","fund_manager","aum","launch_date"]
   REQUIRED_FACTS = {"scheme": ["expense_ratio","exit_load","min_sip","riskometer","benchmark"], "amc": []}
   ELSS_EXTRA_REQUIRED = ["lock_in"]          # for source_id == "hdfc-elss"
   ResponseType = Literal["answer","refusal","not_found","clarify","pii_blocked","error"]

   class Section(BaseModel): title: str; text: str
   class ProcessedDoc(BaseModel):
       source_id: str; source_url: str; page_type: Literal["scheme","amc"]
       scheme_name: str; category: str = ""; scraped_at: date
       extractor: Literal["next_data","dom","playwright_dom"]
       facts: dict[str,str] = {}; provenance: dict[str,str] = {}
       sections: list[Section] = []; factsheet_url: str | None = None; dropped: list[str] = []
   class ChunkMeta(BaseModel):                 # scalar values only (Chroma restriction)
       source_id: str; source_url: str; scheme_name: str; page_type: str; category: str
       kind: Literal["fact","section"]; section: str; fact_key: str = ""; fact_value: str = ""
       scraped_at: str; token_count: int
   class Chunk(BaseModel): chunk_id: str; text: str; metadata: ChunkMeta
   class RetrievedChunk(BaseModel): chunk: Chunk; score: float
   class QueryPrep(BaseModel):
       normalized: str; expanded: str; scheme_ids: list[str]; amc_mentioned: bool
       fact_keys: list[str]; definitional: bool; clarify: Literal["multiple_schemes","no_scheme"] | None
   class RetrievalResult(BaseModel):
       chunks: list[RetrievedChunk]; top_score: float; confident: bool; source_id: str | None; prep: QueryPrep
   class Intent(BaseModel): kind: Literal["pii","advice","performance","out_of_scope","factual"]; rule_id: str = ""
   class SourceRef(BaseModel): title: str; url: str
   class ChatResponse(BaseModel):
       type: ResponseType; message: str; source: SourceRef | None
       last_updated: date | None; disclaimer: str; debug: dict | None = None
   ```
6. **Errors and logging.** `common/errors.py` with the five exceptions from README section 5. `common/logging.py`: `get_logger()` emitting JSON lines, and `log_event(name, **fields)` that raises `ValueError` if a field key is in `{"message","query","question","text","prompt","input"}`.
7. **`scripts/fetch_model.py`.** Download `sentence-transformers/all-MiniLM-L6-v2`, `save()` it to `settings.embed_model_path`, then assert embedding dimension 384 and `max_seq_length == 256`. Tokenizer files are saved in the folder root, so `AutoTokenizer.from_pretrained(path)` must work from it.
8. **`scripts/check_env.py`.** For `pypi.org`, `huggingface.co`, `groww.in`, `api.groq.com`: attempt a GET with a 10s timeout and print status or the exception class. Report whether `GROQ_API_KEY` is set (never print it). Exit 0 always; `--strict` exits 1 if a host required by the next phase is unreachable.
9. **Makefile** (tabs, not spaces). Targets: `setup`, `check-env`, `load` (with `OFFLINE=1`), `chunk`, `embed`, `ingest`, `check-retrieval`, `serve`, `eval`, `smoke-llm`, `refresh` (load, chunk, embed, eval), `test`, `test-network`, `lint`, `gate-0` to `gate-7`. Targets for later phases print `not implemented yet (phase N)` and exit 1.
10. **pytest.** `pytest.ini` with the `network` and `e2e` markers. `conftest.py` adds `--run-network` and skips marked tests otherwise.
11. **`docs/PROGRESS.md`** from the README template; record this phase.

## 5. Tests

- `test_settings`: defaults; env override; `GROQ_API_KEY` never appears in `repr(settings)`; JSON env var parsing for `LLM_EXTRA_PARAMS`.
- `test_models`: round-trip every model; `ChunkMeta` rejects non-scalar values; `ChatResponse` rejects an unknown `type`.
- `test_logging`: `log_event` raises for each banned key; output is valid JSON.
- `test_model_cache`: model folder loads offline; dimension 384; `max_seq_length` 256; tokenizer loads from the same folder.

## 6. Commands

```bash
make setup        # venv, deps, model cache
make check-env    # host reachability and key presence
make test && make lint
```

## 7. Exit gate (`make gate-0`)

`make gate-0` runs `ruff check .`, `pytest -q`, and `python scripts/check_env.py`, and must show:
- [ ] Lint clean, tests green.
- [ ] `models/all-MiniLM-L6-v2` exists and loads without network.
- [ ] `git grep -i groq_api_key` matches only `config/settings.py`, `.env.example` (empty value) and docs.
- [ ] `docs/PROGRESS.md` updated; versions pinned.

## 8. Out of scope

Any fetching, chunking, retrieval or UI code. No real `.env` committed.

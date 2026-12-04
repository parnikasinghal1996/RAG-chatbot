# Progress

| Phase | Status | Gate result | Date | Notes |
|---|---|---|---|---|
| 0 Scaffold | done | `make gate-0` passed: ruff clean, 71 tests passed, `check_env` ran | 2026-12-04 | See Phase 0 log |
| 1 Loading | not started | | | Needs groww.in (blocked in the cloud sandbox) or user-supplied HTML |
| 2 Chunking | not started | | | |
| 3 Embedding | not started | | | |
| 4 Retrieval | not started | | | |
| 5 Guardrails + Generation | not started | | | Live smoke test needs api.groq.com and `GROQ_API_KEY` |
| 6 API + UI | not started | | | |
| 7 Eval + Hardening | not started | | | |

## Phase 0 log (2026-12-04)

**Built:** project skeleton at `hdfc-mf-faq/`, pinned dependencies, typed settings, shared data contracts
(`common/models.py`), domain errors, JSON logging that rejects raw-text fields, `scripts/check_env.py`,
`scripts/fetch_model.py`, a Makefile with stubs for later phases, pytest config, and the docs copied into `docs/`.

**Exit gate (`make gate-0`):**
- [x] Lint clean (`ruff check .`), tests green (71 passed).
- [x] `models/all-MiniLM-L6-v2` (88 MB) exists and loads with no network: dimension 384, `max_seq_length` 256,
      tokenizer loads from the same folder. `tests/test_model_cache.py` proves it in a fresh process with
      `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`.
- [x] No secret values committed (value-based test, see Deviations 1). `.env` is git-ignored and untracked.
- [x] `docs/PROGRESS.md` written; direct dependencies pinned.

**Environment findings (cloud sandbox):**
- Reachable: `pypi.org`. Blocked by the egress proxy: `download.pytorch.org`, `groww.in`, `api.groq.com`.
- `huggingface.co` and `us.aws.cdn.hf.co` were added to the allowed hosts of the Default environment (two
  approvals) for the one-time model download. The Hugging Face Xet transfer path also wants
  `cas-server.xethub.hf.co`; `fetch_model.py` sets `HF_HUB_DISABLE_XET=1` so it is not needed.
- torch was installed from PyPI (the default Linux wheel bundles CUDA libraries and is large) because the CPU
  wheel host is blocked (README section 7 fallback). `requirements.txt` documents the CPU install command.
- Unauthenticated Hugging Face API calls from the shared egress IP were rate limited (HTTP 429) for about three
  minutes; the library's retries absorbed it. Set `HF_TOKEN` if this recurs.
- **Phase 1 blocker:** `groww.in` is not reachable from the sandbox. Either allow it in the environment's network
  settings, or save the five pages' HTML into `data/raw/{source_id}.html` and use `make load OFFLINE=1`.

## Decisions

- venv built on Python 3.11.18 (`.python-version` = 3.11). Code stays 3.11-compatible.
- Settings: relative paths resolve against the project root (works from any working directory);
  `env_ignore_empty=True` so `GROQ_API_KEY=` means unset; derived data locations (`raw_dir`, `processed_dir`,
  `reports_dir`, `chunks_path`) are properties so later phases do not hard-code paths.
- `ChatResponse` rejects any type except `error` without a source, enforcing the PRD's one-link rule at the
  contract level. `ChatResponse.disclaimer` defaults to the exact text "Facts-only. No investment advice.".
- `log_event(name, **fields)` writes JSON to stderr (stdout stays clean for CLIs), rejects banned keys at any
  nesting depth, and rejects the reserved keys `ts`, `level`, `event`. Only INFO is exposed for now.
- pytest: `pythonpath = .`, and `addopts = -m "not e2e"` so browser tests run only with `-m e2e`.
- Scripts add the project root to `sys.path`, so `python scripts/x.py` works without installing the package.
- Pins cover direct dependencies only; transitive ones are left to pip so the file stays portable.
  `transformers` was added as a direct dependency (scripts and tests import its tokenizer).
  `requirements-playwright.txt` is unpinned because Playwright is not installed yet.

## Deviations from ARCHITECTURE.md and the Phase 0 brief

1. **Secrets check.** The brief's gate said `git grep -i groq_api_key` should match only settings, `.env.example` and
   docs. That is too strict: the tests, `Makefile` and `check_env.py` legitimately mention the variable *name*. The
   literal grep matches these files, none containing a value: `.env.example`, `Makefile`, `config/settings.py`,
   `scripts/check_env.py`, `tests/test_check_env.py`, `tests/test_repo_hygiene.py`, `tests/test_settings.py`, and
   docs. `tests/test_repo_hygiene.py` checks the intent instead: no `gsk_...` key and no non-empty
   `GROQ_API_KEY=` assignment in any non-ignored file, `.env` ignored and untracked, `.env.example` key empty.
2. **Extra tests beyond the four listed:** `test_check_env.py`, `test_repo_hygiene.py`, plus extra cases in
   `test_settings.py` (`.env.example` stays in sync with `Settings`) and `test_models.py` (every contract has a
   round-trip case).
3. **`ruff.toml` added** (line length 100; rules E, F, I, UP, B). Not in the deliverables list. It excludes `docs/`
   and `*.md`: ruff 0.17 reformats Python code fences inside Markdown, which silently rewrote two of the docs copies
   until they were excluded and restored from the originals.
4. **`.gitkeep` files** keep `app/static`, `data/processed`, `data/reports`, `tests/fixtures` in git.
5. **`fetch_model.py` defaults `HF_HUB_DISABLE_XET=1`** (see Environment findings).

## Parking lot

- `LLM_ROUTER` exists in settings but is not implemented in v0.1 (documented in `.env.example`).
- Add warning and error log levels when a phase needs them.
- `docs/` holds copies of `PRD.md`, `ARCHITECTURE.md` and `implementation/`; the originals remain in `/home/user`.
  Treat `docs/` as canonical from here, or keep the two in sync.
- Phase 1: the AMC page may need fact keys beyond `FACT_KEYS`; extend the contract if so.
- Phase 3 will need `HF_HUB_OFFLINE=1` set when serving.

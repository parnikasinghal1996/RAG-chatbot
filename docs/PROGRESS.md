# Progress

| Phase | Status | Gate result | Date | Notes |
|---|---|---|---|---|
| 0 Scaffold | done | `make gate-0` passed: ruff clean, 71 tests passed, `check_env` ran | 2026-12-04 | See Phase 0 log |
| 1 Loading | done, one manual check pending | `make gate-1` passed: ruff clean, 227 tests, `--check` OK for all five; 3 live-page tests passed | 2026-12-04 | See Phase 1 log. **You still need to spot-check the values** (table below) |
| 2 Chunking | done | `make gate-2` passed: ruff clean, 105 tests across five modules, chunker run twice with identical output | 2026-12-04 | See Phase 2 log. 105 chunks, none over the limit |
| 3 Embedding | done | `make gate-3` passed: ruff clean, 59 tests, 105 vectors verified, 10 of 10 sanity questions found the right page | 2026-12-05 | See Phase 3 log. Retrieval findings for Phase 4 are in it |
| 4 Retrieval | not started | | | |
| 5 Guardrails + Generation | not started | | | Live smoke test needs api.groq.com and `GROQ_API_KEY` |
| 6 API + UI | not started | | | |
| 7 Eval + Hardening | not started | | | |

## Phase 3 log (2026-12-05)

**Built:** `common/chroma.py` (shared Chroma helpers), `common/offline.py`, `ingest/embed.py`,
`scripts/sanity_retrieval.py`, an `IndexMissing` error, validation of `COLLECTION`, four test modules, and the
`make embed`, `make sanity` and `make gate-3` targets. The index is `data/chroma/` (collection `hdfc_mf_faq`).

**Exit gate (`make gate-3`):**
- [x] Chroma holds 105 vectors, and `data/chunks.jsonl` has 105 lines.
- [x] `verify_index` passed for **all 105** chunks (the brief asks for 5): each found itself first, minimum self-similarity
      0.999999. `data/reports/index.json` is written. `python -m ingest.embed --check` re-verifies the existing index.
- [x] `scripts/sanity_retrieval.py`: the right page is among the top 3 for **10 of 10** questions (8 were required), and the
      exact fact chunk is too. There are no misses to carry over; the margins, however, are thin (below).
- [x] 59 tests in the gate's four modules (479 in the full offline suite). Mutation check: 23 deliberate mistakes (skipped
      verification, duplicate ids accepted, wrong distance space, telemetry on, config hash not compared, and others) were
      each caught.
- [x] Loading the model in a fresh process with no offline flags and a dead proxy works and leaves both switches on.

**What raw retrieval looks like, for Phase 4** (no query rewriting, no scheme filter, no threshold). In-scope questions
that name a scheme score 0.80 to 0.93 and find the right chunk, but:
- **Cross-scheme margins are thin.** For "Minimum lumpsum investment in HDFC Mid Cap Fund" the right chunk scores 0.912 and
  Large Cap's near-identical chunk 0.903; for the expense ratio 0.903 vs 0.879; for the benchmark 0.799, 0.775, 0.774. Raw
  search happens to be right, but a scheme filter is what makes it reliable.
- **A glossary chunk can outrank the fact.** "Exit load of HDFC Large Cap Fund": the "Understand terms: Exit load" chunk
  scores 0.866, the actual fact chunk 0.863.
- **A short question without the scheme name scores lower:** "ELSS lock-in period" 0.526 (still correct).

Probes with out-of-scope questions (top-1 similarity; scratch script, not committed):

| Kind | Example | Top-1 | What it retrieved |
|---|---|---|---|
| Unrelated | weather, cricket, a joke, baking | 0.05 to 0.20 | an AMC chunk (a 0.35 threshold rejects these) |
| Other fund house | "Expense ratio of SBI Bluechip Fund" | 0.554 | **HDFC Mid Cap's expense-ratio fact** |
| Other fund house | "Exit load of ICICI Prudential Bluechip Fund" | 0.528 | the ELSS exit-load glossary |
| Advice, scheme named | "Should I buy HDFC Mid Cap Fund?" | 0.805 | Mid Cap investment objective |
| Advice, scheme named | "Is HDFC Large Cap Fund a good investment?" | 0.855 | Large Cap investment objective |
| Performance, scheme named | "5 year CAGR of HDFC Mid Cap Fund" | 0.770 | Mid Cap investment objective |
| Not in the corpus | "launch date of HDFC Mid Cap Fund" | 0.723 | Mid Cap investment objective |
| Not in the corpus | "How to download capital-gains statement?" | 0.401 | the ELSS "how to redeem" FAQ |
| Legitimate, no scheme | "What is exit load?" | 0.440 | Mid Cap glossary chunk |
| Legitimate, no scheme | "How to redeem my investment?" | 0.502 | ELSS "how to redeem" FAQ |

So a similarity threshold rejects unrelated text but **cannot** reject the cases that matter: other fund houses, advice and
performance questions that name a scheme, a fact the corpus lacks (launch date), or a statement question (0.401, barely below
the legitimate no-scheme questions at 0.44 and 0.50). Those need the router and explicit rules (see the parking lot).

**Findings:**
- **Chroma 1.5.9:** `configuration={"hnsw": {"space": "cosine"}}` is the non-deprecated way to get cosine; distance is
  `1 - cosine similarity` (checked). **`get_collection(name)` without `embedding_function=None` lets Chroma's default
  embedder in** (a deliberate mutation proved it), so `common/chroma.get_collection` always passes it. Collection names
  must be 3 to 512 characters. Updating a document makes Chroma try to re-embed it. Reading `collection.configuration`
  raises an internal `DeprecationWarning` ("legacy embedding function config"), filtered narrowly in `pytest.ini`.
- **The model is deterministic and already normalising:** the same text gives the identical vector alone or in a batch
  (difference 0.0), and the saved model has a Normalize layer. 105 chunks embed in about a second.
- **A cold model load once took 62 s** (cold disk) against 3 to 5 s normally, so subprocess tests have generous timeouts.
- **A `.gitignore` bug of mine:** I put an inline comment after a pattern (`data/reports/index.json  # ...`), which git does
  not support, so the pattern silently matched nothing. `git check-ignore` showed it; `tests/test_repo_hygiene.py` now asserts
  which paths are ignored and which committed data must not be, and fails when the bug is re-introduced.

## Phase 2 log (2026-12-04)

**Built:** `ingest/tokenizer.py`, `ingest/chunk.py`, `common/text.py` (the sentence splitter, shared with Phase 5),
`config/aliases.yaml` and its loader `config/aliases.py`, synthetic processed-document fixtures, a golden chunk file, and
five test modules. Output: `data/chunks.jsonl` (105 chunks) and `data/reports/chunks.json`.

**Exit gate (`make gate-2`):**
- [x] `data/reports/chunks.json`: zero chunks above 256 tokens. The largest chunk is exactly 200 (an AMC section packed to
      the target); nothing is over the 200 target and there are no warnings.
- [x] Every scheme has a fact chunk for each required fact (ELSS also `lock_in`; no other scheme has one). The AMC has `aum`.
- [x] Two consecutive runs produce identical files: the gate runs the chunker and then `python -m ingest.chunk --check`, which
      recomputes in memory and compares byte for byte.
- [x] Ten random real chunks (seeded) read sensibly and carry the right scheme name.
- [x] 105 tests in the gate (403 in the full offline suite). Mutation check: 18 deliberate mistakes (prefix not counted,
      special tokens left out, no overlap, lines split, wrong sort, keywords in the hash, token limit not enforced, bad
      chunks written after a failed run, ...) were each caught.

**The real corpus:** 105 chunks: 43 fact and 62 section. Mean 59 tokens. Every scheme section fits in a single chunk
(the largest is 155 tokens), so only the AMC page is ever split: "Key information" into 2 chunks and "How to invest" into 3.
That means the splitting, overlap and hard-split code is exercised mainly by tests, not by today's data.

**Findings:**
- **sentence-transformers 6 stores the model's 256-token limit in `tokenizer_config.json` (`model_max_length`)**, not in
  `sentence_bert_config.json` as earlier versions did; the saved `sentence_bert_config.json` has no `max_seq_length` at all.
  My first reader returned `None` and a test caught it. `ingest/tokenizer.py` now captures the tokenizer's own value before
  overriding it for counting, and a test cross-checks it against the file.
- **The brief's "merge a tiny trailing chunk into the previous one" cannot work.** A trailing chunk exists only because its
  first unit did not fit in the previous chunk, and merging would add that same unit plus more, so it can never fit. The step
  was dead code. The aim behind it is real (a nearly empty chunk is mostly scheme-name prefix, so its embedding would match
  scheme-specific queries strongly while carrying no content), so a tiny trailing chunk is now padded with whole units
  borrowed from the end of the previous chunk, when they fit. A test shows both the borrow and the case where nothing fits.
- BERT's tokenizer turns any word longer than 100 characters into a single `[UNK]`, so a long junk token costs one token
  and never needs cutting. The inside-a-word cut is a last resort that only fires under a tiny budget (tested with one).
- The tokenizer lowercases, and `₹` is in its vocabulary, so rupee amounts keep their information.

## Phase 1 log (2026-12-04)

**Built:** `ingest/{sources,fetch,normalize,field_map,denylist,extract,load}.py`, `scripts/discover_source.py`,
`docs/source_schema.md`, synthetic page builders and fixtures, and five test modules. The five processed
documents are in `data/processed/`, the report in `data/reports/load.json`, and the raw snapshots (2.2 MB, git-ignored) in
`data/raw/`.

**Exit gate (`make gate-1`):**
- [x] `docs/source_schema.md` completed: structure, where each fact lives, the traps, what was dropped.
- [x] Five `data/processed/*.json` pass `validate_doc`; `data/reports/load.json` shows no problems.
- [x] No CAGR or XIRR text anywhere in `data/processed` (`grep -il "cagr\|xirr"` returns nothing). A broader grep matches
      only the *names* of dropped items in each file's `dropped` field (e.g. "glossary: Annualised returns"); section
      text, titles and facts are clean.
- [x] Tests: 227 across the five Phase 1 modules (298 in the full offline suite), plus 3 live-page tests
      (`make test-network`) that passed against the real site.
- [x] Mutation spot-check: 16 deliberate mistakes (stale manager, wrong riskometer, denylist off, robots ignored, wrong
      redirect followed, bad docs written, ...) were each caught by at least one test.
- [ ] **Manual spot-check against the live pages: not done by a human.** The automated cross-check compares each JSON
      value with what the same page renders, and agreed on every comparable fact on all five pages. Please confirm
      these in a browser (scraped 2026-12-04):

| Scheme | Expense ratio | Min SIP | Lock-in | Exit load |
|---|---|---|---|---|
| HDFC Large Cap Fund Direct Growth | 0.98% | ₹100 | none shown | Exit load of 1% if redeemed within 1 year |
| HDFC Flexi Cap Direct Plan Growth | 0.74% | ₹100 | none shown | Exit load of 1% if redeemed within 1 year |
| HDFC ELSS Tax Saver Fund Direct Plan Growth | 1.18% | ₹500 | 3 years | Nil |
| HDFC Mid Cap Fund Direct Growth | 0.73% | ₹100 | none shown | Exit load of 1% if redeemed within 1 year. |

Mid Cap also: riskometer Very High, benchmark NIFTY Midcap 150 Total Return Index, managers Chirag Setalvad and
Dhruv Muchhal, AUM ₹1,00,687.07 Cr. AMC: AUM ₹9,33,671.14 Cr, incorporated 10 Dec 1999.

**Findings from discovery** (full detail in `docs/source_schema.md`):
- The static HTML of all five pages already carries everything (a `__NEXT_DATA__` JSON block, an ld+json FAQ block, and a
  rendered glossary), so no browser rendering was needed. HTTP 200, no redirects, no bot challenge. `robots.txt` does not
  restrict any of the five URLs.
- **The pages contradict themselves in places.** The top-level `fund_manager` field is stale (names managers not on the
  page); `nfo_risk` is a launch-time label ("Moderately High") while the page shows "Very High Risk"; the rendered "About"
  paragraph states the AMC's AUM and incorporation date as if they were the scheme's; `launch_date` disagrees with the
  About text. None of these is read; the extractor uses what the page displays.
- The Flexi Cap manager check initially looked like a mismatch; it was my check's 40-line window, not the data. The DOM
  layer now reads the manager cards, so this is verified automatically on every load.
- No page mentions statements, so "How to download capital-gains statement?" will find nothing. No page links to a
  factsheet (the SID link and `sid_url` are the AMC's website root).

**Environment:** `groww.in` was added to the Default environment's allowed hosts (approval requested and given).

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

## Decisions (Phase 1)

- **Facts come from the page JSON, then the rendered page.** Every fact records its origin in `provenance`. The DOM is
  always read too, to cross-check the JSON; mismatches are reported in `data/reports/load.json` and printed, but do not
  fail the load. Forcing `--strategy dom` reproduces identical facts on all five real pages (tested), so the fallback is real.
- **A wrong fact is worse than a missing one.** Facts the page contradicts itself on are omitted, not guessed
  (scheme `launch_date`; `lock_in` on non-ELSS pages).
- **Kept on purpose:** the tax text ("returns are taxed at 20%") and the benchmark names ("Total Return Index").
- **Sections added beyond the brief's list:** FAQ items (titled by their question, returns item dropped) and the glossary
  ("Understand terms: ..."), which exists only in the rendered HTML. The glossary is what will answer "what is exit load?".
- **Redirects must stay on the same page** (stricter than "must be on the allowlist"): a redirect from one scheme's URL to
  another allowlisted page would otherwise save the wrong content under the wrong id.
- **Failing sources are never written, and existing good files are never overwritten by a failed run.** The report is
  always written.
- **Committed vs ignored:** `data/processed/` and `data/reports/` are committed (small, derived, needed by later phases);
  `data/raw/` stays git-ignored because it holds Groww's page HTML. The processed documents do contain excerpts of Groww's
  text (FAQ, glossary), so keep the repository private.
- New contract pieces: `AMC_FACT_KEYS`; `REQUIRED_FACTS["amc"]` is now `["aum"]`; errors `FetchError` and `RobotsDisallowed`.
- New Makefile target `make discover` (`OFFLINE=1` for no network); `gate-1` also runs ruff and the discovery tests.

## Decisions (Phase 2)

- **Every chunk is measured exactly as the model sees it:** the prefix counts toward the budget and the two special tokens are
  included, so `count_tokens(text) <= 256` means nothing is truncated. Section chunks target 200 tokens.
- **Lines are atomic.** A "Label: value" line is never split; a line too long to fit alone is split into sentences, and a
  sentence still too long on word boundaries.
- **Overlap is whole units, at most 30 tokens.** If the previous chunk's last unit is longer than 30 tokens there is no
  overlap (a long last line is not repeated). The brief's "about 30-token tail" is read this way so no unit is ever cut.
- **The chunk fingerprint (`chunk_cfg_hash`) covers what shapes chunk text:** template version, the size constants, the
  embedding model name, and each fact's label and synonyms. It deliberately excludes `keywords` (they steer retrieval, not
  text), so editing keywords does not invalidate an index. **Bump `TEMPLATE_VERSION` in `ingest/chunk.py` whenever the
  text templates change.**
- **Output is deterministic:** no timestamps, sorted keys, ids in natural order (`:2` before `:10`). IDs are
  `{source_id}:fact:{fact_key}` and `{source_id}:section:{slug}:{n}`; a different title that slugs the same gets a short hash.
- **A failed run never replaces good chunks.** The report is always written; `chunks.jsonl` only when the run is clean.
- **`--check`** recomputes in memory and compares with the files, so CI (or the gate) can prove they are not stale.
- **A golden file** (`tests/fixtures/chunks_golden.jsonl`) pins the exact text of the synthetic fixtures' chunks. Any change to
  chunk text changes the embeddings, so it must be deliberate (regenerate with `UPDATE_GOLDEN=1`).
- `config/aliases.yaml` has a second block, `amc_facts`, because the AMC page's facts need their own labels (its `aum` is
  "Total AUM (as of end of last quarter)"). Unknown top-level blocks are ignored so Phase 4 can add its own.
- Committed: `data/chunks.jsonl` and `data/reports/chunks.json` (small, derived, needed by Phase 3). A test fails if they are
  stale relative to `data/processed` and the config.

## Decisions (Phase 3)

- **A rebuild never replaces a good index.** It is assembled in a staging collection, verified, and only then swapped in; a
  failed or interrupted build removes its staging collection and leaves the live index untouched. A leftover staging
  collection from a crash is replaced on the next build. Always a full rebuild, so stale entries are impossible.
- **Every chunk is verified, not 5.** The corpus is small and the cost negligible; `--sample N` (seeded) is available for
  larger corpora. Each chunk is re-embedded and queried; its own text must come back first with similarity 0.99 or more and
  with its stored metadata intact.
- **`assert_model_match` is stricter than the brief:** it checks the embedding model name, the dimension (384) and the
  distance space (cosine, because `similarity = 1 - distance` is only true there). `assert_config_match` checks that the
  index was built from chunks with the current `chunk_cfg_hash`. Phase 4's `Retriever.warm()` should call both.
- **The run refuses a stale pair of inputs:** the chunks report must say `ok`, its chunk count must equal the lines in
  `chunks.jsonl`, and its hash must equal a fresh `config_hash` (so editing labels without re-chunking is caught).
- **One embedding function for chunks and queries:** `embed_texts`, with no query or passage prefix (this model uses none).
  Phase 4 must call the same function.
- **Offline by default:** `load_model` calls `enforce_offline()` (sets `HF_HUB_OFFLINE` and `TRANSFORMERS_OFFLINE` unless
  already set). Those libraries read the switches when first imported, so **Phase 6's app must call it before importing
  them**; only `scripts/fetch_model.py` goes online.
- **The index and its report are git-ignored** (a local build artifact; the report holds a build timestamp).
  `data/chunks.jsonl` is the committed source it is rebuilt from.
- `COLLECTION` is validated in `Settings` (3 to 500 characters from `[a-zA-Z0-9._-]`, alphanumeric at both ends), so a bad
  value fails at start-up instead of halfway through a build.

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

### Phase 3 deviations from the brief

1. **Verification covers every chunk** by default (the brief says 5 seeded-random chunks).
2. **Staging and swap** instead of "delete the collection, then create it", so a failed build cannot destroy a good index.
3. **`build_index` takes `chunk_cfg_hash` as a required keyword** (the brief shows `build_index(chunks)`), because the hash
   is stored in the collection and must come from the chunks report.
4. **`scripts/sanity_retrieval.py` exits 1 below `--min-hits` (default 8)**, where the brief calls it informational, so the
   gate can use it.
5. **Extras:** `common/offline.py`, `IndexMissing`, `assert_config_match`, `--check`, the `--chunks-report` and
   `--index-report` flags (so tests never touch real reports), `make sanity`, the `COLLECTION` validation, and the
   repository-hygiene tests for `.gitignore`. `make gate-3` also runs `--check` and the sanity script.
6. **`data/reports/index.json` has more fields than the brief lists** (collection, distance space, chunk counts, what was
   verified), and is not committed.

### Phase 2 deviations from the brief

1. **The trailing-chunk merge was replaced by padding** (it could never trigger; see Findings). `MIN_TOKENS` still means
   "a trailing chunk with fewer than 20 tokens of text gets padded".
2. **The hash covers more and less than the brief says:** the brief hashed "the `aliases.yaml` facts block"; this one hashes
   labels and synonyms only (not keywords) plus the template version, sizes and model name.
3. **Extra deliverables:** `config/aliases.py` (the loader Phase 4 will extend), `common/text.py`, `--check`, `read_chunks()`,
   and `tests/{test_text,test_aliases,test_fixtures}.py` beyond the two test modules the brief names. `make gate-2` also runs
   ruff, those tests, and the `--check` re-run.
4. **`MAX_TOKENS` is a constant (256) validated against the model folder**, not read from `sentence_bert_config.json`
   (see Findings).
5. **Overlap is whole units** (see Decisions).

### Phase 1 deviations from the brief

1. **robots.txt is matched by a small RFC 9309 matcher, not `urllib.robotparser`.** The standard-library parser ignores
   the `*` and `$` wildcards, and groww.in's file uses both (`Disallow: /mutual-funds/compare/*`,
   `Allow: /mutual-funds/compare$`). A test caught this. For the five fixed URLs it made no practical difference, but a
   parser that silently misses wildcard rules would defeat the check.
2. **The optional Playwright renderer (`ingest/render.py`) was not built.** Not needed: the static HTML carries the data.
   `--strategy playwright` is accepted by the command line and refused up front with a clear message.
3. **Extra module `ingest/normalize.py`** (formatters shared by the field map and the extractor).
4. **The JSON-versus-page cross-check** and the **same-page redirect rule** are additions (see Decisions).
5. **`make gate-1` also runs ruff and `tests/test_discover.py`**, on top of the four test modules the brief lists.
6. **Manual spot-check** is listed above for you to complete; I could not do a human-eyes check.

## Parking lot

- `LLM_ROUTER` exists in settings but is not implemented in v0.1 (documented in `.env.example`).
- Add warning and error log levels when a phase needs them.
- `docs/` holds copies of `PRD.md`, `ARCHITECTURE.md` and `implementation/`; the originals remain in `/home/user`.
  Treat `docs/` as canonical from here, or keep the two in sync.
- Phase 1: the AMC page may need fact keys beyond `FACT_KEYS`; extend the contract if so.
- Phase 2 follow-ups: FAQ chunk prefixes repeat the scheme name (the question title already names it), costing about 12
  tokens each; harmless today. The glossary chunks are near-duplicates across the four scheme pages (only the prefix differs).
- **Phase 4** (the retrieval findings are in the Phase 3 log):
  - `Retriever.warm()` should call `assert_model_match` and `assert_config_match(collection, config_hash(load_aliases()))`,
    and embed every query with `ingest.embed.embed_texts` (same function as the chunks, no prefix).
  - The scheme filter is essential, not optional: cross-scheme margins can be under 0.01 (0.912 vs 0.903).
  - Fact-aware ordering is needed too: the glossary chunk can outrank the fact (0.866 vs 0.863).
  - **If a fact key is detected but the resolved scheme has no fact chunk for it, return `not_found`, not the nearest
    neighbour.** "launch date of HDFC Mid Cap Fund" scores 0.723 against the investment-objective chunk, which is wrong.
  - A threshold cannot reject other fund houses (0.53 to 0.55), or advice and performance questions that name a scheme
    (0.77 to 0.86): those are the Phase 5 router's job. Unrelated questions score at most 0.20.
  - Definitional questions ("what is exit load?") should prefer the glossary chunks and carry no scheme filter; today "What is
    an expense ratio?" retrieves a scheme's fact chunk (0.556) instead.
  - There is no single `MIN_SIM` for questions that name no scheme: a statement question scored 0.401, a legitimate "What is
    exit load?" 0.440. Tune on a larger set of negatives, and consider a stricter bar when no scheme is named.
  - Naming the scheme lifts scores from about 0.53 to above 0.8, so lead the expanded query with the scheme's display name.
  - Chunk text starts `<scheme> | <label>:`. `aliases.yaml` already has `keywords` for every fact (lowercase, unique within
    each block); Phase 4 adds the `schemes`, `amc` and `definitional` blocks and extends `config/aliases.py`.
- **Phase 6:** call `enforce_offline()` (`common/offline.py`) before importing any Hugging Face library in the app, and set
  `HF_HUB_OFFLINE=1` in `make serve`. `/api/health` can reuse `ingest.embed.check_index`. Chroma is opened in-process.
- **Phase 5:** the output validator must not treat benchmark names ("Total Return Index") or the tax text ("returns are
  taxed at 20%") as performance claims. "Statement" occurs on none of the five pages, so statement questions should end in
  `not_found`. No factsheet URL exists, so performance refusals link the scheme page. FAQ answers for NAV and AUM carry
  their own dates (e.g. "as of 05 Dec 2026"), which can differ from `scraped_at`. Reuse `common.text.split_sentences`
  (it already handles decimals, `Rs.`, `e.g.`, initials and quotes) instead of writing a second splitter. The router must
  reject other fund houses ("Expense ratio of SBI Bluechip Fund" retrieves HDFC Mid Cap's figure at 0.554) because
  retrieval will not.
- `MIN_PLAUSIBLE_HTML = 20_000` (the loader's "is this a real page" floor) may need revisiting if Groww slims its pages.

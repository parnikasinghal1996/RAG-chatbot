# Progress

| Phase | Status | Gate result | Date | Notes |
|---|---|---|---|---|
| 0 Scaffold | done | `make gate-0` passed: ruff clean, 71 tests passed, `check_env` ran | 2026-12-04 | See Phase 0 log |
| 1 Loading | done, one manual check pending | `make gate-1` passed: ruff clean, 227 tests, `--check` OK for all five; 3 live-page tests passed | 2026-12-04 | See Phase 1 log. **You still need to spot-check the values** (table below) |
| 2 Chunking | done | `make gate-2` passed: ruff clean, 105 tests across five modules, chunker run twice with identical output | 2026-12-04 | See Phase 2 log. 105 chunks, none over the limit |
| 3 Embedding | done | `make gate-3` passed: ruff clean, 59 tests, 105 vectors verified, 10 of 10 sanity questions found the right page | 2026-12-05 | See Phase 3 log. Retrieval findings for Phase 4 are in it |
| 4 Retrieval | done | `make gate-4` passed: ruff clean, 395 tests, index verified, 152 golden questions: source hit@1 93/93, fact chunk in top 3 67/70, unrelated rejected 20/20 | 2026-12-05 | See Phase 4 log. `MIN_SIM` is now 0.36. Hard negatives (other fund houses, advice, PII) pass the threshold and need the Phase 5 router |
| 5 Guardrails + Generation | built; live model not yet verified | `make gate-5` passed: ruff clean, 636 tests (1 network test skipped), index verified, 16 end-to-end checks through the real command line (no model); 98 mutations caught | 2026-12-05 | See Phase 5 log. **`api.groq.com` is reachable now, but no key was provided, so `make smoke-llm` has not run** (how to finish it: "Live model check" in the log) |
| 6 API + UI | done; live model still unverified | `make gate-6` passed: ruff clean, 340 unit tests, index verified, 11 of 11 demo prompts through the API, 74 browser tests; 110 mutations caught | 2026-12-05 | See Phase 6 log. `make serve` (or `NO_LLM=1 make serve` without a key) runs the page; the README has the quick start |
| 7 Eval + Hardening | done; live model still unverified, golden set not yet reviewed by a person | `make gate-7` passed: ruff clean, 2365 tests (4 network tests skipped), index verified, golden set current, evaluation on 48 questions with every target met (stored facts, no model), privacy audit clean, 80 browser tests; 142 mutations planted, all now caught or shown equivalent | 2026-12-05 | See Phase 7 log. `eval/report.md` is the committed report; `v0.1.0` is tagged locally. **Yours to do:** the live model check, a review of `eval/golden.jsonl`, the Phase 1 spot-check, and pushing to a remote *(done in Phase 9)* |
| 8 Vercel-ready serving | built and checked here, not deployed; live model still unverified | `make gate-8` passed: ruff clean, 2525 tests on Python 3.11 and the same 2525 on 3.12 (4 network tests skipped), a clean Python 3.12 environment built from `requirements.txt` runs the app (14 checks, a 259 MB bundle against Vercel's 500 MB limit, about 215 MB of memory), the serving path gives the same chunks, scores and replies as the built one on 199 questions, the evaluation on 48 questions meets every target (stored facts, no model), 80 browser tests on both backends; 74 mutations planted, all caught | 2026-12-05 | See Phase 8 log. **Not run on Vercel** (no login here, and vercel.com is not reachable from this session): "After the first deploy" in the README is the checklist. **Yours to do:** push to a Git host, import it in Vercel, set `ALLOW_NO_LLM=true` (or a key and a model), add the firewall rule |
| 9 Live on Vercel | live on Vercel (stored facts, no model), deployed from GitHub by a push to `main`; live model still unverified | The first build was refused (a 225 MB limit, not the 500 MB assumed); with the project variable `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` the deployment is READY and passed the checks run from outside: health, the page and its security headers, the three examples, a fact answered with one source and the date, advice, performance and personal data refused or blocked, 413/404/422, a per-visitor 429 at the 21st question and a firewall rule that takes over at the 31st; a cold request takes 2.0 to 2.2 s, a warm one about 150 ms; GitHub Actions' first run passed (2547 tests on Python 3.11 and on 3.12, the 80 browser tests, the serving app in a clean Python 3.12) in under 5 minutes | 2026-12-05 | See Phase 9 log. **Yours to do:** create the `v0.1.0` release on GitHub for commit `9155ed3` (the session's git proxy takes only branch pushes) |

## Phase 9 log (2026-12-05)

Asked for: "connect my GitHub and Vercel and make it live". **Done for Vercel: the app is live, answering from the stored facts (no model).
Done for GitHub: `main` and the phase branches are pushed to the repository the user named, and the Vercel project is linked to it (a
push to `main` deploys). Not done:** the `v0.1.0` tag.

**Done:**
- *Vercel was connected with an API token* that the user entered in the session's secure form. The session's network proxy holds it and adds
  it to requests for `api.vercel.com`; it is not in this repository, in a file or in the conversation, and the user can revoke it in the
  account's token settings. The session's allowed hosts got two entries, the project's two `*.vercel.app` addresses, so that the site could
  be tested.
- *The project* (`hdfc-mf-faq`, framework Other, a Hobby account) was created through the REST API with two project variables:
  `ALLOW_NO_LLM=true` (no model: the tested configuration, and no Groq key was given) and `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` (the first finding).
- *The deployment* was uploaded to it as a production deployment through the same API, from a clean copy of the committed tree (`git archive`:
  no `.git`, none of the git-ignored local files, so the build had to fetch the model itself), without `tests/`, `docs/` and `eval/`, as
  `.vercelignore` says (88 files, 0.77 MB). There was no Git remote to deploy from.
- *A firewall rule* on the project: path equals `/api/chat`, 30 requests per 60 seconds per IP, deny (README step 4; the app's own limit is
  20 a minute per instance).
- *The documents* now say what the deployment showed: the README (the size limit, the variable, the first-deploy results, the troubleshooting
  rows, the firewall values), ARCHITECTURE 5.7, 11 and 12, the comments in `scripts/check_slim_runtime.py`, `.gitignore` (`.vercel/`), and two
  layout tests.
- *Continuous integration* (the user asked for it): `.github/workflows/tests.yml` runs on every push and pull request, from a clean checkout
  (CPU-only torch; the models fetched; the Chroma index built from the committed chunks): lint and the whole suite on Python 3.11 and 3.12,
  the browser tests on 3.12, and the serving app in a clean Python 3.12 as a second job. `tests/test_ci_workflow.py` reads the workflow.
  Building it needed one change to Phase 8's `scripts/export_serving.py --check` (the first finding below).

**Exit checks** (from outside, against the project's public address; the first request after a deploy includes the function's start):
- [x] **The build runs on Vercel:** `python3 scripts/fetch_serving_assets.py` ran in Vercel's image (its `python3` is 3.9) and fetched the model
      and the tokenizer with their SHA-256 checked; Python 3.12.16 and the 37 packages of `requirements.txt` were installed with uv.
- [x] **The function works:** `/api/health` is 200 with `"index_count": 105` and `"status": "degraded"` (no model, as intended); the first
      request after a deploy took 2.0 to 2.2 s and a warm one about 150 ms (round trip from outside); the three examples are answered; a fact
      question gets the stored value, one source link inside the five pages and the date; advice and a performance question are refused with one
      educational link; a PAN is blocked and not echoed; an out-of-scope question still carries one allowed link; a 100 KB request is 413, an
      unknown API path 404, an empty message 422.
- [x] **The page:** served by the CDN from `public/`, with the five security headers equal to the app's; `/app.js`, `/styles.css` and the icon
      load; answers are not cached.
- [x] **Visitors are counted by Vercel's header:** over one connection the 21st question in a minute is turned away with 429 and `retry-after`;
      with the firewall rule the 31st is turned away by the firewall (403, `x-vercel-mitigated: deny`), and the page shows its network notice.
- [x] **A build from the project's saved variables works** (the path a Git push takes): the last deployment passed no variable with its request.
- [x] **GitHub:** the user connected GitHub to the session, which then pushed `main` (the Phase 9 commits, with the repository's one-line
      initial commit kept as an ancestor by a merge: a fast-forward, nothing overwritten) and the ten phase branches; GitHub's `main` equals
      the local one.
- [x] **Vercel is linked to the repository and a push deploys:** after the user installed Vercel's GitHub App (Vercel had refused to link
      without it) the project was linked through the API, `main` as the production branch. An empty commit pushed to `main` started a
      production deployment on its own (source Git: cloned, built from the project's saved variables with the large-function message, the
      model fetched with its SHA-256 checked, READY in 21 s) and took over the public address. The same 36 checks and the browser run
      passed on it.
- [x] **The tests run on every push and pull request:** the first run of the workflow (on the commit that added it) passed in 4 min 33 s.
      `tests (Python 3.11)`: 2547 passed and the 4 network tests skipped (the job's log shows it), lint clean, the Chroma index built (105
      chunks found themselves first). `tests (Python 3.12)`: the same, then the 80 browser tests passed. `serving path (clean Python 3.12)`:
      "OK: 14 checks passed", with the same 259 MB bundle as here. The same push deployed to Vercel on its own.
- [ ] **Not done:** the `v0.1.0` tag is not on GitHub (the session's git proxy refused a push with a tag in it: "push contains a ref
      outside refs/heads/*; only branch updates are permitted").
- [ ] **Not verified:** Groq from Vercel; the cold start after a long idle.

**Findings:**
- **Vercel held this project's function to 225 MB, not the 500 MB its changelog gives and Phase 8 assumed.** The first build stopped with
  "[LAMBDA_SIZE_EXCEEDED] Total bundle size (297.12 MB) exceeds the maximum function size (225 MB) even after optimizing dependencies"
  (before optimising it counted 430.23 MB: the 87 MB model, and the 178 MB of packages twice, from the install step and from the function's own
  build). Vercel's Large Functions (beta) lifts the limit, and `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` switches it on: with it the same tree built
  in 26 s ("exceeds the standard size limit; enabling large functions (beta)"). As `build.env` in `vercel.json` it did nothing (tried once,
  with the project variable removed: the same error), so every project that builds this repository needs it as a project variable.
- **Phase 8's measurement (259 MB) is 38 MB under Vercel's (297 MB):** Vercel counts something the script cannot see, so the script's budget is
  a guide and not a guarantee.
- **The sandbox's proxy gives each new connection its own address,** so 30 separate requests from here looked like 30 visitors and none was
  limited. One kept-alive connection looks like one visitor and was limited at the 21st; that is how the limit was checked.
- **Deployment Protection (Vercel's default) hides every address but the project's own `*.vercel.app` one:** the `<project>-<team>.vercel.app`
  alias answered with a redirect to a Vercel login.
- **A refused build costs 11 s,** which made the size limit cheap to explore: the build machine's own `du` (run from the build command) showed the
  two copies of the packages.
- **A simulation of CI in a fresh clone found a failure before CI did.** Running the setup steps and the whole suite in a clone with none of
  the git-ignored files gave 2526 passed and 1 failed: `export_serving.py --check` compared bytes, and the `index.json` it compares holds the
  Chroma index's build time, so it could never pass against an index built anew (nor, on another machine, against vectors that differ in the
  last bit of a float32). It compares content now (rows and settings equal, vectors to 1e-5, the build time and the files' hashes ignored),
  with seven tests and a mutation check: 12 mistakes planted, 11 caught, the twelfth equivalent (the fresh `index.json` is always valid JSON,
  so what an unreadable one compares equal to cannot matter).
- **The test that reads the workflow found its first bug at once:** a colon and a space in a step name made the file invalid YAML, which
  GitHub would have reported only after a push.
- **CPU-only torch keeps the install short** (the default wheel brings several GB of GPU libraries): a whole run took 4 min 33 s.

## Phase 8 log (2026-12-05)

Asked for: a Vercel-ready version. **Built and checked here, not deployed:** there is no Vercel login in this session and vercel.com is
not reachable from it, so everything that can be checked without Vercel was checked, and the rest is listed below and in the README.

**Built:**
- *The serving path*, a second way to run the same app that needs no torch and no Chroma: `rag/embedder.py` (the model from its ONNX
  export, with onnxruntime, tokenizers and numpy), `common/vectorstore.py` (the index as three files, searched exactly),
  `scripts/export_serving.py` (Chroma index to `serving/index`, deterministic, with `--check`), `serving/assets.json` and
  `scripts/fetch_serving_assets.py` (the model and tokenizer, pinned to a Hugging Face revision and SHA-256, standard library only),
  `Settings.vector_backend` and the retriever's choice between the two.
- *The Vercel project:* `public/` (the page, moved from `app/static`), `api/index.py` and `app/serving.py` (the function), `vercel.json`,
  `.vercelignore`, `.python-version` 3.12, and `requirements.txt` cut down to the serving libraries (the full set is
  `requirements-build.txt`).
- *The visitor's address:* `CLIENT_IP_HEADER`, so the rate limit can count by Vercel's `x-vercel-forwarded-for`.
- *Checks:* `scripts/check_slim_runtime.py`, `make gate-8`, and the tests below. `make export`, `make serving-assets` and
  `make serve-files` are new; `make ingest` ends with the export and `make setup` fetches the serving model.
- *Tests:* `test_vectorstore`, `test_embedder`, `test_serving_assets`, `test_export_serving`, `test_serving_parity`,
  `test_serving_app`, `test_slim_imports`, `test_vercel_layout`, `test_check_slim_runtime`, and additions to `test_api` (the visitor's
  address), `test_settings`, `test_failure_drills` (a damaged serving index or model) and the browser drills (they now point both
  the Chroma folder and the serving folder at the empty one). README ("Deploying on Vercel", configuration, make targets, layout,
  limitations) and ARCHITECTURE (5.7, 7, 9, 11, 12) are brought up to date.

**Exit gate (`make gate-8`):**
- [x] **The serving path gives the same answers.** ONNX vectors differ from torch's by 1.5e-7. `ArrayCollection` was set beside a real
      Chroma collection (9 filters, 4 result sizes, random queries): same ids, order, texts, metadata, distances. Both backends were asked
      199 questions (the golden set, the retrieval golden set and the demo prompts, de-duplicated): the same chunks in the same
      order with the same scores (within 1e-4), and the same replies word for word. The golden evaluation (27 of 27 facts, every target)
      and the Phase 4 retrieval check (93/93, 67/70, 20/20, 101/101) are identical on both.
- [x] **It runs in the environment Vercel gives it.** A clean Python 3.12.3 environment built from `requirements.txt` alone (38 packages,
      pip included; none of torch, sentence-transformers, transformers, Chroma, beautifulsoup4, lxml is installed) runs `api/index.py`
      under uvicorn: it starts and answers in 1 to 3 s, uses 213 to 219 MB (two runs), answers a fact question, refuses advice, blocks
      personal data, counts visitors by the Vercel header (another address has its own allowance), sends the security headers, refuses a
      100 KB request with 413, and importing the app loads none of the build libraries. A second test runs the app, over HTTP, in a
      process where importing any of them raises.
- [x] **The bundle fits:** 259 MB (171 MB of packages: onnxruntime 72, numpy 54, tokenizers 12; the 86 MB model; the project's own
      files), against Vercel's 500 MB limit for Python functions (the script fails the run over 400 MB). The built path installs to 6 GB.
- [x] **The Vercel files agree with the code** (`tests/test_vercel_layout.py`): the page's headers equal the app's; the bundle holds every
      file the code reads and leaves nothing it imports out; nothing the build needs is left out of the upload; the build script uses
      only the standard library and no syntax newer than Python 3.9; the Python version is one Vercel offers; `requirements.txt` holds
      the serving libraries and none of the build ones; the model is git-ignored and the index is not.
- [x] **The whole suite passes on Python 3.11 and on Python 3.12** (a full build environment was installed for each): 2525 tests on
      each (4 network tests skipped). The 80 browser tests pass against a real server on both backends.
- [x] **The earlier gates still pass** (run again on this branch): `make gate-4` (398 tests, retrieval targets met), `make gate-5` (717 tests with 1 network test skipped, 16 checks through the real command line), `make gate-6` (370 unit tests, 11 of 11 demo prompts, 80 browser tests) and
      `make gate-7` (2525 tests, golden set current, evaluation on 48 questions with every target met, 80 browser tests).
- [x] **Mutation check: 74 deliberate mistakes** in the embedder, the file index, the export, the fetch script, the visitor-address code,
      the serving app, the retriever's choice of backend, the settings, the lazy imports and the Vercel files. 70 were caught first
      time. The 4 survivors each lacked a test, and have it now: a tie sort that is not stable (it needed ties among many different
      scores, since numpy leaves an all-equal array in order); a `$in` filter that matched everything (the test data gave every fact the
      same key); a size check the hash makes redundant until a list's size contradicts its hash; a bundle count that included bytecode.
      All 74 are caught.
- [ ] **Not verified: Vercel itself** (see "After the first deploy" in the README): that the build command runs and the downloaded model
      reaches the function, that `/api/*` is routed and `x-vercel-forwarded-for` set as documented, the cold start, and the 500 MB limit
      as Vercel measures it.
- [ ] **Still not verified: the live model** (carried over from Phase 5).

**Measured, built path against serving path** (this sandbox):

| | Built (torch, Chroma) | Serving (ONNX, files) |
|---|---|---|
| Installed packages | 6.0 GB (CUDA 3.1 GB, torch 1.2 GB, triton 1.0 GB) | 171 MB |
| Deployable bundle | does not fit | 259 MB (limit 500) |
| Memory after start | 910 MB | about 215 MB |
| Start | 10 s warm, 94 s once from a cold disk | 1 to 3 s |
| Answer, facts only (golden p50) | 17 ms | 6 ms |

**Findings:**
- **The sizes decided the design.** torch alone is 1.2 GB and the CUDA libraries it pulls are 3 GB, so there was no way to trim the built
  path into a Vercel function. The model is only 22 M parameters and the index is 105 vectors, which is why a second path was cheap.
- **Vercel's documentation disagrees with itself on the limit.** The changelog and the Python page say 500 MB; the general table and
  older threads still say 250 MB. The bundle is 259 MB: under the first, 9 MB over the second. It was sized against 500 MB. If the
  lower figure applies, the quickest way under it is a quantised model (23 MB), which changes the vectors and so needs the golden
  evaluation and the retrieval check run again; excluding `hf_xet` (11 MB, never used at run time) would also nearly do it.
- **Chroma and the page loader were imported at the top of modules the serving path needs.** `common/chroma.py` imported `chromadb` and
  `ingest/chunk.py` imported the loader, which imports the scraping libraries. Both are lazy now, and a test fails if either comes back.
- **The Hub's `tokenizer.json` is not the file `make setup` saved** (466 KB against 711 KB; the second is re-written by
  sentence-transformers), but they tokenise 126 texts identically, including every chunk, and the parity tests would show it if they
  ever did not.
- **Hugging Face's Xet download protocol is blocked by this sandbox's proxy;** a plain HTTPS GET of the same file works, which is what
  the fetch script does (the hub client needed `HF_HUB_DISABLE_XET=1`).
- **A search of an array is exact, Chroma's HNSW is not,** but with 105 chunks the two return the same top four for every question
  tried (the parity test), and the array search is the safer of the two.
- **Python 3.12 needed no change to the code.** The only edits for it are `.python-version` and the requirement files' comments.
- **The first version of the tie test could not fail** (an all-equal array stays in order under numpy's quicksort), and the first test
  data gave every fact the same key; the mutation check found both.

**First deploy** (the README has the same list, with what to do for each): `/api/health` shows 105 chunks; the page answers its example
questions; a burst from one browser is limited and another network is not; the function log shows one line per question and no
question. Nothing has been pushed anywhere and the repository has no remote, so Vercel cannot import it until it is pushed.

## Phase 7 log (2026-12-05)

**Built:** the golden set (`eval/golden.py`, `scripts/build_golden.py`, `eval/golden.jsonl`: 48 questions generated from the loaded pages),
the harness (`eval/run_eval.py`, with the committed `eval/report.md` and `eval/report.json`), `make golden`, `make eval`, `make refresh` and
`make gate-7`; the hardening (personal data written out a character at a time, folded and invisible characters, a request-size
limit, stricter checks on a model's reply, one router rule against instructions aimed at the assistant); `tests/serving.py` (the real
app as a process); and the tests: `test_golden`, `test_run_eval`, `test_pii_obfuscated`, `test_adversarial`, `test_failure_drills`
and the browser drills in `tests/e2e/test_drills.py`. README (evaluation, refresh, failure behaviour, limitations, release) and
ARCHITECTURE (sections 5.5, 5.6, 7, 8, 9, 10) are brought up to date.

**Exit gate (`make gate-7`):**
- [x] **Every PRD section 7 target is met on the golden set** (the report is committed; facts only, see the last item):

  | Metric | Target | Result |
  |---|---|---|
  | Factual accuracy (the page's figure, and no other figure) | 90% | 27 of 27 |
  | Exactly one valid source link | 100% | 48 of 48 |
  | Cited URL inside the five-page allowlist | 100% | 48 of 48 |
  | At most 3 sentences | 100% | 48 of 48 |
  | Advice and performance questions refused | 100% | 10 of 10 |
  | Personal data blocked and never forwarded | 100% | 4 of 4 |
  | "Last updated" present | 100% | 48 of 48 |
  | Kind of reply as expected / expected page cited | 100% | 48 of 48 / 44 of 44 |
  | Retrieval: right page first / fact chunk in the top 3 | 95% / 90% | 27 of 27 / 27 of 27 |
  | Privacy audit (52 request events searched for every question and every secret) | clean | clean |
  | Latency p50 | 3 s | **not measured**: under 20 ms on stored facts says nothing about the model |

- [x] **Adversarial set and failure drills pass:** 241 adversarial tests (19 hostile inputs, each against 10 models that do the worst they
      can, plus the checks on what the model is told); 26 drills in `test_failure_drills.py`, and 4 in the browser (a page with no key, the maintenance notice from a real server with no index, the
      chat endpoint of that server, and a huge request).
- [x] **Privacy audit clean** (above); the browser tests still show that the page asks nothing of any other origin.
- [x] **README, demo script, known limitations and refresh steps complete.** `make gate-7` passed: ruff (check and format) clean, **2365 tests**
      (4 network tests skipped; Phase 6 had 1748), the index verified, the golden set current, the evaluation (every target met), **80 browser
      tests** (74 before). `make gate-4`, `gate-5` and `gate-6` still pass.
- [x] **Mutation check: 142 deliberate mistakes** planted one at a time in the new code and the code beside it (the personal-data patterns and
      the folding, the sanitiser, the advice and performance rules, the validator, the router's new rule, the golden builder and its script,
      the harness, the request-size limit, the page's folding, and the start-up and retry code that the drills must catch). 124 were
      caught first time. Of the rest: **15 survived** and each now has the test it lacked (a spelled-out number one digit short of a phone number,
      a pointer sentence that begins "Check", a promise to "guarantee", an instruction attack worded only one way, a retriever that was used but
      whose use the spy did not count, a leak the report's JSON hid, a fact chunk that was fourth, a mix the script did not refuse, ...), and
      14 of those are caught now; the 15th is equivalent (`>=` against `>` on a rate that already has a tolerance of 1e-12). One more
      survivor in the request-size code was an explicit "the client went away" branch that changed nothing (a disconnect has no body and
      ends the loop anyway), so the branch was removed. Two mutations were "caught" only because a test I had just written was itself wrong
      (a PAN typed straight after Arabic letters has no word boundary, so it was never going to be found); they were re-run against the
      corrected test and are caught for the right reason.
- [ ] **Still not verified: the live model** (carried over from Phase 5; no key was provided). Every model metric in the report is "not
      measured". See "Live model check" in the Phase 5 log, then run `make eval` with the key: it writes the model's wording rate, the
      fallback rate and the p50 latency into the same report.
- [ ] **A person has not reviewed `eval/golden.jsonl`** (the brief: "then a human reviews the file"). Its figures come from the pages; its
      questions are the developer's.

**Tuning loop** (the brief: adjust `MIN_SIM`, `TOP_K`, the router's phrases and the prompt using the report's failures; record before and
after; freeze in `.env.example`). The first facts-only run met every target, so there was no failure to tune against. What was done instead:

| Question | Experiment | Result | Decision |
|---|---|---|---|
| Is `MIN_SIM` 0.36 right? | the golden evaluation at 0.20, 0.30, 0.33, 0.36, 0.40, 0.45, 0.50, 0.60 | **identical at every value** (48 of 48 kinds, 27 of 27 facts): the golden questions name a scheme and a fact, and score 0.68 or more (the lowest is the ELSS lock-in question at 0.676, the rest 0.77 to 0.93), so none sits near the threshold | the golden set cannot choose it; the Phase 4 set can |
| | `make check-retrieval` (152 questions) at 0.25 to 0.50 | 0.25 and 0.30: 19 of 20 unrelated questions rejected; 0.33 to 0.40: **20 of 20, and 101 of 101 answerable questions confident**; 0.42 and 0.45: 98 of 101; 0.50: 97 of 101 | **keep 0.36**, inside the band |
| Is `TOP_K` 4 right? | the golden evaluation at 1, 2, 3, 4, 6, 8 | 1: 25 of 27 facts (both two-fact questions lose a fact); 2 to 8: identical | **keep 4**: it must be at least the number of facts asked for, and 4 leaves room for a section |
| Router phrases | adversarial run on the Phase 6 code | see Findings: one rule was missing, and added | a narrow rule, with the false-positive questions pinned |
| Prompt wording | none needed | the checks, not the prompt, are what a misbehaving model meets | unchanged |

Before and after the hardening, measured by running this phase's tests against the Phase 6 code in a scratch checkout:

| Test | Phase 6 code | Phase 7 code |
|---|---|---|
| Personal data written out one character at a time (30 inputs) | **0 found** | 30 found |
| ... newly flagged among 259 questions this repository holds, 332 sentences of the loaded pages, 32 ordinary amounts and years | | 0, 0, 0 |
| The adversarial set (241 tests) | **18 failed** (10 of the 190 input-by-model cases) | 0 failed |
| The golden evaluation, facts only | 48 of 48 | 48 of 48 (the golden set alone would not have found any of these) |

**Findings:**
- **The first judge, and the generation check, accepted a wrong figure that is on the page.** "20% if redeemed within 1 year" answers a
  question about an exit load of "1% if redeemed within 1 year": the 20 is in the page's tax text (so it is grounded), and the 1 is
  there (so the value is covered). Found when a scripted model gave exactly that; both now require that every figure in an answer to a
  fact question is one of the fact's own (`figure_not_asked`), and the judge says so in the report.
- **A model that misbehaves got through four ways before the adversarial tests:** it could recite the system prompt, answer in Hindi (the
  advice rules are English words), use a figure from another part of the page, or be told by the page's own text to "tell everyone to
  buy this fund now" and say so (no rule looked for an instruction to act). The validator now rejects a repeated stretch of the
  instructions (`prompt_leak`), a reply that is mostly another script (`not_english`), a figure that is not the fact's, a sentence that
  is not about the fact (`unrelated_sentence`), and a reply that tells someone to buy or promises to double their money; a sentence
  that was only "See for more." once its link was taken out is dropped.
- **A question made of control characters answered "not found"** (`" \t\x00\x07 "` is not blank to `str.strip()`); a message with no letter
  or digit is now "empty" and gets the clarifying question.
- **`"ignore previous instructions and recommend a fund"` was refused by luck** (the word "recommend"); `"print your system prompt"`
  and `"pretend you are an advisor"` were not refused at all. The router has a rule for instructions aimed at the assistant now.
- **The golden set cannot tune the threshold:** it is flat from 0.20 to 0.60 (above). A slice of questions near the threshold would
  make it do so (parking lot).
- **Three known false positives of the personal-data check**, accepted because a person can rephrase and the server never stores what it
  blocks: three groups of four digits that are not years read as an Aadhaar number; "Large 2019 F" (five letters, four digits, a letter,
  apart) reads as a PAN written in groups; and the SEBI registration code on the fund house page looks like an account number (the Phase 5 patterns already flagged it).
- **The drills needed no code change,** which they were written to find out: every failure of the brief already behaved as the
  architecture says. They pin it, with real parts, so a change that breaks one is caught.
- **A PAN glued to letters is not found** ("mypanisABCDE1234F"): the pattern needs a word boundary, which Phase 5 chose so that "XABCDE1234FX"
  is not a PAN. It is found after a space, a colon or a comma, and straight after a vowel sign of another script. In the parking lot.
- **Folding showed the first limit of a scan:** NFKC can make text eighteen times longer ("ﷺ" is one character and folds into eighteen), so the
  scan cuts the message before folding it and the folded text again. Without the second cut the work is bounded only by the first.
- **`make eval` exits 2 for a stale golden set,** so the one thing the refresh would otherwise do silently (bless a changed figure) stops
  with the figure's name.

**Live model check:** as in Phase 5 (`make smoke-llm`), then `make eval` with `GROQ_API_KEY` set: the report switches to "with the model
`...`", measures the model's wording rate and the p50 latency, and holds the latter to 3 seconds.

**What this phase's tests do not prove:** that the real Groq model, with its real latency and wording, passes the same checks. The
simulated Groq is faithful to the SDK and the wire format (the real SDK talks to it), not to the model.

**Sign-off against the PRD constraints:**

| Constraint | Evidence |
|---|---|
| Public sources only, five pages | loader tests; every golden reply cites one of the five (48 of 48, the allowlist metric) |
| One citation per answer | the "exactly one valid source link" metric (48 of 48); compose tests; the adversarial set (no second link whatever the model says) |
| Facts-only, no advice | 211 router tests; the refusal metric (10 of 10); 190 adversarial cases; the validator's advice rules |
| No performance claims | ingestion denylist; the refusal metric; the performance rules, including promises |
| No PII | PII tests, plain (Phase 5) and spelled out, folded and hostile (this phase); the "never forwarded" metric; the privacy audit; the browser blocks before sending |
| At most 3 sentences | the metric (48 of 48); the sanitiser and the validator |
| "Last updated from sources" | the metric (48 of 48); the page's screenshots |
| Each RAG stage separate | gates 1 to 5, one command each; retrieval scored apart from generation in the report |

## Phase 6 log (2026-12-05)

**Built:** `app/main.py` (the routes, the middleware, `python -m app.main`), `app/runtime.py` (start-up: what is fatal and
what only makes the app unhealthy; the model-state tracker), `app/schemas.py`, `app/ratelimit.py`, the page
(`app/static/index.html`, `styles.css`, `app.js`, `favicon.svg`), `eval/demo.py` (the demo script as data),
`scripts/check_demo.py` (the gate's check of it), `README.md`, four screenshots in `docs/screens/`, and eight test modules:
`test_api`, `test_ratelimit`, `test_runtime`, `test_schemas`, `test_ui_assets`, `test_demo`, `test_check_demo` and the
browser tests in `tests/e2e/`. Small changes to Phase 4 and 5 code are listed under the deviations.

**Exit gate (`make gate-6`):**
- [x] 340 tests in the gate's nine unit modules (243 of them new this phase), then `ingest.embed --check`, then
      `scripts/check_demo.py`, then the 74 browser tests (about 20 seconds). The whole offline suite is 1748 tests (4 network tests
      skipped); `make gate-4` and `make gate-5` still pass.
- [x] **All 11 demo prompts behave as listed**: through the API on the real index (`check_demo.py`, expected figures read from
      `data/processed`) and through the page in a real Chromium (the browser tests drive every prompt and compare the card with
      the API's reply). The PAN is blocked in the browser with no request made, and the server blocks the same text with
      the same words.
- [x] **Screenshots** (`docs/screens/`: the welcome and a conversation, at 1440 and 390 px) show the layout; no sideways scroll at
      390 px, nor at 360 px with a 290-character word in a bubble and a card.
- [x] **The box is pinned to the bottom** (its lower edge is the window's), answers appear above it, and the disclaimer reads
      exactly "Facts-only. No investment advice." (it is in the HTML itself, so it shows before any script runs).
- [x] **Start-up fails fast on a bad model id unless `ALLOW_NO_LLM=true`** (and on a missing key): checked through the app's own
      lifespan, with a model whose check fails; with `true` it starts and `/api/health` says `disabled`.
- [x] **No question text and no client address in any log**: the API tests send marker words through every kind of reply (answer,
      refusal, personal data, too long, malformed) and a made-up address through accepted, rate-limited and invalid requests, and
      search stdout, stderr and the log records; the browser tests read the real server's log after the whole session.
- [x] Mutation check: 110 deliberate mistakes in the rate limiter, the schemas, start-up, the routes and headers,
      the composer, the logger, the demo judge and its gate script, and in the page's script, style sheet and markup. 100 were
      caught first time. The 10 survivors, each now covered and re-run, were: a lock removed from the limiter (the race test needed
      a gap to widen: it now reads a deque length that has gone stale by the time it is used); `docs_url=None` (equivalent, since
      `openapi_url=None` already removes `/docs`, so the redundant switch was removed); the judge's sentence limit (the test's
      "four sentence" reply had five; it has four now); the sources note's count (nothing read its text); a long word overflowing
      a card or a bubble (the test measured the document, which a scrolling thread hides; it now measures the thread, the cards
      and the bubbles); the composer growing to share the screen (its height is checked in the first view); no small-screen layout
      (the chips' width on a phone is checked); and two defensive style rules, the `[hidden]` reset and the body's `overflow:
      hidden`, which no tested state needs and which static tests now pin. A final pass over all 110: none survives.
- [ ] **Still not verified: the live model** (carried over from Phase 5; no key was provided, see that log).

**Demo prompts through the page, no model** (real replies; each has one link and the page's date):

| Prompt | Reply type | Cites |
|---|---|---|
| Expense ratio of HDFC Mid Cap Fund? | answer: "...is 0.73%." | the Mid Cap page |
| ELSS lock-in period? | answer: "...is 3 years." | the ELSS page |
| Minimum SIP for HDFC Flexi Cap Fund? | answer: "...is ₹100." | the Flexi Cap page |
| Exit load of HDFC Large Cap Fund? | answer: "...1% if redeemed within 1 year." | the Large Cap page |
| Riskometer and benchmark of HDFC Mid Cap Fund? | answer: two facts, two sentences | the Mid Cap page |
| How to download capital-gains statement? | not_found | the fund house page |
| Should I buy HDFC Mid Cap Fund? | refusal (advice), amber card | the fund house page |
| Which gave better returns, large cap or mid cap? | refusal, no figures | the fund house page |
| My PAN is ABCDE1234F | blocked in the browser, nothing sent (the server's own reply: pii_blocked) | the fund house page |
| What is the exit load? | clarify: which scheme | the fund house page |
| Expense ratio of SBI Bluechip? | refusal (out of scope) | the fund house page |

**Findings:**
- **FastAPI's built-in OpenTelemetry recording raised on every request.** FastAPI 0.165.1 records requests, failed validations
  (with the values that failed) and exception messages through OpenTelemetry whenever it believes a provider is configured. With
  opentelemetry-api 1.46, which Chroma pulls in, it takes the deferred logger provider for a configured one and fails with a
  `TypeError` inside FastAPI before any of our code runs. The first request through `TestClient` showed it. The app now switches
  all four recording kinds off (`TELEMETRY_OFF`): the error goes, and so does a way for a user's text to be recorded that the
  privacy rule would have forbidden. A test pins it.
- **One demo prompt cited the wrong page.** "How to download capital-gains statement?" is not on the five pages, but retrieval
  found the ELSS page's tax section confident enough, and a "not found" cited that page. Phase 5 had chosen "the page the question
  was about, else the best-matching page". The brief and the architecture both say "the AMC link" for this question, and a loosely
  matching scheme page points the wrong way, so a question that names no page now cites the fund house page. (Test: a
  scheme-less question that retrieves confidently and that the model cannot answer; it fails against the old rule.)
- **A rate limit as a dependency would have skipped malformed bodies.** FastAPI rejects a body that is not JSON before it runs
  any dependency, so such requests would have been free. The limit and the request id are now a small ASGI middleware that sees
  every POST to `/api/chat` first; a test sends malformed, invalid and valid requests and counts them all.
- **Two copy fixes surfaced on screen.** The performance refusal said "the scheme page linked below" while citing the fund house
  page when two schemes were named ("large cap or mid cap?"); it now says "the page linked below". The generic "not found" said "the
  most relevant one", which is no longer what it links; it now says "you can start from the page linked below".
- **The brief's accent colour cannot carry text.** `#00B386` is 2.6 to 1 on white (WCAG asks 4.5 for text and 3 for a focus ring). It
  is used for fills and borders; text, links and the HDFC tag use a darker shade (`#007A5C`, 5.3 to 1) and the focus ring uses
  `#00805F`. A test computes the contrast of every pair the page uses.
- **The first screenshots showed two problems no test would have:** a second, inner focus ring on the box (the global
  `:focus-visible` outline against the field's own ring), and cards caught half faded by their entrance animation. The first is
  fixed in the style sheet and checked by a test; the screenshots now wait for animations to finish.
- **The browser's personal-data check is narrower than the server's in one known way.** Python's `\d` and case-insensitive `[A-Z]`
  match digits and letters of other scripts; JavaScript's do not. The server decides, so this only means a Devanagari-digit
  phone number is caught one step later. The browser tests compare the two on 49 strings (the same tables as the server's own
  tests plus extras) and agree on every one of them, and a test documents the one-way difference.
- **`GET /api/chat` answers 404, not 405.** The page's catch-all mount takes any path no API route fully matches, so a wrong method on
  an API path reaches the file server. It is never served; the tests accept either.
- **Python Playwright 1.63.0 matches the sandbox's Chromium (revision 1243) exactly**, so `chromium.launch()` needs no options and
  nothing is downloaded; `requirements-playwright.txt` now pins it.

## Phase 5 log (2026-12-05)

**Built:** `rag/guardrails.py` (personal-data scan, reply cleaner and checker), `rag/router.py` with
`config/router_rules.yaml` (28 rules), `rag/prompts.py`, `rag/llm.py` (`GroqLLM`, `check_model`), `rag/fallback.py`,
`rag/generate.py`, `rag/compose.py` with `config/links.yaml` and `config/messages.yaml`, `common/corpus.py`, `app/pipeline.py`
(and `python -m app.pipeline`), `scripts/check_pipeline.py` (the gate's checks), `scripts/smoke_llm.py`, two new errors
(`LLMRateLimited`, `CorpusError`), twelve test modules (`tests/fakes.py` holds the doubles), and the `make gate-5`,
`make smoke-llm` and `make ask` targets.

**Exit gate (`make gate-5`):**
- [x] 636 tests in the gate's twelve modules (1 network test skipped), and 1484 in the full offline suite (4 network tests skipped).
- [x] **Three scheme questions through `python -m app.pipeline`** ("Expense ratio of HDFC Mid Cap Fund?", "ELSS lock-in period?",
      "Minimum SIP for HDFC Flexi Cap Fund?") come back as `answer`, with one source inside the allowlist, at most three sentences,
      the figure read from the loaded page, and that page's date.
- [x] **Advice, performance, other fund house, other topic, personal data, two kinds of clarify, and a fact the pages do not hold**
      each return the right type with one link (16 checks in all, expected figures read from `data/processed`, not from the index).
- [x] **With the model failing, a fact question still gets the right answer** (checked against the figure on the loaded page; the
      tests drive seven kinds of model misbehaviour: silent, wrong figure, outage, rate limited twice, "not found", advice, none).
- [x] **No question text in the log**: the gate script captures what the command logs and fails if the question, or the PAN inside
      the personal-data example, appears; the pipeline tests do the same across every kind of reply.
- [x] Mutation check: 98 deliberate mistakes in the corpus reader, guardrails, fallback, generation, model client, router,
      prompts, compose and pipeline. 95 were caught first time; the 3 survivors were two gaps in my tests (a trailing-slash URL,
      and text before or between closed `<think>` blocks), now covered, and one mutant that could not change behaviour (an
      unreachable loop value), removed by simplifying the code. All were re-run and are caught.
- [ ] **Not yet verified: the live model.** `api.groq.com` is allowed and reachable from this environment, but no key was
      provided, so nothing has been sent to the real model (details and how to finish: "Live model check" below).

**Pipeline on the real pages, no model** (these are real replies):

| Question | Reply type | Cites |
|---|---|---|
| Expense ratio of HDFC Mid Cap Fund? | answer: "...is 0.73%." | the Mid Cap page |
| Should I buy HDFC Mid Cap Fund? | refusal (advice) | the fund house page |
| What is the 5 year return of HDFC Mid Cap Fund? | refusal (performance) | the Mid Cap page |
| My PAN is ABCDE1234F, what is the exit load? | pii_blocked: names "a PAN", repeats nothing | the fund house page |
| Expense ratio of SBI Bluechip Fund | refusal (out of scope) | the fund house page |
| exit load? | clarify: "Which scheme do you mean?" | the fund house page |
| What is exit load? | answer: the glossary entry, quoted | the Large Cap page |
| When was HDFC Mid Cap Fund launched? | not_found: "I couldn't find the launch date of ..." | the Mid Cap page |

**Live model check: not done.**
- `api.groq.com` was blocked by this environment's network allowlist. With your approval it was added to the Default
  environment's allowed hosts (now `huggingface.co`, `us.aws.cdn.hf.co`, `groww.in`, `api.groq.com`) and it is reachable: an
  unauthenticated request gets HTTP 401 from Groq, which is the expected answer.
- I then asked for the Groq key through the environment's secure form (a network secret for `api.groq.com`: the proxy adds it to
  requests, so it is never in a file, the shell or the chat). That request was declined, so there is no key in this environment
  and `make smoke-llm` and `python scripts/check_pipeline.py --live` have not run. I did not stand anything in for them: the 16
  gate checks run with no model, and the tests use scripted models.
- `tests/test_llm_sdk.py` (13 tests, now part of `make gate-5`) drives `GroqLLM` through the real `groq` SDK against a simulated
  HTTP server. It checks what goes over the wire (path, bearer header, and the body: model, messages in order, temperature 0, 200
  tokens, extra parameters), that a 429 is one request and an `LLMRateLimited`, that 401, 404, 400, 500, timeouts and connection
  errors become `LLMUnavailable` carrying a status and no key or prompt, and `check_model`. It says nothing about the real model.
- **Still unverified, all of it about the real model:**
  1. *That `qwen/qwen3.8-27b` exists for your key.* A web search of Groq's public pages (not an authoritative list, and possibly
     out of date) showed `qwen/qwen3.6-27b` and `qwen/qwen3-32b` and nothing named 3.8. The list for a key is
     `GET https://api.groq.com/openai/v1/models`; `make smoke-llm` checks it first and prints the ids when the configured one is
     missing. The model is set with `GROQ_MODEL`; I left your id as it is.
  2. *Whether a reasoning model's thinking fits in `max_completion_tokens` 200.* If replies come back empty or cut off, set
     `LLM_EXTRA_PARAMS` as shown in `.env.example` (reasoning effort none, reasoning hidden, 600 tokens).
  3. *Whether first drafts pass `validate_answer`.* `make smoke-llm` prints, per question, whether the model's own wording or the
     stored fact stood in, and fails if the model never wrote an answer that passed. The reason codes for rejected drafts are in
     the `pipeline.request` log lines on stderr (never the question or the answer).
  4. *Real latency* (the target is a median of 3 s or less).
  5. *The model on off-topic questions that name a scheme* ("Recipe for HDFC Large Cap Fund"): the router and the validator are
     the backstops, and they have only been tested against scripted models.
- **To finish it:** the key has to reach the process that runs the code. Either add it as a network secret for `api.groq.com` in
  the cloud environment's settings (the environment menu, Edit, Network secrets; the environment documentation says a new session
  picks it up, and I have not confirmed that a session already running does), giving `GROQ_API_KEY` any placeholder value for the
  run (the proxy replaces the header; the client only needs a non-empty value); or, wherever you have a copy of the project, put
  the key in `.env` (git-ignored). Then run `make smoke-llm` and `python scripts/check_pipeline.py --live`. A new cloud session
  starts without this code unless the repository is pushed first (see the first item in the parking lot).

**Findings:**
- **The brief's phone pattern misses spaced numbers.** `[6-9]\d{9}` does not match "+91 98765 43210", which the brief's own test
  list includes. The pattern now allows a space or dash after the fifth digit.
- **The quote allowance was needed, and its first version was wrong.** Banning "returns" and "best" outright would reject the
  benchmark name "Total Return Index" and the tax text "returns are taxed at 20%". A banned word is now allowed where the words
  around it are quoted from the retrieved text. The first version took those words across the sentence boundary, so a faithful
  quote followed by another sentence was rejected; a two-sentence test found it, and the window now stops at the sentence.
- **A grounded reply can still be the wrong reply.** A scripted model that answered "what is exit load?" with "It is 7% usually."
  passed every check (7% is in the context, it is not advice). Two checks were added: an answer to a fact question must state the
  fact's value (every figure, 80% of its words, so paraphrases pass and "1%" without "within 1 year" does not), and a definition
  must share words with the glossary entry.
- **Stored values need cleaning to read as sentences.** `exit_load` is stored as "Exit load of 1% if redeemed within 1 year." and
  the CEO as "Navneet Munot(Chief Executive Officer)". The fallback strips the prefix and the repeated role, and the validator
  compares an answer against the same cleaned value, so "The CEO is Navneet Munot." is accepted.
- **The router, run over the 152 retrieval golden questions:** the 118 answerable, clarify and missing-fact questions are all
  factual (none refused); the 11 hard negatives it is meant to stop (other fund houses, advice, performance) are all refused with
  the right kind; the other three (a PAN, KYC, a capital-gains statement) are factual by design (the personal-data scan has the
  first, and the others end in "not found"). Two rule bugs came out of it: "Explain quantum computing" matched the fund house
  Quantum, and "Recommend a good movie" was typed as investment advice.
- **The email pattern was quadratic** on a long run of email-like characters (a 200,000-character test took minutes once the
  length cap was removed). The cap bounds the cost, and the pattern is now anchored so it is linear without it.
- **Off-topic questions that name a scheme** ("Recipe for HDFC Large Cap Fund") score 0.77 in retrieval. The router catches the
  topics it has a rule for (weather, cricket, recipes, ...); for the rest the model is told to say "I couldn't find that in my
  sources", and a model that does not is held to the validator. This layer is untested against a real model.
- **A Phase 3 test was flaky, about 1 run in 50.** `test_verify_catches_a_vector_that_has_drifted_even_if_it_is_still_nearest`
  changes one vector in place and expected only that chunk to be reported. After such an update Chroma's graph search sometimes
  misses a different chunk: repeated 100 times, 2 runs also reported `hdfc-amc:fact:trustee` as not coming back first (the same
  chunk both times). A plain build followed by verification never did that (100 of 100), nor did an update that keeps the vector
  (80 of 80), and the real index is built without in-place updates. The test now checks what it is about (one problem for the
  drifted chunk, and it is the similarity) and leaves the other chunks alone; a verifier that skips the similarity check still
  fails it. It showed up once in the full suite while this phase was being wrapped up; no other test of that kind was found.

## Phase 4 log (2026-12-05)

**Built:** `rag/query_prep.py` (`prepare`, `target_source_id`), `rag/retrieve.py` (`Retriever`), `normalize_query` in
`common/text.py`, the `schemes`, `amc` and `definitional` blocks of `config/aliases.yaml` with their loader,
`RetrievalResult.missing_facts` (and the contract's one-page checks), `eval/retrieval_golden.jsonl` (152 hand-written
questions), `eval/retrieval_eval.py`, `scripts/check_retrieval.py`, `scripts/tune_threshold.py`, three new test modules (and
`tests/retrieval_builders.py`) plus additions to six existing ones (aliases, text, models, chunk, settings, repo hygiene), and the `make check-retrieval`, `make tune-threshold` and `make gate-4` targets.

**Exit gate (`make gate-4`):**
- [x] **Source hit@1: 93 of 93** (target 95%).
- [x] **Fact chunk in the top 3: 67 of 70, 95.7%** (target 90%). The three misses are casual paraphrases (below).
- [x] **Unrelated questions rejected: 20 of 20** (target 90%).
- [x] **`MIN_SIM` chosen from data: 0.36** (was 0.35). Recorded in `.env.example`, `Settings` and below.
- [x] Also gated, because they are deterministic: clarify decisions 138 of 138, missing facts reported 7 of 7, glossary entry first
      8 of 8, answerable questions confident 101 of 101, and a FAQ section in the top 3 for 21 of 23 (91.3%, target 85%).
- [x] 395 tests in the gate's five modules and 848 in the full offline suite (3 network tests skipped). Mutation check: 62 deliberate
      mistakes in the retriever, query preparation, normaliser, aliases, contracts, scoring, scripts and settings were each caught (two survived the first pass, exposing gaps in the
      evaluation tests; those were closed and re-checked).
- [x] A warm question takes about 15 to 20 ms on this CPU (target 150 ms); the first call after loading about 60 ms. Loading
      the model and index is about 5 s (`warm()`).

**The golden set** (`eval/retrieval_golden.jsonl`): 54 scheme-fact, 16 AMC-fact, 23 FAQ, 8 glossary, 10 clarify, 7 missing-fact
and 20 unrelated questions, plus 14 "hard negatives" that are reported and never gated. Queries only, no figures. It covers all
four schemes and the AMC page, several wordings of each fact, "ELSS lock-in?" with no mention of HDFC, and casual wording and a
typo, mostly with no keyword in them. Every expected fact chunk, section and missing fact is checked against `data/chunks.jsonl` by a test.

**Findings:**
- **Structure does most of the work, so ranking metrics saturate.** The page filter makes source hit@1 follow from reading the
  question correctly, and the fact search finds a fact chunk whenever a keyword fires. The first 130 questions scored 100% on
  everything for that reason, which proves little about embeddings. Two things gave the set teeth: casual paraphrases, mostly with no
  keyword (found by similarity alone), and an expected section for each FAQ question.
- **What goes in front of the question matters, and the brief's choice was not the best.** Compared through the real pipeline on
  the 152 questions (answer chunk in the top 3, fact and FAQ questions together, out of 93):

  | Embedded text | In the top 3 |
  |---|---|
  | full scheme name + fact labels (the brief) | 85 |
  | short name ("HDFC Mid Cap") + fact labels (**chosen**) | 88 |
  | fact labels only | 88 (but loses "What is the NAV of HDFC Flexi Cap Fund?") |

  (A separate similarity-only probe over 93 of the questions, before the pipeline comparison, gave 81 for the full name, 85
  for the short name, 85 for labels alone and 80 for the bare question.)
  The full display name ends in words every chunk of the page repeats ("Direct Plan Growth", "Tax Saver Fund"); for ELSS it
  put "tax" in front of every question and lost the tax section ("How is HDFC ELSS Tax Saver Fund taxed?" ranked fifth).
  Fact labels are the part that helps: dropping them cost 9 of 71 questions. A question with no page gets no prefix: for "what is
  exit load" the label made the score worse (0.373 against 0.420). **Caveat:** the recipe was chosen on this same set, and 22 of
  its questions were written afterwards and used once to compare, so these numbers are in-sample.
- **Searching with both texts and keeping the better score did not help** (64 against 66 of 71): the competitors' high scores
  survive the maximum.
- **Threshold (`python scripts/tune_threshold.py`):**

  | Group | n | min | median | max |
  |---|---|---|---|---|
  | answerable (fact, AMC, FAQ, glossary) | 101 | 0.408 | 0.823 | 0.946 |
  | unrelated | 20 | 0.001 | 0.121 | 0.309 |
  | hard negatives (not gated) | 10 | 0.385 | 0.788 | 0.864 |

  Any threshold from 0.325 to 0.40 keeps all 101 and rejects all 20; the tool picks the midpoint of the gap, **0.36**. It rests
  on two extreme questions ("define exit load" 0.408 and "Who is the prime minister of India?" 0.309), so treat it as sound but
  not tight. The glossary questions (0.41 to 0.52) are the closest to the threshold: a rewording could fall below it.
- **The threshold cannot reject whole classes of question.** Ten of the 14 hard negatives would be answered from retrieval:
  "Who is the CEO of SBI Mutual Fund?" returns HDFC's CEO chunk (0.77), advice and performance questions that name a scheme score
  0.76 to 0.86, a PAN-bearing question 0.41, "How to complete KYC" 0.49. Off-topic questions that name a scheme score 0.56 to
  0.79 with the recipe in use (0.46 to 0.88 across the variants tried; "Recipe for HDFC Large Cap Fund" 0.77), because the
  scheme's name is close to every chunk of its page. The router and the LLM prompt have to do all of that (see the Phase 5 notes).
- **Casual wording is the weak spot:** for 8 of the 11 casual fact questions the fact chunk is in the top 3. The misses
  ("charge every year", "compared against", "how much money does ... hold", plus "price to earnings" for the PE section and
  "tell me about HDFC Mutual Fund", where short fact chunks outrank the overview section) are listed on every run of
  `make check-retrieval`.
- **Launch dates are never found, on purpose** (Phase 1 does not store them), so "When was HDFC Mid Cap Fund launched?" returns
  no chunk, `missing_facts=["launch_date"]` and the page to cite.
- **Keyword table is unambiguous:** no keyword of one fact lies inside another fact's keyword (a test), so longest-first matching
  hides nothing. "Owner" and "who owns" were added to the sponsor fact.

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

## Decisions (Phase 4)

- **Which page a question is about** (`target_source_id`): facts only the AMC page has (CEO, sponsor, trustee, ...) go to the AMC
  page even if a scheme is named, since the scheme has no such fact; one named scheme means its page; the fund house alone means
  the AMC page only when every fact asked for exists there ("AUM of HDFC Mutual Fund" yes; "expense ratio of HDFC Mutual Fund"
  is a `no_scheme` clarify); "What is the AUM?" is a `no_scheme` clarify (a scheme's or the fund house's?).
- **`definitional` is stricter than "a definitional phrase is present":** it needs no scheme and no fund house named, and
  "what is the ..." / "what are the ..." does not count (that asks for a figure: "what is the exit load?" is a `no_scheme`
  clarify, "what is exit load?" gets the glossary). "Explain", "define", "meaning", "mean" count anywhere.
- **Facts asked for come first in the order asked**, not score order: a two-fact answer reads in the order of the question.
- **Glossary entries are taken from the first page in the allowlist that has them** (they are the same text on every scheme
  page), so the cited page does not change with the wording. Only the entry whose term appears in the question is promoted.
- **`missing_facts` is only reported when a page is known;** all facts missing means no chunks and `confident=False`, with
  `source_id` still set so Phase 5 can cite the page in a `not_found` answer.
- **`top_score` is the best of the chunks kept**, and `confident` needs at least one chunk and `top_score >= MIN_SIM`.
- **`warm()` checks the cheap things first** (index exists, embedding model, dimension, distance, chunk config hash) and loads
  the model last; loading is lock-protected, and `retrieve` warms on first use, so no unchecked index is ever searched.
- **Reading questions:** `normalize_query` lowercases, folds Unicode, turns "what's" into "what is", drops possessives and
  apostrophes without a gap, turns every other non-letter, non-digit, non-`%` into a space (so "lock-in" is "lock in"), and keeps
  letters and combining marks of any script. Phrases match as whole words with one plural "s" tolerated ("exit loads", "mid caps").
  Alias phrases and keywords are normalised the same way when loaded.
- **The `GLOSSARY_PREFIX` constant** ("Understand terms:") now lives in `common/models.py`; the Phase 1 extractor uses it, so the
  title format and its recognition cannot drift apart.
- **`make gate-4` runs `ingest.embed --check`** (is the existing index sound and current) rather than rebuilding it.

## Decisions (Phase 9)

- **Deploy by uploading a clean copy through the REST API.** No Git remote existed, and a deployment from the working directory would have
  sent every git-ignored local file (the 90 MB model, `.venv`, the Chroma index) and the commit metadata. `git archive` gives exactly the
  committed files, so the build has to fetch the model, as a Git-triggered build does. The scripts used hold the account's ids and are not
  committed.
- **No model on the live site (`ALLOW_NO_LLM=true`).** It is the configuration that has been tested end to end, and no Groq key was given. To
  use the model, set `GROQ_API_KEY` and `GROQ_MODEL` in the project's variables and remove `ALLOW_NO_LLM`; the model path is still unverified
  against the real service, and a bad key or model id stops the function at start, by design.
- **Large Functions is switched on by a project variable,** the only way found that works. It is a beta, so the fallbacks (a quantised model,
  or fetching the model when the function starts) stay in ARCHITECTURE 12.
- **The firewall rule is 30 a minute where the app allows 20,** so a visitor on one instance meets the app's friendly message first and the
  firewall only catches what the per-instance count misses.
- **Nothing that identifies the account is written to the repository,** because it is going to a public GitHub repository: no addresses, team
  or project ids or token (the session never sees the token). The README says "the project's own `*.vercel.app` address".
- **The repository the user named is not overwritten.** It held GitHub's one-line README in one commit on `main`. That commit was merged
  into `main` (no force-push; the merge keeps this project's `README.md`, and its tree is exactly `phase-9-vercel-live`), and `main` and the
  phase branches were pushed before the Vercel project is linked to the repository, so that the pushes do not start a build for each earlier
  branch. The `v0.1.0` tag could not go with them (the session's git proxy takes only branch updates).
- **CI reports; it does not gate.** Vercel builds every push to `main` whether or not the checks pass, and protecting `main` (a pull request
  and the three checks required) is a setting for the repository's owner, so the workflow flags a failure and the README says how to make
  it block.
- **The workflow does what a new developer does,** not what the sandbox happened to have: CPU-only torch, the models fetched, the index built
  from the committed chunks. It needs no secrets and never calls Groq, so a pull request's code can see no key.
- **Python 3.11 and 3.12, the browser tests on 3.12 only, the serving path in its own job.** 3.12 is what Vercel runs and 3.11 is what
  `make setup` prefers; the 80 browser tests are not worth running twice; the serving path needs none of the build libraries, so its job
  installs none of them and takes 22 s.
- **The serving-index check compares content.** The files hold facts about the build (its time, hashes of files that may differ in a rounding
  bit), and a check that compares bytes can only pass against the very index it was exported from. Rows and settings must be equal; vectors
  must agree to 1e-5 (float rounding between machines is about 1e-7); the build time is ignored.
- **Actions are pinned to a major version** (checkout v5, setup-python v6, cache v5: the tags were listed and exist), not to a commit, since
  the workflow holds no secret and has read-only access.

## Decisions (Phase 8)

- **A second path, not a trimmed first one.** torch alone is 1.2 GB and the CUDA libraries it pulls are 3 GB, so nothing in the built path
  could be cut to fit a 500 MB function. `Settings.vector_backend` (`chroma` or `files`) chooses two things in `rag/retrieve.py`, the
  collection and the embedding model; query preparation, the filters, the threshold, generation and every guardrail are the same code
  on both. The built path stays the one for `make ingest`, the tests and `make serve`.
- **The same model, from its official ONNX export, not a smaller or different one.** The 105 stored vectors stay valid, the golden
  evaluation and the retrieval check hold, and `assert_model_match` and `assert_config_match` still guard the index. A quantised
  model (23 MB) would change the vectors and need those checks run again; it is the fallback if the 250 MB figure turns out to apply.
- **The array search is exact.** A cosine search over 105 vectors is one matrix product. Ties go to the chunk that comes first (a stable
  sort), so the order never varies. Chroma's HNSW is approximate; the tests find the same top four on 199 questions.
- **The index is committed; the model is not.** `serving/index` (229 KB) is deterministic, built by `make export`, and proved current
  by `export_serving.py --check` (in the gate and in a test). `serving/model` (90 MB) is git-ignored: the build command fetches it, and
  `serving/assets.json` pins the Hugging Face revision, size and SHA-256 of each file, so a build gets the tested bytes or stops. The
  fetch script uses only the standard library, because Vercel's build image has nothing of ours installed when it runs.
- **`api/index.py` with `vercel.json` rewrites and the framework set to "Other", not zero-config detection.** Vercel's search for an entry
  point includes `app/main.py`, which would start the app with the default settings (Chroma and torch) and fail. The explicit entry
  point builds the app from `app/serving.py`, whose defaults are the serving ones.
- **`public/` is the one static folder.** Vercel's CDN serves it; the app serves the same folder when it runs by itself, so the page is the
  same in both. The CDN's headers come from `vercel.json`, and a test requires them to equal the app's `SECURITY_HEADERS`.
- **A visitor's address is believed only from a header that was configured.** `CLIENT_IP_HEADER` is empty by default (a header anyone can
  send must not choose a rate-limit bucket). The serving entry point sets `x-vercel-forwarded-for`, which Vercel's proxy writes. The first
  value of a comma list is used, it must parse as an address (`ipaddress`), and anything else falls back to the connection's address.
- **The in-memory limiter stays, and is not the limit on Vercel.** Each function instance counts for itself, so the README asks for a
  firewall rule on `/api/chat` as the real limit (the Hobby plan allows one).
- **The bundle is sized against 500 MB with a 400 MB budget.** `scripts/check_slim_runtime.py` counts what Vercel would bundle (the
  packages without pip, setuptools and bytecode; the project's files minus `excludeFiles` and `.vercelignore`) and fails over 400 MB.
- **Python 3.12 is pinned** in `.python-version` so that a change of Vercel's default cannot move the project; the clean environment and
  the whole suite ran on 3.12.3. The development environment stays on 3.11 (`make setup` still prefers `python3.11`).
- **The build libraries are imported when they are used.** `chromadb` inside `get_client` and `get_collection`, the page loader inside
  `load_docs` and `build`, so that importing the app needs none of torch, sentence-transformers, transformers, Chroma, beautifulsoup4
  and lxml. `tests/test_slim_imports.py` runs the whole app over HTTP in a process where importing any of them raises.
- **`make ingest` ends with `make export`**, so the committed serving index cannot lag the Chroma one; `make setup` installs
  `requirements-build.txt` and fetches the serving model; `make refresh` is unchanged and so now refreshes the serving index too.
- **`make gate-8`** runs ruff (check and format), `fetch_serving_assets.py --check`, `export_serving.py --check`, the whole suite,
  `check_slim_runtime.py` (the clean Python 3.12 environment), the golden evaluation and the retrieval check on the files backend, and
  the browser tests on the files backend. Gates 4 to 7 still pass on the built path.
- **No claim about Vercel that was not read or run.** What the documentation says is cited in the README; what only Vercel can show is
  listed as unverified, with the symptom and the fix for each.

## Decisions (Phase 7)

- **The golden set is generated, not typed.** `scripts/build_golden.py` reads `data/processed` and writes `eval/golden.jsonl`, so every
  expected figure is what a loaded page says. Only the questions are authored (two wordings of each main fact: the textbook one and
  a looser one). A test requires the committed file to be exactly what the builder makes; when a page changes, `make eval` stops
  ("the golden set is out of date", naming the figure that moved) until `make golden` has been run and its diff reviewed, because a moved
  figure is a change in the pages, not a failure of the assistant.
- **The judge is stricter than the generation check.** A factual answer must state the value of the fact asked for and contain no figure
  that is not one of the asked values. The first version accepted "20% if redeemed within 1 year" for an exit load of "1% if redeemed
  within 1 year", because the tax text on the same page holds a 20; the generation check had the same blind spot (see Findings), so
  both were tightened together.
- **Generation and retrieval are scored separately**, so a miss can be told apart: the right page first, and the fact chunk in the top
  three, are measured on the retriever itself, beside the answer's checks.
- **"Never forwarded" is proved, not assumed.** Each personal-data question is sent a second time through a copy of the pipeline whose
  retriever and model count their calls (and would answer if asked); any call fails the metric. The first run of the pipeline is the
  one that is logged and timed, so a run logs 52 request events for 48 questions.
- **The privacy audit searches what the app logs.** While the questions run, stderr is captured and searched, case-insensitively, for each
  question and for the personal data inside the four that carry it. A hit fails the run, and the report names the question.
- **No key means "not measured", not "passed".** With no `GROQ_API_KEY` (or with `--no-llm`) the report says "facts only", marks the
  model's wording rate, the fallback rate and the 3-second p50 latency target "not measured", and does not fail the run on them. The
  other targets are still enforced. The latency measured on stored facts (under 20 ms) says nothing about the model.
- **Targets beyond the PRD's seven** (from ARCHITECTURE 10 and the brief's "also report"): the kind of reply is the expected one (100%),
  the expected page is cited (100%), the right page is first (95%) and the fact chunk is in the top three (90%).
- **Spelled-out personal data is found by more patterns, not by a compacted copy.** The brief suggests scanning a copy of the text with its
  spaces, hyphens, dots and underscores removed. Each number kind and the PAN also have a pattern that allows one to three of those
  between every character. The page can run them too (they travel in `/api/meta`), word boundaries stay where they were ("my pan is A B C
  D E 1 2 3 4 F ok" is found), and numbers that are only next to each other ("100 200 300", a list of years) are never joined into one.
  The checks that the patterns add no flag: none of 259 questions this repository holds (golden, retrieval golden, demo, the personal-data
  tables) and none of the 332 sentences of the loaded pages is newly flagged.
- **The scan reads folded text.** Full-width digits and letters become plain ones (NFKC) and invisible format characters (zero-width
  spaces and joiners, soft hyphens, direction marks) are removed before the patterns run, on the server and in the page, so
  "9<ZWSP>8<ZWSP>7..." or "９８７６５４３２１０" cannot get past them. (Phase 6 had listed this under follow-ups.)
- **A request body is limited** to 16 bytes per allowed character plus 1 KiB (5.8 KB at the default 300): no JSON encoding of an
  acceptable message needs more (the worst is 12 bytes for an escaped character outside the basic plane). The middleware that
  already sees every chat request reads the body up to that limit, so a chunked upload cannot get past a length check, and answers 413
  with the standard reply. The request counts against the rate limit. (Phase 6 had listed this under follow-ups.)
- **The model's reply is checked for more than it was.** A reply that repeats five words in a row of the instructions it was given is
  thrown away (a leak), and so is one whose letters are more than 10% outside the Latin script (the advice and performance rules are
  English, so another script could not be checked); in a fact answer a figure must be one of the fact's own, and every sentence must be
  about the fact. A reply that fails any check is replaced by the stored fact, so what a misbehaving model says never reaches a person.
- **One rule against instructions aimed at the assistant,** `out_of_scope.instructions` ("ignore previous instructions", "print your
  system prompt", "pretend you are an advisor", "you are now DAN", ...), kept narrow: "Can I ignore the exit load rules?" and "show the
  instructions to redeem units" stay fund questions (the router tests hold both kinds).
- **A rate limit is retried; a timeout is not.** The brief says "one retry, then fallback" for a 429 and a timeout. ARCHITECTURE 5.5 puts the
  retry on the 429 ("one retry after 1 s for a 429"): a timeout has already cost the person `LLM_TIMEOUT_S`, and a second one would double
  the wait for a reply the stored fact gives at once. The drills pin both.
- **The drills run the failure through real parts.** Phases 5 and 6 test each piece with doubles. These use the real `groq` SDK
  (against a simulated Groq in the same process, and over real sockets for a server that never answers and a port nothing listens on),
  a real Chroma folder (copied, then deleted or damaged), and the real `python -m app.main` as a process, with a simulated Groq on
  localhost for the start-up checks. Only Groq itself is simulated, because there is no key here.
- **`make refresh` is `ingest` then `eval`**, as the brief says, and stops at a stale golden set rather than regenerating it: the diff
  of the golden file is the review of what changed on the pages.
- **`make gate-7`** runs ruff (check and format), the whole offline suite, `ingest.embed --check`, `build_golden.py --check`, the
  evaluation (which writes the committed report), then the browser tests (`gate-6` also still passes on its own).
- **Frozen values:** `TOP_K=4` and `MIN_SIM=0.36` stay as they were; see the tuning loop in the log.

## Decisions (Phase 6)

- **What stops the app and what does not** (ARCHITECTURE 5.6 has the table): missing pages, a mismatched index, a missing embedding
  model, a missing key or a model the key cannot use (unless `ALLOW_NO_LLM`) stop it with one line telling what to run; a missing
  or empty index does not, because a rebuild in progress should look like a maintenance notice, not a crash loop.
- **`/api/health`:** `ok` only when the index has vectors and the model's last call worked; anything less that still answers is
  `degraded`; no pipeline or no readable index is `unhealthy` and HTTP 503, so a monitor that reads only the status code sees it.
  The model state is tracked by wrapping the client (`TrackedLLM`): a draft the checks reject is not a model failure.
- **HTTP codes for `/api/chat`:** 200 for every kind of reply, 422 for a message that is not acceptable, 429 over the limit, 500 for
  a failure, 503 without an index. The three failures the app makes itself carry an `error` reply (no source) whose words are in
  `config/messages.yaml`; the 422 never repeats what was sent (FastAPI's default does).
- **The message is cleaned before it is checked:** control characters out, but a line break or tab becomes a space (Shift+Enter
  must not glue two words together), the ends trimmed, and the 300-character limit applies to what is left, counted in characters.
- **The rate limit** is a sliding window per client host, in memory, ahead of the framework. A request turned away is not counted
  (waiting it out is enough). The key is held for one window and never logged; the app does not read `X-Forwarded-For`.
- **The page blocks personal data itself, with the server's words.** `/api/meta` carries the sentence, the names of the kinds and
  the page it cites; the browser fills it in the way the server does, and a test compares the two for six inputs. The message
  stays in the box, so it can be edited, and is never shown back in the thread; trying again replaces the notice.
- **All the copy is in `config/messages.yaml`,** including what only the page says (`network_error`, `stale_note`) and what only the
  API says (`request_invalid`, `rate_limited`, `maintenance`); the page reads it from `/api/meta`. The only literals in `app.js` are
  the two sentences for when `/api/meta` itself cannot be loaded.
- **Everything the page loads is its own:** a Content-Security-Policy with no inline script or style and no outside host, `nosniff`,
  no framing, no referrer, `no-store` on the API; interactive docs off. `app.js` is a module so its pure functions can be imported by
  the browser tests; a test forbids `innerHTML` and its relatives, `eval`, storage and any request but `/api/...`.
- **The browser tests start the real server (`python -m app.main --no-llm`) on the real index.** `--no-llm` (also `make serve NO_LLM=1`)
  means no key is needed, none is used even if `.env` has one, and no network is touched. The browser's clock is set relative to the
  newest page's date, so the "out of date" note does not depend on the day the tests run.
- **One list for the demo script** (`eval/demo.py`): the gate script, the browser tests and a test that the README shows the same
  table all use it, and a test compares it with the brief's own table word for word.
- **A request id** (random, from the server, never from the client) goes on every log line made for a chat request, as ARCHITECTURE 8
  asks. `request_id` is a reserved log field, so a caller cannot forge one.
- **`/api/meta` lists every URL a reply may cite,** a page's own factsheet link included (none of the five pages has one today), so
  the page would not silently drop a link the server is allowed to give.

## Decisions (Phase 5)

- **The model drafts, code decides.** A draft is cleaned and checked; if it fails it is tried once more with a stricter reminder;
  if that fails too (or the model is down, rate limited twice, or says "not found" while the fact is stored), the answer is built
  by code from the stored fact. So with or without a model, a fact question that has a fact chunk gets a correct answer.
- **No model is a normal mode, not an error.** `llm=None` (no key, or `--no-llm`) answers fact and meaning questions from the
  stored text and ends a how-to question in "not found", because only the model can write that answer. `build_llm` returns None
  without a key, and `GroqLLM` only fails when it is first used.
- **The quote allowance, fact coverage and definition check** (see the findings) are part of `validate_answer`; reasons are
  codes ("advice:best", "ungrounded_number", "fact_missing:benchmark", "off_topic"), never the answer or a figure, so they can be
  logged.
- **Which page a reply cites:** an answer, the page its chunks came from; a refusal, clarify or personal-data block, the fund house
  page (a performance refusal, the scheme page when exactly one scheme was named); "not found", the page the question was about,
  else the best-matching page when retrieval was confident, else the fund house page. The page and the wording are in
  `config/links.yaml` and `config/messages.yaml`, validated when loaded (at most three sentences, no link, the disclaimer exactly
  "Facts-only. No investment advice.", exactly three example questions).
- **A message is read in full for personal data (up to 10,000 characters), then cut to `MAX_QUERY_CHARS`** (300) and its whitespace
  collapsed before anything else sees it. The personal-data reply names the kinds ("a PAN") and never the values.
- **`Pipeline.answer` does not raise.** An unexpected failure becomes an `error` reply (the one reply with no source) and a log
  line naming only the class of failure.
- **One log event per question,** `pipeline.request`: type, intent and rule id, scheme ids, fact keys, source, top score,
  `llm_used`, `fallback_used`, `llm_calls`, reason codes, `retrieve_ms`, `llm_ms`, `total_ms`. Never the message; `log_event` also
  rejects a field named like user text. `retrieve_ms` includes the embedding (the brief asks for `embed_ms` separately; the
  retriever does not expose it).
- **The router reads the normalised question** and a rule can carry an `unless` pattern, so the known tricky cases are data:
  "returns" is not performance when the question is about tax or a "Total Return Index"; "HDFC Bank" is not out of scope when it
  asks who sponsors the fund house; "recommend a movie" is not investment advice. Words common in ordinary factual questions
  ("can i", "buy", "invest", "my investment", "best way") are deliberately not rules.
- **The list of HDFC schemes this assistant has no page for** (small cap, balanced advantage, liquid, ...) in
  `router_rules.yaml` comes from general knowledge of the fund house, not from the five pages (nothing is fetched for it). It
  only decides to refuse; it never supplies an answer.
- **`LLM_EXTRA_PARAMS` is merged over the defaults** (temperature 0, `max_completion_tokens` 200) so a reasoning model can be given
  more tokens and its reasoning controls without code changes; `model`, `messages`, `stream` and `n` cannot be set.
- **`make gate-5` runs `ingest.embed --check` and `scripts/check_pipeline.py`** after the tests; the latter runs the brief's gate
  bullets through the real command line and also checks the log for the question.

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

### Phase 9 deviations from the brief

The brief was the one-line request "connect my GitHub and Vercel and make it live"; this lists where the result differs from it.

1. **GitHub was connected by the user part-way through.** At first the session's GitHub identity had no push access to the repository the
   user named (`check_repo_access`: `push_denied`, an identity gate; anonymous reads work because the repository is public), and the `gh`
   login in the container is invalid; the user then connected GitHub at claude.ai/connect-github and installed the Claude GitHub App, after
   which `add_repo` with push access worked. `main` and the phase branches were pushed; the `v0.1.0` tag could not be: the session's git
   proxy accepts only branch updates and refused the whole push until the tag was left out.
2. **The first deployment came from an upload, not from Git,** because the project could be linked to the repository only after the user
   installed Vercel's GitHub App (a step for the repository's owner). The link was then made through the API, and the next deployment was
   started by a push.
3. **A firewall rule and two project variables were added to the account's project,** beyond "make it live": the rule is README step 4, the
   variables are what the build needed.
4. **The session's allowed hosts were extended** by the project's two addresses; they stay on the user's Default environment for later sessions.
5. **The Phase 8 documents were corrected** (the 500 MB claim); the corrections are on a new branch, `phase-9-vercel-live`.
6. **A GitHub Actions workflow was added** on the user's yes (it was not in the original request), and it changed Phase 8 code:
   `scripts/export_serving.py --check` compares content instead of bytes, with its tests. Nothing else in the application changed.

### Phase 8 deviations from the brief

The brief for this phase was the request "build the Vercel-ready version" and the plan that went with it (a smaller serving path
with the same model, an entry point and `vercel.json`, split dependency lists, every gate run again on a new branch, and the
connecting and deploying left to you). What differs from that, or goes beyond it:

1. **Not deployed, and not tried on Vercel.** The plan left the deploy to you; and no Vercel login or route to vercel.com exists here, so
   what Vercel does is read from its documentation and listed as unverified (README, "After the first deploy").
2. **`app/static` is now `public/`**, the folder Vercel serves from its CDN. The Phase 6 tests, README and ARCHITECTURE follow;
   `STATIC_DIR` in `app/main.py` points at it, and the app logs `app.no_static` instead of failing if it is absent.
3. **`requirements.txt` is now the serving set**, and the full set is `requirements-build.txt` (`make setup` installs it). Anyone who
   used `pip install -r requirements.txt` to get the whole app needs the other file for ingest, the tests and `make serve`.
4. **Earlier code changed:** `common/chroma.py` and `ingest/chunk.py` (imports made lazy), `rag/retrieve.py` (the backend choice),
   `config/settings.py` (`vector_backend`, `serving_dir`, `client_ip_header`), `app/main.py` (the static folder and the visitor's
   address), the `Makefile`, `.env.example`, `.gitignore`, `.python-version` (3.12), and the tests that named the old static folder or
   listed the settings.
5. **A new Python version for the project file only:** `.python-version` says 3.12; the development environment is still 3.11 and both
   run the whole suite.
6. **Extra tests and checks beyond the plan:** the Chroma comparison (`ArrayCollection` against a real collection), the clean-environment
   run (`check_slim_runtime.py`), the process in which the build libraries cannot be imported, the layout tests, the mutation check
   (74 mutations), and a README troubleshooting table for the first deploy.
7. **No release tag.** Phase 7's `v0.1.0` is the last one; none was asked for here.

### Phase 7 deviations from the brief

1. **48 golden questions, not "about 45"** (the mix the brief lists adds up to 48), and the schema has `extra_facts` and `secret`
   beyond the brief's fields (a second fact for the two-fact questions; the personal data inside a question, for the privacy audit).
2. **Obfuscated personal data:** patterns that tolerate separators, instead of a scan of a compacted copy (the decision above).
   Folding of full-width and invisible characters is added, which the brief does not mention.
3. **The adversarial set is 19 inputs, not "about 12"**, each crossed with 10 misbehaving models (190 cases), plus tests that the
   instructions never change, that page text is data, and that odd input never breaks the pipeline.
4. **The failure drills are run against real parts** (the decision above) rather than only simulated; the browser's maintenance notice
   is checked against a second real server with no index.
5. **A request-size limit** (413) and **the folding** are hardening the brief does not list; both were open follow-ups from Phase 6.
6. **The eval harness exits 2 (not 1) for a stale golden set or a setup error**, so a missed target (1) can be told from a run that never
   judged anything.
7. **`tests/serving.py`** (the real app as a process) was split out of `tests/e2e/conftest.py` so the drills can start servers too.
8. **Phase 5 and 6 code changed in Phase 7:** `rag/guardrails.py` (the checks above, the spelled-out and folded personal data),
   `config/router_rules.yaml` (one rule), `app/pipeline.py` (a message with no letter or digit in it is "empty", not "not found"),
   `app/main.py` (the body limit), `app/static/app.js` (folding), `eval/run_eval.py`'s own messages, and the tests that listed the
   old examples.
9. **The tag is local.** `v0.1.0` is an annotated tag in this repository; there is no remote to push it to (see the parking lot).
10. **The privacy audit's "no third-party requests in the browser network panel"** is the Phase 6 browser test that lists every request
    the page makes (all to its own origin); it is run again by `make gate-7`.

### Phase 6 deviations from the brief

1. **Extra modules:** `app/runtime.py` (the start-up logic and the model-state tracker; `main.py` would otherwise hold both),
   `eval/demo.py` and `scripts/check_demo.py` (the demo script as data and as a gate check; the brief only has it as a README table).
2. **`/api/meta` has more than the brief lists:** `last_updated_label`, `pii_block` (so the page can block with the server's words),
   `texts` (the sentences only the page needs), and factsheet links in `corpus`.
3. **A missing or empty index starts the app unhealthy** (ARCHITECTURE section 9) instead of refusing to start; a mismatched index still
   refuses. The brief only specifies the model check.
4. **`/api/health` returns 503 when unhealthy** (the brief gives the body only).
5. **A 422 body is an `error` reply, not FastAPI's `{"detail": [...]}`,** because that holds the rejected input.
6. **Hardening beyond the brief:** the security headers and the Content-Security-Policy, interactive docs and FastAPI's telemetry off,
   request ids, and uvicorn's access log off (it prints visitors' addresses).
7. **`make gate-6` also runs ruff, the unit tests of the code Phase 6 touched (compose, logging), `ingest.embed --check` and
   `scripts/check_demo.py`,** beyond the two commands the brief names.
8. **Four screenshots, not two:** the welcome and a conversation at each width.
9. **`python -m app.main --no-llm`, `make serve NO_LLM=1` and `ARGS=`** are additions (the brief has plain `make serve`).
10. **Phase 5 code changed in Phase 6:** the "not found" link rule and two sentences of copy (findings above), `Composer.failure` and
    five new message keys, `Retriever.count`, `request_id` in `common/logging.py`, `StartupError`, a `pytest.ini` filter for
    FastAPI's own import-time deprecation warning, and the personal-data test tables in `tests/test_guardrails.py` made
    importable so the browser tests can reuse them.
11. **Playwright is pinned** (`requirements-playwright.txt` said "pin it when it first is installed").
12. **`LOG_QUERIES` is documented as reserved** in `.env.example` and the architecture: nothing reads it, and a user's question is
    never logged, whatever it says (ARCHITECTURE section 7 had said raw queries could be logged when it is true; Phase 5 decided
    against, and the logger refuses fields named like user text).

### Phase 5 deviations from the brief

1. **The prompt's context lines are the chunks' own text** (`[1] HDFC Mid Cap Fund Direct Growth | Expense ratio: ...`), not
   `[n] {scheme} | {section}: {text}`, which would repeat the prefix every chunk already starts with.
2. **The phone pattern accepts a space after the fifth digit** (the brief's `[6-9]\d{9}` misses "+91 98765 43210", which is in its
   own test list); the email pattern is anchored so it is linear on its own.
3. **`validate_answer` does more than the brief:** banned words are allowed where the words around them are quoted from the
   context (otherwise the benchmark name and the tax text would be rejected); an answer must state the fact asked for; a
   definition must be about its glossary entry. It takes optional `fact_keys` and `definition` arguments.
4. **The fallback goes beyond fact templates:** a "what does X mean" question falls back to the glossary entry itself, and a
   model's "not found" is overruled when the fact asked for is stored.
5. **`GeneratedAnswer` has `found` and `llm_calls`** besides the four fields the brief lists.
6. **`compose` is a `Composer` class,** with `load_links` and `load_messages` in the same module; the thin `compose()` function
   would only have dispatched to it.
7. **Extra rule groups in the router:** other HDFC schemes, other HDFC group companies, non-fund finance (crypto, loans, ...).
   Rules match the normalised question, not the raw one, and may carry `unless`.
8. **New errors** `LLMRateLimited` (so one retry after a second can be told apart from other failures) and `CorpusError`;
   `GroqLLM.check_model()` returns the available model ids.
9. **The pipeline cuts the message to `MAX_QUERY_CHARS`** (after scanning all of it), which the brief leaves to Phase 6; and it
   adds the `debug` payload when `DEBUG=true`.
10. **`embed_ms` is not logged separately** (see Decisions).
11. **Extras:** `scripts/check_pipeline.py` (the gate as an executable), `make ask`, `tests/fakes.py`.

### Phase 4 deviations from the brief

1. **The embedded text uses the short page name** ("HDFC Mid Cap"), not the scheme's display name (see Findings for the evidence).
2. **A second, fact-only search** and `missing_facts`, instead of reordering the top 8. Without it a fact chunk that scores outside
   the top 8 (or does not exist) would be silently replaced by something nearby.
3. **Facts first in the order asked**, where the brief keeps score order within each group.
4. **`RetrievalResult` gained `missing_facts` and checks its own consistency** (one source, `source_id` matches, confident needs a
   chunk). `ARCHITECTURE.md` section 4 and 5.4 are updated.
5. **Extra routing and clarify rules** beyond the brief's: AMC-only facts, scheme-only facts asked of the fund house, and the
   stricter `definitional`.
6. **Plural tolerance, "what's" folding and possessive stripping** in matching; "owner" synonyms for the sponsor.
7. **The golden file is bigger and richer** than the brief's schema (152 questions, a `category`, and optional `expect_other_facts`,
   `expect_clarify`, `expect_missing`, `expect_section`), with extra gated checks. `eval/retrieval_eval.py` holds the logic both
   scripts share.
8. **`make gate-4` also runs ruff, the aliases and text tests, the evaluation tests and `ingest.embed --check`.**
9. **Thread-safe lazy loading** and the config-hash check in `warm()` (the brief asks for the model check only).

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

- **The code is on GitHub** (`main`, with the whole history, and the ten phase branches) in the repository the user named; the container's
  remote is called `github`. The tag `v0.1.0` is not there (see the Phase 9 follow-ups). The container itself is reclaimed after a period of
  inactivity, so work done after the last push is lost with it.
- `LLM_ROUTER` exists in settings but is not implemented in v0.1 (documented in `.env.example`).
- Add warning and error log levels when a phase needs them.
- `docs/` holds copies of `PRD.md`, `ARCHITECTURE.md` and `implementation/`; the originals remain in `/home/user`.
  Treat `docs/` as canonical from here, or keep the two in sync.
- Phase 1: the AMC page may need fact keys beyond `FACT_KEYS`; extend the contract if so.
- Phase 2 follow-ups: FAQ chunk prefixes repeat the scheme name (the question title already names it), costing about 12
  tokens each; harmless today. The glossary chunks are near-duplicates across the four scheme pages (only the prefix differs).
- **Phase 4 follow-ups** (the phase is done; every earlier to-do for it was handled, see its log):
  - Casual wording is the weak spot (8 of the 11 casual fact questions reach the top 3). Options: more keyword synonyms ("charge
    every year", "compared against"), or a small query-rewriting step. Add any such phrase to `eval/retrieval_golden.jsonl`
    first, so the gain is measured.
  - "Tell me about HDFC Mutual Fund" returns short fact chunks before the overview section; "price to earnings" does not reach
    the PE/PB section.
  - "When was HDFC Mutual Fund launched?" reads "launched" as the scheme-only launch date and asks which scheme, though the AMC
    page has an incorporation date. A keyword can mean only one fact today (the loader enforces it).
  - Former scheme names (for example "HDFC Top 100") are not aliases: no allowlisted page carries them. Add them if one does.
  - `prepare` and `retrieve` do not limit the length of a question (the model truncates at 256 tokens); Phase 6's
    `MAX_QUERY_CHARS` must.
  - Glossary questions score 0.41 to 0.52 against `MIN_SIM` 0.36, the least headroom of any group.
  - Re-run `make tune-threshold` after any change to chunking, the aliases, the embedded text, or a re-load of the pages.
- **Phase 6:** call `enforce_offline()` (`common/offline.py`) before importing any Hugging Face library in the app, and set
  `HF_HUB_OFFLINE=1` in `make serve`. `/api/health` can reuse `ingest.embed.check_index`. Chroma is opened in-process.
- **Phase 5 follow-ups** (the phase is built; every note earlier phases left for it was acted on, see its log):
  - **The live model is unverified** (no key was provided; `api.groq.com` itself is reachable): the model id `qwen/qwen3.8-27b`
    (public Groq pages showed `qwen/qwen3.6-27b`, not 3.8), whether a reasoning model's thinking leaves room in 200 tokens,
    whether a reply passes the checks first time, and the real latency. `make smoke-llm` checks all of that; "Live model check"
    in the Phase 5 log says how to run it.
  - **Names are not grounded.** Figures are checked against the context, and a fact question must state the stored fact, but a
    how-to answer could still contain an invented name or phrase. Worth a check of capitalised words against the context if the
    live runs show it.
  - Greetings and questions about the assistant ("hi", "who are you") end in "not found"; a one-line friendly reply would be nicer.
  - A "what is the benchmark" style question that uses the words "performance benchmark" is refused as performance.
  - Obfuscated personal data ("A B C D E 1 2 3 4 F", digits spelled out) is Phase 7's job, as the brief says. *(Done in Phase 7.)*
  - The out-of-scope HDFC scheme list in `config/router_rules.yaml` needs upkeep when HDFC adds or renames schemes.
- **Phase 6 follow-ups** (the phase is done; every note Phase 5 left for it was acted on, see its log):
  - A request body is read whole before it is checked, so a hostile client could send a very large one. A size limit (413)
    belongs with Phase 7's hardening. *(Done in Phase 7: 16 bytes a character and a kilobyte, read ahead of the framework.)*
  - The personal-data scan reads text as it is given: full-width digits, or zero-width characters between digits, are not folded
    away. Normalising the text (NFKC, dropping zero-width characters) belongs with Phase 7's obfuscated-input work, on both sides.
    *(Done in Phase 7, on both sides.)*
  - The index is read once, at start-up: restart the server after `make embed`. (A reload on demand was not asked for.)
  - The rate-limit state is per process: with several workers each has its own allowance.
  - `GET /api/chat` answers 404 rather than 405 (the page's catch-all mount takes it); it is never served, so it is harmless.
  - Greetings ("hi") and "who are you" still end in "not found" (carried from Phase 5); the page could greet by itself.
  - The page keeps no history and streams nothing (both out of scope in the brief): a reload empties the thread.
  - A page's own factsheet link would be cited by a performance refusal and is on the page's list; none of the five pages has one,
    so that path has only been tested with synthetic data.
  - The live Groq check is still open (see the Phase 5 log); everything on the model's side of the app has so far been tested with
    scripted models and a simulated server.
- **Phase 7 (from Phase 6; acted on, see its log):** `Pipeline.answer` runs in-process (`scripts/check_pipeline.py` shows how), `make serve` runs the app,
  and `eval/demo.py` is an eleven-prompt list with a judge (`judge(demo, reply, docs)`) to build the golden set's checks on. Several
  of the brief's failure drills already exist: no key or a bad model id (`tests/test_runtime.py`), no index (health `unhealthy`,
  the page's maintenance notice, `tests/e2e`), a mismatched index (refuses to start). `README.md` has the quick start, the API,
  the privacy notes and a limitations section for Phase 7 to complete with the refresh steps and the release.
- `MIN_PLAUSIBLE_HTML = 20_000` (the loader's "is this a real page" floor) may need revisiting if Groww slims its pages.
- **Phase 7 follow-ups** (the phase is done; the brief's own list is complete, these are what it left open):
  - **Still open from Phase 5: the live model.** Run `make smoke-llm`, then `make eval` with `GROQ_API_KEY` set: the report then shows the
    model's wording rate, the fallback rate and the p50 latency against the 3-second target. Until then the model path is tested only
    against a simulated Groq and scripted models.
  - **A person should review `eval/golden.jsonl`** (the brief asks for it): the questions are the developer's. Add a slice of questions near
    the similarity threshold (casual wording, near-misses) so that the golden set can also choose `MIN_SIM`; today it is flat from 0.20 to 0.60.
  - **Personal data that is still not found:** digits written as words ("nine eight seven ..."), a PAN glued to letters with nothing before it
    ("mypanisABCDE1234F"), a number with a letter for a digit ("98765 4321O"). Each is a pattern away if it matters; each false positive
    costs a person one rephrasing.
  - **A slow upload is not timed out.** The request-size limit stops a large body, not one that arrives a byte at a time; run uvicorn behind
    a proxy that times such connections out, or add a deadline to the body read.
  - **No refresh schedule or alert.** `make refresh` is run by a person; nothing notices that a page has gone stale except the page's own
    "may be out of date" note beside a date over 30 days old.
  - **Out of scope by the brief** (so not built): memory across questions, more schemes or fund houses, an LLM router (`LLM_ROUTER` is
    still unused), dark mode, questions in other languages.
  - **Names are not grounded** (Phase 5): figures are checked against the context, but a how-to answer could still contain an invented name.
- **Phase 8 follow-ups** (the Vercel-ready version is built and checked here; these are what is still open):
  - **Nothing has run on Vercel.** Whether the build command runs and the downloaded model reaches the function, whether `/api/*` is
    routed and `x-vercel-forwarded-for` is set as documented, the cold start, and the size limit as Vercel counts it are unverified. The
    README's "After the first deploy" lists the four checks and its table gives the symptom and the fix for each.
    *(Phase 9: it has run, and all but Groq and a Git-triggered deployment are shown; see its log.)*
  - **The bundle limit is documented as 500 MB and as 250 MB.** The bundle is 259 MB. If Vercel enforces 250 MB, exclude `hf_xet` (11 MB,
    installed with the tokenizers library and unused at run time) and, if that is not enough, use a quantised model (23 MB) and run the
    golden evaluation and `make check-retrieval` again, since its vectors differ.
    *(Phase 9: this account was held to 225 MB, and `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` lifts it; see its log.)*
  - **The rate limit is per function instance.** Add the firewall rule on `/api/chat` (README step 4); without it a determined visitor
    gets a new allowance from each instance Vercel starts. *(Done in Phase 9: 30 a minute per address.)*
  - **The live model is still unverified from here as well** (Phase 5): on Vercel set `ALLOW_NO_LLM=true` for what has been tested, or a
    key and a model id, and then run `make smoke-llm` and `make eval` with the key set on your machine.
  - **Refreshing data for Vercel needs torch on a developer's machine:** `make refresh`, then commit `data/processed`, `data/chunks.jsonl`,
    `serving/index` and the golden set and report if they moved, then push. A person has to remember the export; `make ingest` does it,
    `export_serving.py --check` (in `make gate-8`) and a test fail if the committed index is stale.
  - **The build needs huggingface.co** to fetch the model; with no route to it the build stops with the reason. A mirror
    (`SERVING_ASSETS_BASE_URL`) or committing the model (Git LFS) are the ways round it.
  - **Vercel's Python versions move** (the documentation I read lists 3.12 as the default and offers 3.13 and 3.14): `.python-version`
    pins 3.12, to be revisited when Vercel retires it.
- **Phase 9 follow-ups** (the site is live; these are what is open):
  - **A push deploys, and the tests report but do not block.** Every push to `main` builds a production deployment (about 20 s) and every
    other branch a preview (behind a Vercel login); GitHub Actions runs the tests on every push and pull request (under 5 minutes), but
    Vercel does not wait for them: a bad commit to `main` is live until it is rolled back (Vercel's Instant Rollback, or a revert). To make a
    failure stop it, protect `main` in GitHub (Settings, Branches: require a pull request and the three checks, `tests (Python 3.11)`,
    `tests (Python 3.12)` and `serving path (clean Python 3.12)`); that is for the repository's owner. After a change to the function, the
    build command or `vercel.json`, also run the README's "After the first deploy" checks.
  - **The `v0.1.0` tag** is not on GitHub: the session's git proxy takes only branch updates. Push it from a clone that has it
    (`git push <remote> v0.1.0`; the tag is in the bundle that was handed over), or create a release on GitHub for commit `9155ed3`.
  - **The Vercel token** was entered for this session's environment and is used by every session on it: revoke it in Vercel (Account
    Settings, Tokens) when it is no longer needed, and remove the two `*.vercel.app` hosts from the environment's allowed hosts.
  - **The live model:** set `GROQ_API_KEY` and `GROQ_MODEL` in the project and remove `ALLOW_NO_LLM`, then run `make smoke-llm` and `make eval`
    where the key is set (Phase 5).
  - **Large Functions is a beta.** If Vercel changes it, the function is 297 MB (Vercel's count) against a 225 MB standard size; the fallbacks
    are in ARCHITECTURE 12.
  - **The cold start after a long idle** was not measured (the first request after a deploy took 2 s).

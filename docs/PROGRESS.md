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
| 7 Eval + Hardening | not started | | | |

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

- **This repository has no git remote** (`git remote` prints nothing), so the six phase branches exist only in the container
  this session runs in. Cloud containers are reclaimed after a period of inactivity, and a new session starts without this code.
  Push the branches to a repository you own (one branch per phase, `phase-0-scaffold` to `phase-5-guardrails-generation`) before
  relying on them. Nothing has been pushed anywhere.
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
  - Obfuscated personal data ("A B C D E 1 2 3 4 F", digits spelled out) is Phase 7's job, as the brief says.
  - The out-of-scope HDFC scheme list in `config/router_rules.yaml` needs upkeep when HDFC adds or renames schemes.
- **Phase 6 follow-ups** (the phase is done; every note Phase 5 left for it was acted on, see its log):
  - A request body is read whole before it is checked, so a hostile client could send a very large one. A size limit (413)
    belongs with Phase 7's hardening.
  - The personal-data scan reads text as it is given: full-width digits, or zero-width characters between digits, are not folded
    away. Normalising the text (NFKC, dropping zero-width characters) belongs with Phase 7's obfuscated-input work, on both sides.
  - The index is read once, at start-up: restart the server after `make embed`. (A reload on demand was not asked for.)
  - The rate-limit state is per process: with several workers each has its own allowance.
  - `GET /api/chat` answers 404 rather than 405 (the page's catch-all mount takes it); it is never served, so it is harmless.
  - Greetings ("hi") and "who are you" still end in "not found" (carried from Phase 5); the page could greet by itself.
  - The page keeps no history and streams nothing (both out of scope in the brief): a reload empties the thread.
  - A page's own factsheet link would be cited by a performance refusal and is on the page's list; none of the five pages has one,
    so that path has only been tested with synthetic data.
  - The live Groq check is still open (see the Phase 5 log); everything on the model's side of the app has so far been tested with
    scripted models and a simulated server.
- **Phase 7 (from Phase 6):** `Pipeline.answer` runs in-process (`scripts/check_pipeline.py` shows how), `make serve` runs the app,
  and `eval/demo.py` is an eleven-prompt list with a judge (`judge(demo, reply, docs)`) to build the golden set's checks on. Several
  of the brief's failure drills already exist: no key or a bad model id (`tests/test_runtime.py`), no index (health `unhealthy`,
  the page's maintenance notice, `tests/e2e`), a mismatched index (refuses to start). `README.md` has the quick start, the API,
  the privacy notes and a limitations section for Phase 7 to complete with the refresh steps and the release.
- `MIN_PLAUSIBLE_HTML = 20_000` (the loader's "is this a real page" floor) may need revisiting if Groww slims its pages.

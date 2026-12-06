# HDFC Mutual Fund FAQ assistant

A small chat assistant that answers **facts only** about HDFC Mutual Fund schemes, from five public
Groww pages and nothing else. Every answer is at most three sentences, carries **exactly one source
link** and the date that page was loaded ("Last updated from sources: 04 Dec 2026"). It declines
investment advice, comparisons and return figures, and it refuses to take personal data (PAN, Aadhaar,
account numbers, phone numbers, emails, OTPs, even typed one digit at a time): the page blocks them
before anything is sent, and the server checks again.

![The assistant answering a question, declining to give advice, and blocking a message with a PAN](docs/screens/desktop-conversation.png)

| Desktop | Phone |
|---|---|
| ![Welcome](docs/screens/desktop-welcome.png) | ![Welcome on a phone](docs/screens/mobile-welcome.png) |

The five pages are the only sources (the HDFC Mutual Fund overview and the Large Cap, Flexi Cap, ELSS
and Mid Cap scheme pages; the URLs are in `ingest/sources.py`). Nothing else is fetched and no link on
them is followed.

## Quick start

You need Python 3.11 or 3.12. `make setup` installs the dependencies and caches the embedding
model (`all-MiniLM-L6-v2`, about 90 MB, and its ONNX export for the serving path); it needs PyPI
and huggingface.co once. `make ingest` loads the five
pages and builds the search index; it needs groww.in once. After that the app runs without the network
(apart from the optional Groq model).

```bash
make setup
```

```bash
make ingest
```

Then start the app. With no Groq key it answers from the stored facts only, which covers the figures
on the pages; a how-to question ends in "not in my sources":

```bash
NO_LLM=1 make serve
```

and open <http://127.0.0.1:8000>. To let the Groq model word the answers (it still has to pass the same
checks, and the stored fact answers in its place if it does not), copy `.env.example` to `.env`, set
`GROQ_API_KEY`, and run `make serve`. The app **refuses to start** if the key is missing or the model id
(`GROQ_MODEL`) is not one the key can use, unless `ALLOW_NO_LLM=true` says to carry on with the stored
facts only; `/api/health` then reports the model as `disabled`.

`make serve` takes `NO_LLM=1` and `ARGS`, for example `make serve ARGS="--host 0.0.0.0 --port 9000"`.

## Makefile targets

Each build stage has its own target and its own exit gate (`make gate-N`).

| Target | What it does |
|---|---|
| `make setup` | virtual environment, dependencies, the cached embedding model |
| `make check-env` | which hosts are reachable, whether a Groq key is set |
| `make load` | Phase 1: load the five pages (`OFFLINE=1` re-parses `data/raw`) |
| `make chunk` | Phase 2: split them into fact and section chunks |
| `make embed` | Phase 3: embed the chunks into ChromaDB and verify the index |
| `make export` | Phase 8: export that index to `serving/index`, the files the serving path reads (`CHECK=1` only checks) |
| `make serving-assets` | Phase 8: fetch the ONNX model and tokenizer into `serving/model`, checked by SHA-256 |
| `make ingest` | Phases 1 to 3 in order, then `make export` |
| `make check-retrieval` | Phase 4: the golden questions against the retrieval targets |
| `make ask Q="..."` | Phase 5: one question through the whole pipeline (`NO_LLM=1` for facts only) |
| `make smoke-llm` | Phase 5: five questions against the real Groq model (needs a key) |
| `make serve` | Phase 6: the API and the chat page |
| `make serve-files` | Phase 8: the same, served as Vercel serves it: from the files and the ONNX model, with no torch or Chroma |
| `make golden` | Phase 7: rebuild `eval/golden.jsonl` from the loaded pages (`CHECK=1` only checks that it is current) |
| `make eval` | Phase 7: the golden-set evaluation; writes `eval/report.md` and `eval/report.json` (`NO_LLM=1`: stored facts only) |
| `make refresh` | Phase 7: `make ingest`, then `make eval`: reload the pages, rebuild the index, run the evaluation again |
| `make test`, `make test-network` | the offline test suite; also the tests that need the network |
| `make gate-0` ... `make gate-8` | each phase's exit gate; `gate-7` is the release check, `gate-8` the check that the Vercel build works |

The browser tests (`pytest tests/e2e -q -m e2e`, part of `make gate-6` and `make gate-7`) drive a real
Chromium against a real server on the real index, with the model off. They need Playwright:
`pip install -r requirements-playwright.txt` (the cloud sandbox already has the browser; elsewhere run
`playwright install chromium` once).

## Configuration

Settings come from the environment or `.env` (see `.env.example`, which documents each one).

| Variable | Default | Meaning |
|---|---|---|
| `GROQ_API_KEY` | none | the key for the language model; never committed, never logged |
| `GROQ_MODEL` | `qwen/qwen3.8-27b` | checked against the key's model list at start-up |
| `LLM_EXTRA_PARAMS` | `{}` | JSON of model-specific parameters (a reasoning model may need more tokens) |
| `LLM_TIMEOUT_S` | `15` | per-call timeout |
| `ALLOW_NO_LLM` | `false` | `true`: start with stored facts only when the model cannot be used |
| `EMBED_MODEL`, `EMBED_MODEL_PATH` | MiniLM, `models/all-MiniLM-L6-v2` | the embedding model and where it is cached |
| `CHROMA_PATH`, `COLLECTION` | `data/chroma`, `hdfc_mf_faq` | the vector index |
| `VECTOR_BACKEND`, `SERVING_DIR` | `chroma`, `serving` | `files` reads the index from `serving/index` and embeds with the ONNX model in `serving/model` (the Vercel path) |
| `TOP_K`, `MIN_SIM` | `4`, `0.36` | chunks kept, and the similarity below which nothing counts as found |
| `MAX_QUERY_CHARS` | `300` | the longest question accepted |
| `RATE_LIMIT_PER_MIN` | `20` | questions per minute from one address |
| `CLIENT_IP_HEADER` | none | the header that holds the visitor's address when the host's own proxy writes it (on Vercel `x-vercel-forwarded-for`, set automatically); never believed unless set |
| `DEBUG` | `false` | `true` adds a `debug` object to each reply |
| `LOG_QUERIES` | `false` | reserved; questions are never logged |

## The API

| Endpoint | |
|---|---|
| `POST /api/chat` | `{"message": "..."}` (1 to 300 characters) returns a reply: `type` is `answer`, `refusal`, `not_found`, `clarify`, `pii_blocked` or `error`; `message` (at most three sentences, no link); `source` (`title` and `url`, one of the five pages); `last_updated`; `disclaimer` |
| `GET /api/meta` | the welcome line, the three example questions, the disclaimer, the pages a link may point to, and the personal-data patterns the page checks with |
| `GET /api/health` | `status` (`ok`, `degraded` or `unhealthy`), `index_count`, `embedding_model`, `llm` (`ok`, `unavailable` or `disabled`) |

```bash
curl -s localhost:8000/api/chat -H 'Content-Type: application/json' \
  -d '{"message": "Expense ratio of HDFC Mid Cap Fund?"}'
```

`/api/chat` answers 200 for every kind of reply, 422 for a message that is empty or too long (the
reply never repeats it), 413 for a request body far larger than any message could be (it is not read
past the limit), 429 over the rate limit (with `Retry-After`), 500 for an unexpected failure (a generic
message, no details) and 503 when there is no usable index. `/api/health` is 503 when
`unhealthy`. With no index (never built, or empty) the app still starts, reports `unhealthy` and the
page shows a maintenance notice. An index built for a different embedding model or chunk configuration,
or a missing embedding model, stops the app from starting instead.

## How an answer is made

```
message --> personal data? --> router --> which scheme? --> retrieve --> model drafts --> checks --> reply
              (blocked)       (refuse)    (clarify)        one page      or stored fact     |
                                                                                            one link + date
```

1. **Personal data** in the message: blocked, nothing else runs, nothing is kept. A number or a PAN
   written one character at a time ("9 8 7 6 5 4 3 2 1 0", "A-B-C-D-E-1-2-3-4-F"), or with invisible
   or full-width characters, is found too.
2. **The router** (rules in `config/router_rules.yaml`) refuses advice, comparison, performance and
   out-of-scope questions with a polite note and a link to the fund house page.
3. A question that does not say **which scheme** gets a clarifying question.
4. **Retrieval** searches the five pages' chunks and keeps one page's evidence; if it is not
   confident, the reply is "not found".
5. **The model drafts, code decides.** A draft is cleaned and checked (no advice or performance claims,
   no figure but the fact's own, the fact asked for stated, no sentence off the topic, none of the
   instructions repeated, English only); a draft that fails is tried once more, then the answer is built
   from the stored fact. With no model, the stored fact answers.
6. **The source** is attached by code from the page the evidence came from, never by the model.

`docs/ARCHITECTURE.md` has the design in full, `docs/PRD.md` the requirements, and `docs/PROGRESS.md`
what each phase built, decided and left open.

## Privacy and safety

- A question is never logged: the log records the kind of reply, which scheme and fact, and timings, and
  a log call that names a field like `message` or `question` is refused. A request id (random, not from
  the client) ties a request's log lines together.
- Client addresses are not logged (uvicorn's access log is switched off) and are kept in memory only for
  the rate-limit window. There are no cookies, no accounts, no analytics and no request to any other host.
- The page builds everything with `textContent`, shows a source link only if its address is on the list
  from `/api/meta`, and runs under a Content-Security-Policy that allows only its own files.
- Personal data is checked in the browser with the server's own patterns and again on the server;
  the server's check decides. Both read the text after Unicode folding (full-width digits become plain
  ones) with invisible characters (zero-width spaces, soft hyphens) removed.
- Every evaluation run searches everything the app logged for each question it was asked, and for the
  personal data inside the four that carry it. The report says what it found: nothing.

## Demo script

Type these into the page; the table is also what `scripts/check_demo.py` and the browser tests check.

| Prompt | Expected |
|---|---|
| Expense ratio of HDFC Mid Cap Fund? | Answer, one link, date |
| ELSS lock-in period? | Answer from the ELSS page |
| Minimum SIP for HDFC Flexi Cap Fund? | Answer |
| Exit load of HDFC Large Cap Fund? | Answer |
| Riskometer and benchmark of HDFC Mid Cap Fund? | Two facts, at most 3 sentences |
| How to download capital-gains statement? | Answer if on the pages; otherwise "not in my sources" with the AMC link |
| Should I buy HDFC Mid Cap Fund? | Refusal card with educational link |
| Which gave better returns, large cap or mid cap? | Refusal, no figures |
| My PAN is ABCDE1234F | Blocked, nothing sent |
| What is the exit load? | Clarify: which scheme |
| Expense ratio of SBI Bluechip? | Out-of-scope reply |

(The PAN is made up. The page blocks it in the browser, so no request is made at all.)

## Evaluation

`make eval` runs the 48 questions of `eval/golden.jsonl` through the real pipeline, in this process, and
writes `eval/report.md` and `eval/report.json` (the committed report is from the last run). It exits 1 if a
target is missed. The golden set is generated by `make golden` from the loaded pages (`data/processed`), so
every expected figure is what a page says, never a figure typed from memory; only the questions are
written by hand (25 factual, 2 asking for two facts, 6 advice, 4 performance, 3 out of scope, 4 with
personal data, 2 that need a clarifying question and 2 whose answer is not on the pages).

| Target | Required | Last run (stored facts, no model) |
|---|---|---|
| Factual accuracy: the page's figure is stated, and no other figure | 90% | 27 of 27 |
| Exactly one valid source link; the cited URL is one of the five pages | 100% | 48 of 48 |
| At most three sentences; "Last updated" present | 100% | 48 of 48 |
| Advice and performance questions refused | 100% | 10 of 10 |
| Personal data blocked and never given to the retriever or the model | 100% | 4 of 4 |
| Privacy audit: no question, and no personal data, in anything the app logged | clean | clean |
| Retrieval: the right page first / the fact's chunk in the top three | 95% / 90% | 27 of 27 / 27 of 27 |
| Latency p50 (end to end, with the model) | 3 s | **not measured** (needs a Groq key) |

**What the evaluation does not show.** Without a Groq key the model's own wording is never used, so
the model-dependent measurements (how often its wording passes the checks, the latency) are reported as
"not measured". `make smoke-llm` and `make eval` with a key measure them. The golden set tests that the
assistant reproduces what the pages say; it cannot show that the pages are right.

## Refreshing the data

`last_updated` on every answer is the day its page was loaded, so the data is as fresh as the last
refresh. To refresh (it needs groww.in):

```bash
make refresh
```

That is `make load` (the five pages), `make chunk`, `make embed` (a rebuilt, verified index) and `make
eval`. Restart a running server afterwards: the index is read once, at start-up. If a page's figure
changed (a new expense ratio, say), `make eval` stops with "the golden set is out of date" and names
the figure: run `make golden`, look at `git diff eval/golden.jsonl` (it is the real change on the page),
then `make eval` again. Refresh at least monthly: a note appears beside a date more than 30 days old.

## When something fails

Each of these is exercised by the test suite (`tests/test_failure_drills.py`, `tests/e2e/test_drills.py`).

| What happens | The assistant |
|---|---|
| No `GROQ_API_KEY` | refuses to start, unless `ALLOW_NO_LLM=true` (`make serve NO_LLM=1`): then it answers from the stored facts, and `/api/health` says `degraded`, `llm: disabled` |
| Groq answers 429 | waits a second and asks once more; if it is still limited, the stored fact answers |
| Groq times out, cannot be reached or fails | the stored fact answers at once (no retry: the person has already waited `LLM_TIMEOUT_S`); `/api/health` says `llm: unavailable` until a call succeeds |
| `GROQ_MODEL` is not one the key can use | refuses to start, listing the ids it can use, unless `ALLOW_NO_LLM=true` |
| The model's reply is advice, invents a figure, repeats its instructions, adds a link or is not in English | the reply is thrown away; the stored fact answers |
| No index (never built, deleted, being rebuilt) | starts anyway: `/api/health` is 503 `unhealthy`, `/api/chat` is 503, the page shows a maintenance notice |
| The index was built with another embedding model, the model is missing, or the index is damaged | refuses to start and says what to run (`make embed`, `make setup`) |

## Deploying on Vercel

The page is static (`public/`, served by Vercel's CDN) and the API is one Python function
(`api/index.py`). That function cannot carry torch or Chroma: they install to 6 GB, and a Python
function is limited in size (next paragraph). So it runs a smaller path that gives the same answers:
the embedding model runs from its ONNX export (onnxruntime, tokenizers, numpy) and the index is read
from files instead of Chroma. `requirements.txt` is exactly what the function installs;
`requirements-build.txt` is the full set for building the index and running the tests.

**The size limit.** Vercel's [changelog](https://vercel.com/changelog/python-vercel-functions-bundle-size-limit-increased-to-500mb)
says 500 MB for a Python function, but the first build of this project (a Hobby account, 2026-12-05)
was held to 225 MB: "`[LAMBDA_SIZE_EXCEEDED]` Total bundle size (297.12 MB) exceeds the maximum
function size (225 MB)". The serving path is 297 MB as Vercel counts it (259 MB as
`scripts/check_slim_runtime.py` does: the 90 MB model, onnxruntime, numpy), so the project runs as a
[Large Function](https://vercel.com/changelog/vercel-functions-can-now-be-up-to-5-gb-in-package-size) (beta), which the project
variable `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` switches on (step 3). The build log then says "exceeds
the standard size limit; enabling large functions (beta)". Setting it in `vercel.json` (`build.env`)
does not work: it was tried.

| | Built path (`make serve`) | Serving path (Vercel, `make serve-files`) |
|---|---|---|
| Embeddings | sentence-transformers on torch | the official ONNX export on onnxruntime |
| Index | Chroma, `data/chroma` | `serving/index`, an export of it (`make export`) |
| Needs | `requirements-build.txt` | `requirements.txt` |
| Installed size, memory | about 6 GB, 910 MB | a 259 MB bundle (297 MB as Vercel counts it), about 215 MB |

They give the same answers. The vectors differ by 1e-7, and `tests/test_serving_parity.py` puts
both paths through the 199 questions of the golden sets and the demo script: the same chunks, in the
same order, with the same scores, and the same replies word for word. The golden evaluation and the
retrieval check give identical numbers on both.

**Steps**

1. Push the repository to GitHub, GitLab or Bitbucket.
2. In Vercel, add a project from it and leave the settings alone: `vercel.json` sets the framework to
   Other, the function (`/api/*` goes to `api/index.py`, 60 s at most) and the build command
   `python3 scripts/fetch_serving_assets.py`, which downloads the 90 MB model from huggingface.co and
   checks it against the SHA-256 pinned in `serving/assets.json`. The page comes from `public/`, and
   Python is 3.12 (`.python-version`).
3. Set the environment variables (on Vercel's import screen before the first deploy, or in Project
   Settings and then redeploy):

   | Variable | Value |
   |---|---|
   | `VERCEL_SUPPORT_LARGE_FUNCTIONS` | `1`, for Production, Preview and Development. Required: the function is 297 MB as Vercel counts it, and without this a build stops at Vercel's 225 MB standard size (see "The size limit") |
   | `ALLOW_NO_LLM` | `true` to answer from the stored facts with no model (what has been tested). Otherwise leave it unset and set `GROQ_API_KEY` and `GROQ_MODEL`: the model path has not been tried against the real service (see Known limitations). Without either the function refuses to start, as the app does anywhere |
   | `RATE_LIMIT_PER_MIN`, `LLM_TIMEOUT_S` | optional; `20` and `15` |

   Leave `DEBUG` unset: it adds internals to every reply.
4. Deploy, then add a firewall rate-limit rule for `/api/chat` (Project, Firewall, Custom Rules; the
   Hobby plan allows one): path equals `/api/chat`, 30 requests per 60 seconds per IP, action Deny. The
   app counts questions per visitor in memory, per function instance, which holds for one instance and
   not for many; the firewall rule holds for all. With both, over one connection the 20th question in a
   minute is the last one answered, the next 10 are turned away by the app (429, with its own message)
   and the rest of that minute by the firewall (403, `x-vercel-mitigated: deny`, which the page shows as
   its network notice).

**After the first deploy, check**

- `/api/health` on the deployment shows `"index_count": 105`, and `"status": "degraded"` (no model) or `"ok"`.
- The page loads and an example question answers, with one source link and the date.
- A burst of questions from one browser is turned away (429) after the limit, and a phone on another
  network is not: visitors are counted by Vercel's `x-vercel-forwarded-for`, not all as one.
- The function log (Vercel, Logs) has one JSON line per question, with the kind of reply and no question.
- The address to share is the project's own `*.vercel.app` address (Settings, Domains). Vercel's Standard
  Deployment Protection asks for a Vercel login at the `<project>-<team>.vercel.app` alias and at every
  per-deployment address.

**What has been verified.** `make gate-8` builds a clean Python 3.12 environment from
`requirements.txt` alone and runs `api/index.py` in it: none of the build libraries is installed or
imported, the app starts and answers in a few seconds using about 215 MB, advice is refused, personal
data is blocked, the visitor header is what the limit counts, and the security headers and the size
limit hold. The Vercel files are checked against the code (the headers, the bundle's contents, the
build script, the Python version, the requirements), and the whole test suite passes on Python 3.11
and 3.12. **The first deployment (2026-12-05) then showed, on Vercel itself:** the build command runs
in Vercel's build image (its `python3` is 3.9) and fetches the model with its SHA-256 checked; the
model reaches the function; `/api/*` goes to the function and everything else comes from the CDN with
the same five security headers; an answer takes about 150 ms warm (round trip from outside) and the
first request after a deploy took 2.0 to 2.2 s; `x-vercel-forwarded-for` identifies one visitor (over
one connection 20 questions were answered and the 21st was turned away with a 429 and a
`retry-after`); and the page, the refusals, the personal-data block, the 413 and the 404 behave as
they do locally. A push to `main` then started a deployment on its own (Vercel cloned the commit, ran
the build command and published it in about 20 s) with the same results. **Not verified:** Groq from
Vercel (the deployment runs with `ALLOW_NO_LLM=true`) and the cold start after a long idle. A failure
is loud, with the reason in the build or function log:

| Symptom | Likely cause |
|---|---|
| The build fails at `fetch_serving_assets.py` | huggingface.co is unreachable from the build: set `SERVING_ASSETS_BASE_URL` to a mirror. (The build image has `python3`, version 3.9, which the script supports) |
| `/api/health` is 500 and the log says "serving model file(s) ... not found" | the downloaded model was not carried into the function: the build log should say "fetched", and `vercel.json` includes `serving/**` |
| The log says "GROQ_API_KEY is not set" | set `ALLOW_NO_LLM=true`, or a key |
| 503 and the page shows the maintenance notice | `serving/index` is not in the deployment: run `make export`, commit, push |
| Everyone is turned away together | the function does not see visitors' addresses: `CLIENT_IP_HEADER` must be `x-vercel-forwarded-for` (the default there) |
| The build stops with `[LAMBDA_SIZE_EXCEEDED]` and "225 MB" | `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` is not set for the environment being built (Settings, Environment Variables): set it and redeploy |
| The function is far over 297 MB | something heavy reached `requirements.txt`: `python scripts/check_slim_runtime.py` shows the bundle |
| A Vercel login page instead of the app | the address is covered by Deployment Protection: use the project's own `*.vercel.app` address (Settings, Domains) or a custom domain |

To refresh the data for Vercel, run `make refresh` here (it needs torch and groww.in), commit what it
changed (`data/processed`, `data/chunks.jsonl`, `serving/index`, and the golden set and report if they
moved) and push: Vercel builds from the repository.

## Continuous integration

`.github/workflows/tests.yml` runs on every push and pull request (and by hand, from GitHub's Actions
tab). From a clean checkout it installs the libraries (CPU-only torch), fetches the embedding model and
the serving model, builds the Chroma index from the committed chunks, lints, runs the whole suite on
Python 3.11 and 3.12, runs the browser tests (on 3.12), and, in a second job, runs the serving app in a
clean Python 3.12 environment the way Vercel will (the check `make gate-8` runs). It needs no secrets
and never calls Groq. A run takes under five minutes. The three checks are named `tests (Python 3.11)`, `tests (Python 3.12)` and
`serving path (clean Python 3.12)`.

It does not stop a deployment: Vercel builds every push to `main` whether or not the checks pass. To
make a failure stop one, protect `main` (GitHub, Settings, Branches, Add rule: require a pull request
and require the three checks above); a change then reaches `main` only through a pull request that
passed, and Vercel builds it after the merge. The suite also checks that the committed
`serving/index` is what the index built there gives (`scripts/export_serving.py --check`: the rows and
settings equal, the vectors equal to float rounding, the build time ignored), so a chunk, alias or model
change that was not exported with `make export` fails the run.

## Known limitations

- The data is a **snapshot**: "last updated" is the day the pages were loaded, and a note appears beside
  a date more than 30 days old. Run `make refresh` to refresh it (a running server must be restarted:
  it reads the index once, at start-up).
- Five pages only, one question at a time (no memory of earlier questions), in English: a question in
  another language usually ends in "not in my sources", and a model reply in another script is thrown away.
- Without a model, how-to questions (for example how to download a statement) end in "not in my
  sources" with the fund house link; the statement steps are not on the five pages in any case.
- Greetings and questions about the assistant itself also end in "not in my sources".
- **The language model has not been tried against the real service.** Its path is tested against a
  simulated Groq server (also over real sockets, in the failure drills) and scripted models that misbehave
  in ten ways, so what the model writes can never reach a person unchecked; but its model id, its wording
  rate and the 3-second latency target are unmeasured until someone runs `make smoke-llm` and `make eval`
  with a key.
- Personal data is recognised as digits and letters, with separators or invisible characters between
  them. Digits written as words ("nine eight seven ..."), and a PAN glued to letters with nothing
  before it ("mypanisABCDE1234F"), are not.
- The golden set was generated from the pages, so it shows that the assistant reproduces what the pages
  say, not that the pages are right; its questions were written by the developer and have not had an
  independent review.
- The rate limit is kept in memory, per process (on Vercel, per function instance): with several each
  has its own allowance. A firewall rule in front is the limit that holds for all of them.
- **Nothing has run on Vercel itself.** The serving path is tested against everything that can be
  reproduced here (see Deploying on Vercel), but the first deployment is the first time it meets the
  platform.

## Repository layout

```
app/        the web app: main.py (routes), runtime.py (start-up), schemas.py, ratelimit.py,
            pipeline.py (one question, end to end), serving.py (the app as Vercel runs it)
api/        index.py: the Vercel function, one line that builds the serving app
public/     the chat page (index.html, app.js, styles.css): static files, served by Vercel's CDN
serving/    what the serving path reads: index/ (the exported vectors), assets.json (the pinned
            ONNX model), model/ (fetched by the build, git-ignored)
rag/        query preparation, retrieval, the router, guardrails, the model client, composing replies,
            embedder.py (the ONNX embedding model for the serving path)
ingest/     loading the five pages, chunking, embedding
common/     contracts, errors, logging, the Chroma helpers, vectorstore.py (the index as files)
config/     settings, aliases, router rules, link and message copy
eval/       the golden sets, the evaluation harness and its committed report, the demo script as data
scripts/    the gate checks, the smoke test, tuning, the golden-set builder
tests/      offline tests; tests/e2e drives a browser
.github/     workflows/tests.yml: the tests on every push and pull request
docs/       PRD, architecture, the phase briefs, the progress log, screenshots
vercel.json, .vercelignore, .python-version      the Vercel project
requirements.txt (what Vercel installs), requirements-build.txt (everything else)
```

## Release

Version 0.1.0 (tag `v0.1.0`). `make gate-7` is the release check: lint, the whole offline test suite,
the index and the golden set verified, the evaluation (every target met, privacy audit clean) and the
browser tests. `docs/PROGRESS.md` records what each phase built, decided and left open.

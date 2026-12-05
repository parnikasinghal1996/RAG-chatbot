# HDFC Mutual Fund FAQ assistant

A small chat assistant that answers **facts only** about HDFC Mutual Fund schemes, from five public
Groww pages and nothing else. Every answer is at most three sentences, carries **exactly one source
link** and the date that page was loaded ("Last updated from sources: 04 Dec 2026"). It declines
investment advice, comparisons and return figures, and it refuses to take personal data (PAN, Aadhaar,
account numbers, phone numbers, emails, OTPs): the page blocks them before anything is sent, and the
server checks again.

![The assistant answering a question, declining to give advice, and blocking a message with a PAN](docs/screens/desktop-conversation.png)

| Desktop | Phone |
|---|---|
| ![Welcome](docs/screens/desktop-welcome.png) | ![Welcome on a phone](docs/screens/mobile-welcome.png) |

The five pages are the only sources (the HDFC Mutual Fund overview and the Large Cap, Flexi Cap, ELSS
and Mid Cap scheme pages; the URLs are in `ingest/sources.py`). Nothing else is fetched and no link on
them is followed.

## Quick start

You need Python 3.11. `make setup` installs the dependencies and caches the embedding model
(`all-MiniLM-L6-v2`, about 90 MB); it needs PyPI and huggingface.co once. `make ingest` loads the five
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
| `make ingest` | Phases 1 to 3 in order |
| `make check-retrieval` | Phase 4: the golden questions against the retrieval targets |
| `make ask Q="..."` | Phase 5: one question through the whole pipeline (`NO_LLM=1` for facts only) |
| `make smoke-llm` | Phase 5: five questions against the real Groq model (needs a key) |
| `make serve` | Phase 6: the API and the chat page |
| `make test`, `make test-network` | the offline test suite; also the tests that need the network |
| `make gate-0` ... `make gate-6` | each phase's exit gate |

The browser tests (`pytest tests/e2e -q -m e2e`, part of `make gate-6`) drive a real Chromium against a
real server on the real index, with the model off. They need Playwright:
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
| `TOP_K`, `MIN_SIM` | `4`, `0.36` | chunks kept, and the similarity below which nothing counts as found |
| `MAX_QUERY_CHARS` | `300` | the longest question accepted |
| `RATE_LIMIT_PER_MIN` | `20` | questions per minute from one address |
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
reply never repeats it), 429 over the rate limit (with `Retry-After`), 500 for an unexpected failure
(a generic message, no details) and 503 when there is no usable index. `/api/health` is 503 when
`unhealthy`. With no index (never built, or empty) the app still starts, reports `unhealthy` and the
page shows a maintenance notice. An index built for a different embedding model or chunk configuration,
or a missing embedding model, stops the app from starting instead.

## How an answer is made

```
message --> personal data? --> router --> which scheme? --> retrieve --> model drafts --> checks --> reply
              (blocked)       (refuse)    (clarify)        one page      or stored fact     |
                                                                                            one link + date
```

1. **Personal data** in the message: blocked, nothing else runs, nothing is kept.
2. **The router** (rules in `config/router_rules.yaml`) refuses advice, comparison, performance and
   out-of-scope questions with a polite note and a link to the fund house page.
3. A question that does not say **which scheme** gets a clarifying question.
4. **Retrieval** searches the five pages' chunks and keeps one page's evidence; if it is not
   confident, the reply is "not found".
5. **The model drafts, code decides.** A draft is cleaned and checked (no advice or performance claims,
   every figure present in the page text, the fact asked for stated); a draft that fails is tried once
   more, then the answer is built from the stored fact. With no model, the stored fact answers.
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
  the server's check decides.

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

## Known limitations

- The data is a **snapshot**: "last updated" is the day the pages were loaded, and a note appears beside
  a date more than 30 days old. Re-run `make ingest` to refresh it.
- Five pages only, one question at a time (no memory of earlier questions).
- Without a model, how-to questions (for example how to download a statement) end in "not in my
  sources" with the fund house link; the statement steps are not on the five pages in any case.
- Greetings and questions about the assistant itself also end in "not in my sources".
- The language model path has been tested against a simulated Groq server and scripted models, not yet
  against the real service (`make smoke-llm` does that once a key is available).

## Repository layout

```
app/        the web app: main.py (routes), runtime.py (start-up), schemas.py, ratelimit.py,
            pipeline.py (one question, end to end), static/ (the chat page)
rag/        query preparation, retrieval, the router, guardrails, the model client, composing replies
ingest/     loading the five pages, chunking, embedding
common/     contracts, errors, logging, the Chroma helpers
config/     settings, aliases, router rules, link and message copy
eval/       the golden sets and the demo script as data
scripts/    the gate checks, the smoke test, tuning
tests/      offline tests; tests/e2e drives a browser
docs/       PRD, architecture, the phase briefs, the progress log, screenshots
```

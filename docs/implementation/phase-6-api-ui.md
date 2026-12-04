# Phase 6: API and UI

**Size:** L | **Depends on:** Phase 5 (UI markup and styling can start after Phase 0 against a mock) | **Architecture refs:** sections 4, 5.6, 8, 11

## 1. Goal

Serve the pipeline over a small FastAPI app and ship a professional, Groww-style chat UI: conversation on top, input box fixed at the bottom, welcome line, three example questions, and the "Facts-only. No investment advice." note.

## 2. Prerequisites

- Phase 5 gate passed; the index from Phase 3 exists.
- Playwright and Chromium for the browser test (`playwright install chromium` locally; already present in the cloud sandbox, so do not reinstall there).

## 3. Deliverables

```
app/{main,schemas,ratelimit}.py
app/static/{index.html,styles.css,app.js}
tests/{test_api.py,test_ratelimit.py}   tests/e2e/test_ui_smoke.py
README.md (quick start + demo script)
```

## 4. Tasks

1. **`app/schemas.py`.** `ChatRequest(message: str)`, stripped, 1 to `max_query_chars` characters, control characters removed. `ChatResponse` is re-exported from `common/models.py`.
2. **`app/main.py`.**
   - `lifespan`: load settings and corpus info; build `Retriever` and `warm()` it; run `check_model()` for the LLM. If the LLM check fails and `ALLOW_NO_LLM` is false, **raise at startup with a clear message**; if true, run in deterministic-only mode and report it in `/api/health`. Store the `Pipeline` on `app.state`.
   - `POST /api/chat`: sync endpoint calling `pipeline.answer`. An unexpected exception returns `type="error"` with a generic message and no details.
   - `GET /api/meta`: welcome line, three examples and disclaimer (from `messages.yaml`), corpus list `{source_id, title, url, last_updated}`, `pii_patterns` as `{kind, pattern, flags}` generated from `PII_PATTERNS`, and `max_query_chars`.
   - `GET /api/health`: `{status: ok|degraded|unhealthy, index_count, embedding_model, llm: ok|unavailable|disabled}`.
   - Mount `app/static` at `/` last so API routes win.
3. **`app/ratelimit.py`.** In-memory sliding window per client host, `RATE_LIMIT_PER_MIN` (default 20). Over the limit returns HTTP 429 with a `type="error"` body. Never log client addresses.
4. **UI structure** (`index.html`): `header.topbar`, `main#thread` (`aria-live="polite"`) holding `section#welcome` (heading, one-line welcome, three chips), and `footer.composer` with a form (auto-growing textarea limited to 300 characters, send button) and `p.disclaimer` reading exactly "Facts-only. No investment advice.".
5. **Styling** (`styles.css`). Design tokens on `:root`: accent `#00B386`, near-black text `#1F2933`, muted `#6B7785`, surface `#F6F8FA`, border `#E4E8EC`, white background, refusal tint `#FFF6E5` with border `#F2C46D`, radius 14px. System font stack (no external font fetch). Thread and composer centered at max 760px; composer pinned to the bottom with safe-area padding; responsive down to 360px wide; visible focus rings; respects `prefers-reduced-motion`. Light theme only (per PRD).
6. **Behaviour** (`app.js`, no framework):
   - `loadMeta()`, then render welcome and chips from `/api/meta`; clicking a chip sends that question.
   - `send(text)`: client-side PII check using `pii_patterns` from `/api/meta` (blocks locally with the same message and sends nothing); otherwise add the user bubble, a typing indicator, `POST /api/chat`, then `renderResponse`.
   - Enter sends, Shift+Enter adds a newline; input disabled while sending; thread auto-scrolls; welcome block hides after the first message.
   - `renderResponse`: **AnswerCard** (message, one "Source" link chip, "Last updated from sources: DD Mon YYYY"); **RefusalCard** (amber, same footer) for `refusal`, `clarify`, `not_found`, `pii_blocked`; error toast for `error`.
   - Security: build the DOM with `textContent` only (never `innerHTML`); render a source link only if its URL is in the `/api/meta` corpus list; links open with `target="_blank" rel="noopener noreferrer"`.
   - Optional note when `last_updated` is over 30 days old.
7. **README.** Quick start, the Makefile phase targets, env vars, and the demo script below.

## 5. Tests

- `test_api` (FastAPI `TestClient`, fake pipeline): chat returns the `ChatResponse` shape; empty and over-long messages return 422; PII message returns `pii_blocked`; meta has exactly 3 examples, the exact disclaimer and PII patterns; health reports states; static `index.html` served; unexpected exception gives `type="error"` without a stack trace.
- `test_ratelimit`: the 21st request in a minute returns 429; window resets; no address appears in logs.
- Startup: invalid model with `ALLOW_NO_LLM=false` fails to start; with `true` starts and health shows `disabled`.
- `e2e/test_ui_smoke` (`@e2e`, server started with `ALLOW_NO_LLM=true` on the real index): welcome line, 3 chips and the exact disclaimer are visible; clicking a chip yields one answer card with exactly one link; a `<script>` payload in the input renders as plain text; a PAN-like input is blocked client-side with no request; screenshots at 1440px and 390px widths saved to `docs/screens/`.

## 6. Demo script (put in README)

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

## 7. Commands

```bash
make serve                     # http://127.0.0.1:8000
pytest tests/e2e -q -m e2e
```

## 8. Exit gate (`make gate-6`)

`make gate-6` = `pytest tests/test_api.py tests/test_ratelimit.py -q && pytest tests/e2e -q -m e2e`, and:
- [ ] All 11 demo prompts behave as listed.
- [ ] Screenshots at desktop and mobile widths show the layout, with no horizontal scroll at 390px.
- [ ] Input is pinned to the bottom, answers appear above, the disclaimer text is exact.
- [ ] Startup fails fast on a bad model ID unless `ALLOW_NO_LLM=true`.

## 9. Out of scope

Accounts, chat history persistence, dark mode, analytics, streaming responses, multi-turn memory.

## 10. Handoff to Phase 7

A running app (`make serve`) and `Pipeline.answer` usable in-process by the eval harness.

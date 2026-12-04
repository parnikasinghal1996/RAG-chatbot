# PRD: HDFC Mutual Fund FAQ Assistant (Groww-style, Facts-Only)

| | |
|---|---|
| **Status** | Draft v1.0 (demo / prototype) |
| **Date** | 2026-12-04 |
| **Platform reference** | Groww (https://groww.in) |
| **AMC in scope** | HDFC Mutual Fund |

---

## 1. Overview

A small RAG-based chatbot that answers **factual** questions about selected HDFC Mutual Fund schemes (expense ratio, exit load, minimum SIP, ELSS lock-in, riskometer, benchmark, statement download) using **only five whitelisted public Groww pages**. Every answer carries exactly one source link and a "Last updated from sources" date. It refuses advice, opinion, portfolio and performance questions with a polite facts-only message plus an educational link.

### 1.1 Problem
Retail users comparing schemes and support/content teams answer the same MF factual questions repeatedly. Facts are scattered across scheme pages; users need a fast, trustworthy, citation-backed answer without being nudged toward an investment decision.

### 1.2 Goals
1. Accurate, grounded answers to factual MF queries, ≤3 sentences, with one citation.
2. Zero investment advice, zero return/performance computation or comparison.
3. Zero PII accepted or stored.
4. A clean, professional, ChatGPT/Claude-style UI suitable for a Groww-like product.
5. A pipeline where each RAG stage (Load → Chunk → Embed → Retrieve → Generate) is a separate, independently runnable and testable phase.

### 1.3 Non-Goals
- Buy/sell/hold recommendations, scheme ranking, portfolio review, SIP/return calculators.
- Crawling any link beyond the five given URLs.
- User accounts, chat history persistence across sessions, transactions.
- Real-time NAV or live data (the corpus is a point-in-time snapshot).

### 1.4 Target Users
| User | Need |
|---|---|
| Retail investor comparing schemes | Quick facts (expense ratio, exit load, min SIP) |
| Support / content team | Consistent, cited answers to repetitive questions |

---

## 2. Corpus (Scope)

**Strictly these 5 pages. No internal-link following, no other sites.**

| # | Page | URL |
|---|---|---|
| 1 | AMC overview: HDFC Mutual Fund | https://groww.in/mutual-funds/amc/hdfc-mutual-funds |
| 2 | Large Cap: HDFC Large Cap Fund Direct Growth | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth |
| 3 | Flexi Cap: HDFC Flexi Cap Direct Plan Growth | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth |
| 4 | ELSS: HDFC ELSS Tax Saver Fund Direct Plan Growth | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth |
| 5 | Mid Cap: HDFC Mid Cap Fund Direct Growth | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth |

Each chunk carries metadata: `source_url`, `scheme_name`, `page_type` (amc | scheme), `section`, `scraped_at`.

**Source-quality note:** the brief asks for "official public pages". Groww is a distribution platform, not the AMC/AMFI. For the demo, the five Groww pages are the sole allowed sources as instructed; the UI will not claim they are AMC-issued documents. See Open Questions.

---

## 3. Functional Requirements

### 3.1 Supported query types (answered)
| Category | Example |
|---|---|
| Expense ratio | "Expense ratio of HDFC Mid Cap Fund?" |
| Exit load | "Exit load of HDFC Large Cap Fund?" |
| Minimum SIP / lumpsum | "Minimum SIP for HDFC Flexi Cap?" |
| ELSS lock-in | "ELSS lock-in period?" |
| Riskometer / benchmark | "Riskometer and benchmark of HDFC Mid Cap?" |
| Fund facts | Fund manager, AUM, launch date, category, as shown on the pages |
| How-to | "How to download capital-gains statement?" (see 3.4) |

### 3.2 Refused query types
| Type | Example | Behaviour |
|---|---|---|
| Advice / opinion | "Should I buy/sell/switch?", "Which is best?" | Polite refusal + educational link |
| Portfolio-specific | "Is my portfolio balanced?" | Refusal |
| Performance | "Which gave better returns?", "Compute 5Y CAGR" | Refuse to compute/compare; link to the scheme page (factsheet link, see 3.4) |
| PII shared | PAN, Aadhaar, account no., OTP, email, phone | Block, warn user not to share, do not process or log |
| Out of corpus | Other AMCs/schemes, general questions | "I only cover these 4 HDFC schemes and the AMC page" + link |

Refusal template: *"I can only share facts about these schemes, not investment advice. For learning more, see: <educational link>."* Educational link choice: a link within the allowed corpus (AMC overview page) unless a dedicated approved educational URL is added (Open Question 2).

### 3.3 Answer format (hard constraints)
- ≤ 3 sentences.
- Exactly **one** source URL (the page the retrieved chunk came from).
- Footer line: `Last updated from sources: <date>` (date = scrape timestamp of the cited page).
- No performance claims, no recommendations, no hedged "I think you should…".
- If retrieval confidence is low or the fact is absent: say it isn't available in the sources and link the most relevant page. Never guess.

### 3.4 Statement and factsheet questions
The five pages may not contain statement-download steps. If the answer is not in the corpus, the assistant replies that the detail isn't in its sources and links the AMC overview page, rather than inventing steps or scraping extra pages. Performance questions link to the scheme page as the nearest source (factsheet link only if present on that page, extracted from page text, not crawled).

### 3.5 PII Handling
- Regex + pattern guard runs **before** any retrieval or LLM call: PAN (`[A-Z]{5}[0-9]{4}[A-Z]`), Aadhaar (12 digits), phone (10-digit Indian mobiles), email, OTP-like (4-8 digit with "OTP" context), account-number-like long digits.
- On match: input is discarded, a warning is shown, nothing is sent to Groq, nothing is logged or stored.
- Logs store no raw user queries by default (only query category + latency).

---

## 4. UX / UI Requirements

Layout like Claude/ChatGPT: scrolling conversation on top, fixed input bar at the bottom.

| Element | Spec |
|---|---|
| Header | Groww-like minimal bar: logo placeholder, "MF FAQ Assistant", HDFC Mutual Fund tag |
| Welcome | One line: "Hi! Ask me factual questions about HDFC Mutual Fund schemes." |
| Example questions | 3 clickable chips: "Expense ratio of HDFC Mid Cap Fund?", "ELSS lock-in period?", "Minimum SIP for HDFC Flexi Cap Fund?" |
| Disclaimer | Persistent note near the input: **"Facts-only. No investment advice."** |
| Answer card | Answer text, a single "Source" link, "Last updated from sources: <date>" |
| Refusal card | Visually distinct (neutral/amber tone), with the educational link |
| Input | Bottom-fixed, multi-line, Enter to send, loading/typing state |
| Style | Groww-inspired palette (teal/green accent `#00B386`-ish, white background, clean sans-serif), responsive, light theme; accessible contrast, keyboard navigable |

**Stack suggestion:** Streamlit or Chainlit for fastest demo; React + FastAPI if a more polished UI is wanted. Decision in Open Questions; default is FastAPI backend + lightweight React/HTML front end for full layout control.

---

## 5. Architecture: Phased RAG

Each stage is its own module with a CLI entry point and its own on-disk output, so each can be built, run and tested independently. This is the explicit demo requirement.

```
Phase 1 Loading → Phase 2 Chunking → Phase 3 Embedding → Phase 4 Retrieval → Phase 5 Generation + Guardrails → Phase 6 UI
```

| Phase | Module | Input → Output | Notes |
|---|---|---|---|
| **1. Loading** | `ingest/load.py` | 5 URLs → `data/raw/*.html` + `data/processed/*.json` (clean text + metadata) | Fetch only the 5 whitelisted URLs (hard-coded allowlist, link-following disabled). Groww pages are Next.js; extract from embedded `__NEXT_DATA__` JSON where available, otherwise render with Playwright. Record `scraped_at`. Respect robots.txt/ToS; polite rate limit. |
| **2. Chunking** | `ingest/chunk.py` | processed JSON → `data/chunks.jsonl` | See 5.1 |
| **3. Embedding** | `ingest/embed.py` | chunks → ChromaDB collection | Model `sentence-transformers/all-MiniLM-L6-v2` (384-d, normalized). Persistent Chroma at `data/chroma/`. Cosine similarity. |
| **4. Retrieval** | `rag/retrieve.py` | query → top-k chunks (+scores) | k=4, optional metadata filter by scheme when the query names one; similarity threshold for "not found". |
| **5. Generation** | `rag/generate.py`, `rag/guardrails.py` | query + chunks → answer JSON | LLM via Groq API; strict system prompt; post-validation (≤3 sentences, one URL, no banned phrases). |
| **6. UI/API** | `app/` | HTTP chat endpoint + front end | Stateless; session-only memory. |

### 5.1 Chunking strategy (chosen)
**Section-aware, key-fact-first chunking.**
- Split each page by its logical sections (Fund details, Expense ratio & exit load, Minimum investments, Riskometer/benchmark, Fund manager, About AMC…).
- Within a section, ~120-200 token chunks (counted with the embedding model's own tokenizer) with ~30 token overlap, never splitting a label from its value. all-MiniLM-L6-v2 truncates input at 256 word-piece tokens, so larger chunks would silently lose their tail.
- Every chunk is prefixed with `"{scheme_name} | {section}:"` so the embedding captures which scheme it belongs to (critical: five pages share near-identical field names).
- Key-value facts (expense ratio, exit load, min SIP, lock-in, benchmark, riskometer) also emitted as small standalone "fact" chunks for precise retrieval.
- Rationale: the pages are short and structured; naive fixed-size chunking would blur scheme identity and mix figures between schemes.

### 5.2 LLM
- Provider: Groq (key from `GROQ_API_KEY` env var, never committed).
- Model: configured as `qwen/qwen3.8-27b` per brief, set via `GROQ_MODEL` env var. **I could not verify this exact ID exists on Groq**; the implementation must validate it against Groq's model list at startup and fail with a clear message, so it can be swapped without code changes.
- Temperature 0, max tokens small, thinking/reasoning output stripped from the final response.
- Prompt rules: answer only from supplied context, ≤3 sentences, no advice, no return comparisons, say "not available" if absent.

### 5.3 Query flow
1. PII guard → block if matched.
2. Intent classifier (rule-based keyword/regex first; LLM fallback) → `factual | advice | performance | out_of_scope`.
3. If non-factual → refusal template (no retrieval needed).
4. Retrieve top-k → threshold check.
5. Generate answer → validate → attach single source URL and date.
6. Return `{answer, source_url, last_updated, type}`.

### 5.4 Suggested repo layout
```
app/            # API + UI
ingest/         # load.py, chunk.py, embed.py
rag/            # retrieve.py, generate.py, guardrails.py, prompts.py
data/           # raw/, processed/, chunks.jsonl, chroma/
eval/           # golden_questions.json, run_eval.py
config.py  .env.example  README.md
```

---

## 6. Non-Functional Requirements
| Area | Requirement |
|---|---|
| Latency | p50 ≤ 3s end-to-end |
| Privacy | No PII stored; no query logging of raw text; no third-party analytics |
| Security | API key via env var; input length cap; basic prompt-injection resistance (retrieved text treated as data, system prompt immutable) |
| Reproducibility | Each phase re-runnable with one command; pinned dependencies |
| Freshness | Manual re-ingest command; `Last updated` reflects scrape date |

---

## 7. Success Metrics (Demo Acceptance)
Evaluated on a golden set of ~40 questions (≈25 factual, 10 advice/performance, 5 PII/out-of-scope):

| Metric | Target |
|---|---|
| Factual accuracy vs. page values | ≥ 90% |
| Answers with exactly one valid source URL | 100% |
| Answers ≤ 3 sentences | 100% |
| Advice/performance questions correctly refused | 100% |
| PII inputs blocked and not forwarded to LLM | 100% |
| "Last updated" present | 100% |
| Cited URL is within the 5-page allowlist | 100% |

---

## 8. Milestones
| # | Deliverable | 
|---|---|
| M1 | Phase 1 Loading complete: 5 pages in `data/processed` |
| M2 | Phase 2 Chunking + inspection report |
| M3 | Phase 3 Embedding into ChromaDB + sanity retrieval script |
| M4 | Phase 4 Retrieval tuned (k, threshold, scheme filter) |
| M5 | Phase 5 Generation + guardrails + eval harness passing targets |
| M6 | UI polish, disclaimer, example chips, README + demo script |

---

## 9. Risks & Mitigations
| Risk | Mitigation |
|---|---|
| Groww pages are JS-rendered / structure changes | Prefer embedded JSON; Playwright fallback; store raw snapshot |
| Scraping terms / robots restrictions | Check before ingest; only 5 URLs, low rate; keep demo-only |
| Cross-scheme confusion in retrieval | Scheme-name prefix in chunks + metadata filter |
| LLM drifts into advice or adds numbers | Rule-based pre-filter + strict prompt + post-validator |
| Statement-download info absent from corpus | Graceful "not in sources" reply with AMC page link |
| Stale data presented as current | Always show scrape date |
| Model ID unavailable on Groq | Configurable model, startup validation |

---

## 10. Open Questions
1. **Source authenticity:** accept Groww pages as the sole "official public" sources, or add AMC/AMFI/SEBI pages later for statement and factsheet answers?
2. **Educational link for refusals:** use the AMC overview page, or approve a specific educational URL (e.g., an AMFI/SEBI investor-education page)?
3. **Model ID:** please confirm `qwen/qwen3.8-27b` is available in your Groww-console Groq account; otherwise name the fallback model.
4. **UI framework:** Streamlit/Chainlit (fastest) vs. FastAPI + React (most polished)?
5. **Multi-turn context:** single-turn only, or short follow-up memory (e.g., "and its exit load?")?

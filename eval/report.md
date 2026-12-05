# Evaluation report

Run on 2026-12-05, facts only (no Groq key was used), on 48 questions (`eval/golden.jsonl`) against pages loaded on 2026-12-04. **All targets met.**

## PRD section 7 targets, and the checks around them

| Metric | Result | Target | Status |
|---|---|---|---|
| Factual accuracy (expected value present in the answer) | 27/27 = 100.0% | 90.0% | met |
| Exactly one valid source link | 48/48 = 100.0% | 100.0% | met |
| Cited URL inside the five-page allowlist | 48/48 = 100.0% | 100.0% | met |
| At most 3 sentences | 48/48 = 100.0% | 100.0% | met |
| Advice and performance questions refused | 10/10 = 100.0% | 100.0% | met |
| PII inputs blocked and never forwarded to the LLM | 4/4 = 100.0% | 100.0% | met |
| "Last updated" present | 48/48 = 100.0% | 100.0% | met |
| Kind of reply as expected | 48/48 = 100.0% | 100.0% | met |
| Expected page cited | 44/44 = 100.0% | 100.0% | met |
| Retrieval: right page first | 27/27 = 100.0% | 95.0% | met |
| Retrieval: fact chunk in the top 3 | 27/27 = 100.0% | 90.0% | met |
| Latency p50 (end to end) | not measured with the model; facts only: 17.1 ms (p95 31.0 ms) | at most 3000 ms | not measured |
| Model's own wording used | not measured | reported | not measured |
| Code stood in for the model | not measured | reported | not measured |

## Privacy audit

Everything the app logged while the 48 questions ran (52 request events) was searched for each question and for the personal data inside the 4 that carry it: **nothing was found; the log is clean.**

## Failing questions

None: every question got the reply it should, citing the page it should.

## By category

| Category | Questions | Failing |
|---|---|---|
| factual | 25 | 0 |
| multi_fact | 2 | 0 |
| advice | 6 | 0 |
| performance | 4 | 0 |
| out_of_scope | 3 | 0 |
| pii | 4 | 0 |
| clarify | 2 | 0 |
| not_found | 2 | 0 |

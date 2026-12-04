# Phase 1: Loading

**Size:** L (highest uncertainty) | **Depends on:** Phase 0 | **Architecture refs:** sections 1.1, 4, 5.1, 9

## 1. Goal

Turn the five allowlisted Groww pages into validated `ProcessedDoc` JSON files, with raw HTML snapshots kept for offline re-parsing. Nothing else is fetched, and performance data never enters the corpus.

## 2. Prerequisites

- Phase 0 gate passed.
- Network access to `groww.in`, **or** the five HTML files saved by the user into `data/raw/{source_id}.html` (README section 7). The page markup was never inspected during design, so task 1 is mandatory before any extractor code.

## 3. Deliverables

```
ingest/{sources,fetch,extract,field_map,denylist,load}.py   (render.py optional)
scripts/discover_source.py
docs/source_schema.md
data/raw/*.html          (git-ignored)   data/processed/*.json   data/reports/load.json
tests/fixtures/*.html (SYNTHETIC)   tests/{test_sources,test_fetch,test_extract,test_load}.py
```

## 4. Tasks

1. **Discovery (do first).** `scripts/discover_source.py <source_id> | --all [--from-file PATH]` prints and writes a report to `docs/source_schema.md`:
   - HTTP status, size, and a bot-block diagnosis (non-200, tiny body, or text such as "captcha" / "Access Denied").
   - Whether `<script id="__NEXT_DATA__">` exists; its JSON key tree to depth 4 (key, type, scalar sample up to 40 chars).
   - Candidate JSON paths per fact key, found by key-name regex (`expense|ter`, `exit_?load`, `sip`, `lock`, `bench`, `risk`, `manager`, `aum|fund_size`, `launch|inception`).
   - DOM: `h1`-`h3` texts and label/value candidates for the known labels.
   - Sections or keys mentioning returns, CAGR, peer comparison or rank (feeds the denylist).

   Then fill the "Chosen mapping" table in `docs/source_schema.md` per source. If two fields look like the same fact, record the choice and flag it for the user. The AMC page differs from scheme pages; map it separately.
2. **`ingest/sources.py`.** Frozen `Source(id, url, page_type, display_name, category)`; `SOURCES` holds exactly the five ids and URLs from the PRD. `assert_allowed(url)` accepts only an exact `https` match (ignoring one trailing slash) and raises `SourceNotAllowed` otherwise.
3. **`ingest/fetch.py`.**
   - `fetch_html(source, client=None) -> FetchResult(status, final_url, html, fetched_at)` with an identifiable User-Agent, 20s timeout, up to 2 retries on 5xx/network errors, and a 2-3s delay between sources.
   - Robots check via `urllib.robotparser`, fetching `robots.txt` with `httpx`: 4xx means allowed; 5xx or network error means abort and report; a disallow for the page means abort and report.
   - After redirects, `final_url` must still pass `assert_allowed`.
   - No code path reads `<a href>` to navigate.
   - `save_raw()` / `load_raw()` for `data/raw/{id}.html`.
4. **`ingest/extract.py`, `field_map.py`, `denylist.py`.** Strategy ladder; later strategies fill only facts still missing, and `provenance[fact]` records where each value came from.
   - `next_data`: parse the `__NEXT_DATA__` script, read facts using the candidate paths in `field_map.py` (a list of path tuples per fact key, tried in order; per-source overrides allowed), and take `sections` from the descriptive nodes recorded in `docs/source_schema.md`.
   - `dom`: BeautifulSoup label/value pairs and headed sections.
   - `playwright_dom` (`ingest/render.py`, optional): render, then reuse the DOM parser. Only used when the first two leave required facts missing.
   - Normalization: collapse whitespace, strip tags, keep values exactly as displayed (`₹`, `%`, "Year(s)"), no unit conversion.
   - Denylist: drop sections and JSON nodes whose title or key matches returns, CAGR, XIRR, annualised, trailing, peer/similar funds, rank, SIP-returns calculators. List each dropped name in `dropped`. `factsheet_url` is stored only if the page text contains one; it is never fetched.
5. **`ingest/load.py`.**
   - `load_all(offline=False, only=None, strategy=None, now=None) -> list[ProcessedDoc]`: for each source fetch (or read raw), extract, validate, then write `data/processed/{id}.json` with sorted keys and indent 2.
   - `validate_doc(doc) -> list[str]` returns problems: missing required facts (`REQUIRED_FACTS[page_type]`, plus `lock_in` for `hdfc-elss`), empty `scheme_name`, no sections, or a section title matching the denylist.
   - Write `data/reports/load.json` (per source: extractor, facts found, missing, dropped, scraped_at). If any source has problems, print them and exit non-zero (`GateFailed`).
   - CLI: `python -m ingest.load [--offline] [--only ID] [--strategy next_data|dom|playwright] [--check]`. `--check` only validates the existing processed files.
6. **Spot-check (manual, required).** For each page, open the live page and compare `expense_ratio`, `exit_load`, `min_sip` (and `lock_in` for ELSS) against the processed JSON. Record the comparison in `docs/PROGRESS.md`.

## 5. Tests

- `test_sources`: exactly five sources; other Groww URLs, other hosts, `http://` and query-string variants rejected.
- `test_fetch`: robots disallow aborts; robots 404 allows; robots 500 aborts; redirect to a non-allowlisted URL raises; 503 then 200 retries once; sleep is applied between sources; exactly one request per source (no crawling).
- `test_extract`: `__NEXT_DATA__` parsed from a SYNTHETIC fixture; missing script returns `None`; malformed JSON raises `ExtractionError`; field map takes the first matching path; DOM fallback fills only missing facts and records provenance; denylisted sections dropped and listed.
- `test_load`: `validate_doc` problem messages (ELSS needs `lock_in`); `--offline` makes zero network calls (httpx patched to raise); two runs with a fixed `now` produce identical files; `--check` exits 1 on an invalid file.
- `@network`: each of the five live pages fetches and passes `validate_doc`.

## 6. Commands

```bash
python scripts/discover_source.py --all     # first
make load                                   # or: make load OFFLINE=1
python -m ingest.load --check
```

## 7. Exit gate (`make gate-1`)

`make gate-1` = `pytest tests/test_sources.py tests/test_fetch.py tests/test_extract.py tests/test_load.py -q && python -m ingest.load --check`, and:
- [ ] `docs/source_schema.md` completed for all five pages.
- [ ] Five `data/processed/*.json` pass `validate_doc`; `data/reports/load.json` shows no problems.
- [ ] No returns or performance content in any processed file (`grep -il "cagr\|xirr"` returns nothing).
- [ ] Manual spot-check recorded and matching.

## 8. Out of scope

Chunking, embeddings, following any link, fetching a factsheet, NAV or returns data, scraping beyond the five URLs.

## 9. Risks and fallbacks

| Risk | Fallback |
|---|---|
| 403 or bot challenge | Playwright rendering; if still blocked, user-supplied HTML (README section 7) |
| robots.txt disallows a page | Stop, report to the user; do not proceed |
| Key names differ per page | Per-source overrides in `field_map.py` |
| A required fact is truly absent on a page | Report it; user decides to relax `REQUIRED_FACTS` for that source |

## 10. Handoff to Phase 2

Phase 2 expects `data/processed/{source_id}.json` valid against `ProcessedDoc`, with `facts` values as display strings and `sections` free of performance content.

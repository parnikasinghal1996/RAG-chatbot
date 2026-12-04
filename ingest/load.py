"""Phase 1: fetch -> extract -> validate -> write (ARCHITECTURE 5.1).

    python -m ingest.load                 # fetch the five pages, save snapshots, write docs
    python -m ingest.load --offline       # re-parse data/raw without any network
    python -m ingest.load --only hdfc-elss --strategy dom
    python -m ingest.load --check         # validate the existing data/processed files only

Valid documents are written to ``data/processed/{source_id}.json``; a document with problems is
not written (so downstream phases never read it). ``data/reports/load.json`` is always written.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import httpx
from pydantic import ValidationError

from common.errors import ExtractionError, FetchError, GateFailed, SourceNotAllowed
from common.logging import log_event
from common.models import ELSS_EXTRA_REQUIRED, REQUIRED_FACTS, ProcessedDoc
from config.settings import get_settings
from ingest.denylist import is_performance_text, mentions_hard_performance_terms
from ingest.extract import STRATEGIES, extract_doc
from ingest.fetch import FetchResult, fetch_all, load_raw, save_raw
from ingest.sources import SOURCES, Source, get_source, source_for_url

REPORT_NAME = "load.json"
ELSS_SOURCE_ID = "hdfc-elss"
_BLOCK_TEXT = re.compile(r"captcha|access denied|are you (?:a )?human|cf-challenge", re.IGNORECASE)
MIN_PLAUSIBLE_HTML = 20_000  # the real pages are 250-510 KB; a challenge page is a few KB


# --- validation gate --------------------------------------------------------------------


def required_facts(doc: ProcessedDoc) -> list[str]:
    needed = list(REQUIRED_FACTS[doc.page_type])
    if doc.source_id == ELSS_SOURCE_ID:
        needed += ELSS_EXTRA_REQUIRED
    return needed


def validate_doc(doc: ProcessedDoc) -> list[str]:
    """Problems that stop a document from being used. An empty list means it passes."""
    problems: list[str] = []
    missing = [key for key in required_facts(doc) if not doc.facts.get(key, "").strip()]
    if missing:
        problems.append(f"missing required facts: {', '.join(missing)}")
    empty = sorted(key for key, value in doc.facts.items() if not value.strip())
    if empty:
        problems.append(f"empty fact values: {', '.join(empty)}")
    if not doc.scheme_name.strip():
        problems.append("empty scheme_name")
    if not doc.sections:
        problems.append("no sections")
    for section in doc.sections:
        if not section.text.strip():
            problems.append(f"empty section: {section.title!r}")
        if is_performance_text(section.title):
            problems.append(f"section title matches the performance denylist: {section.title!r}")
        if mentions_hard_performance_terms(section.text):
            problems.append(f"section {section.title!r} mentions CAGR or XIRR")
    try:
        if source_for_url(doc.source_url).id != doc.source_id:
            problems.append(f"source_url does not belong to source_id {doc.source_id!r}")
    except SourceNotAllowed:
        problems.append(f"source_url is not on the allowlist: {doc.source_url!r}")
    return problems


# --- document files ---------------------------------------------------------------------


def doc_path(source_id: str, processed_dir: Path | None = None) -> Path:
    return (processed_dir or get_settings().processed_dir) / f"{source_id}.json"


def write_doc(doc: ProcessedDoc, processed_dir: Path | None = None) -> Path:
    path = doc_path(doc.source_id, processed_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(doc.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False)
    path.write_text(payload + "\n", encoding="utf-8")
    return path


def read_doc(path: Path) -> ProcessedDoc:
    return ProcessedDoc.model_validate_json(path.read_text(encoding="utf-8"))


def check_processed(
    only: list[str] | None = None, processed_dir: Path | None = None
) -> dict[str, list[str]]:
    """Validate existing processed files. Returns {source_id: problems} (empty list = OK)."""
    results: dict[str, list[str]] = {}
    for source in _select(only):
        path = doc_path(source.id, processed_dir)
        if not path.is_file():
            results[source.id] = [f"missing file {path}; run `make load`"]
            continue
        try:
            doc = read_doc(path)
        except (ValidationError, ValueError) as exc:
            results[source.id] = [f"invalid document: {str(exc)[:200]}"]
            continue
        problems = validate_doc(doc)
        if doc.source_id != source.id:
            problems.append(f"file holds source_id {doc.source_id!r}")
        results[source.id] = problems
    return results


# --- orchestration ----------------------------------------------------------------------


@dataclass
class Outcome:
    source: Source
    doc: ProcessedDoc | None
    problems: list[str]
    crosscheck: dict[str, str]
    notes: list[str]


def _select(only: list[str] | None) -> list[Source]:
    return [get_source(sid) for sid in only] if only else list(SOURCES.values())


def diagnose_response(result: FetchResult) -> str:
    """Why a fetched page is unusable (bot-block, error page, truncated), or '' if it looks fine."""
    reasons: list[str] = []
    if result.status != 200:
        reasons.append(f"HTTP {result.status}")
    if len(result.html) < MIN_PLAUSIBLE_HTML:
        reasons.append(f"only {len(result.html)} characters (expected a full page)")
    if _BLOCK_TEXT.search(result.html[:20_000]):
        reasons.append("bot-challenge text found in the response")
    return "; ".join(reasons)


def _snapshots(
    sources: list[Source],
    *,
    offline: bool,
    client: httpx.Client | None,
    sleep: Callable[[float], None],
    raw_dir: Path | None,
) -> Iterator[tuple[Source, str | None, date | None, str]]:
    """Yield (source, html, captured_on, fetch_problem). html is None if it could not be used."""
    if offline:
        for source in sources:
            try:
                snapshot = load_raw(source.id, raw_dir)
            except FileNotFoundError as exc:
                yield source, None, None, str(exc)
                continue
            yield source, snapshot.html, snapshot.captured_on, ""
        return
    for source, result in fetch_all(sources, client, sleep=sleep):
        save_raw(source, result, raw_dir)  # keep the snapshot even if it looks wrong
        problem = diagnose_response(result)
        if problem:
            yield source, None, None, f"unusable response: {problem}"
        else:
            yield source, result.html, result.fetched_at.date(), ""


def load_all(
    *,
    offline: bool = False,
    only: list[str] | None = None,
    strategy: str | None = None,
    now: datetime | None = None,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
    raw_dir: Path | None = None,
    processed_dir: Path | None = None,
    reports_dir: Path | None = None,
) -> list[ProcessedDoc]:
    """Load the allowlisted pages. Raises ``GateFailed`` if any source has problems.

    ``now`` overrides the scraped date (tests); otherwise it is the date the HTML was captured.
    """
    if strategy not in (None, *STRATEGIES):
        raise ExtractionError(
            f"unsupported strategy {strategy!r}; use one of {', '.join(STRATEGIES)}"
        )
    sources = _select(only)
    outcomes: list[Outcome] = []
    for source, html, captured_on, fetch_problem in _snapshots(
        sources, offline=offline, client=client, sleep=sleep, raw_dir=raw_dir
    ):
        if html is None or captured_on is None:
            outcomes.append(Outcome(source, None, [fetch_problem], {}, []))
            continue
        scraped_at = now.date() if now else captured_on
        try:
            result = extract_doc(source, html, scraped_at=scraped_at, strategy=strategy)
        except ExtractionError as exc:
            outcomes.append(Outcome(source, None, [f"extraction failed: {exc}"], {}, []))
            continue
        problems = validate_doc(result.doc)
        if not problems:
            write_doc(result.doc, processed_dir)
        outcomes.append(Outcome(source, result.doc, problems, result.crosscheck, result.notes))
        log_event(
            "load_source",
            source_id=source.id,
            extractor=result.doc.extractor,
            facts=len(result.doc.facts),
            sections=len(result.doc.sections),
            problems=len(problems),
        )

    write_report(outcomes, reports_dir)
    failures = [f"{o.source.id}: {p}" for o in outcomes for p in o.problems]
    if failures:
        raise GateFailed(f"{len(failures)} problem(s) in the loaded pages", failures)
    return [o.doc for o in outcomes if o.doc is not None]


def write_report(outcomes: list[Outcome], reports_dir: Path | None = None) -> Path:
    """data/reports/load.json: per source, what was found, what is missing, what was dropped."""
    path = (reports_dir or get_settings().reports_dir) / REPORT_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    sources: dict[str, dict] = {}
    for outcome in outcomes:
        doc = outcome.doc
        entry: dict = {"problems": outcome.problems}
        if doc is not None:
            entry |= {
                "extractor": doc.extractor,
                "scraped_at": doc.scraped_at.isoformat(),
                "facts_found": sorted(doc.facts),
                "missing": [k for k in required_facts(doc) if not doc.facts.get(k)],
                "dropped": doc.dropped,
                "sections": len(doc.sections),
                "crosscheck": outcome.crosscheck,
                "notes": outcome.notes,
            }
        sources[outcome.source.id] = entry
    report = {"ok": all(not o.problems for o in outcomes), "sources": sources}
    path.write_text(
        json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return path


# --- command line -----------------------------------------------------------------------


def _print_summary(docs: list[ProcessedDoc], reports_dir: Path | None = None) -> None:
    report = json.loads(((reports_dir or get_settings().reports_dir) / REPORT_NAME).read_text())
    print(f"{'source':<16}{'extractor':<11}{'facts':>6}{'sections':>9}  scraped_at  crosscheck")
    for doc in docs:
        cross = report["sources"][doc.source_id]["crosscheck"]
        bad = [k for k, v in cross.items() if v.startswith("MISMATCH")]
        status = "ok" if not bad else f"MISMATCH in {', '.join(bad)}"
        print(
            f"{doc.source_id:<16}{doc.extractor:<11}{len(doc.facts):>6}{len(doc.sections):>9}"
            f"  {doc.scraped_at}  {status}"
        )
        for key in bad:
            print(f"    {key}: {cross[key]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true", help="re-parse data/raw, no network")
    parser.add_argument("--only", action="append", metavar="ID", help="limit to a source id")
    parser.add_argument(
        "--strategy",
        choices=[*STRATEGIES, "playwright"],
        help="limit where facts come from (playwright is not implemented)",
    )
    parser.add_argument("--check", action="store_true", help="validate data/processed only")
    args = parser.parse_args(argv)

    try:
        if args.check:
            results = check_processed(args.only)
            for source_id, problems in results.items():
                print(f"{source_id:<16}{'OK' if not problems else 'FAIL'}")
                for problem in problems:
                    print(f"    - {problem}")
            return 0 if not any(results.values()) else 1
        docs = load_all(offline=args.offline, only=args.only, strategy=args.strategy)
    except GateFailed as exc:
        print(f"GATE FAILED: {exc}", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    except (FetchError, SourceNotAllowed, ExtractionError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _print_summary(docs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

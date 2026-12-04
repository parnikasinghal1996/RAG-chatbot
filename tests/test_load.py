"""Phase 1: the load gate, offline and online runs, the report, --check and the CLI."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import httpx
import pytest

from common.errors import ExtractionError, FetchError, GateFailed, SourceNotAllowed
from common.models import ProcessedDoc
from ingest import fetch, load
from ingest.extract import extract_doc
from ingest.fetch import FetchResult
from ingest.sources import SOURCES
from tests.html_builders import amc_html, elss_payload, scheme_html, scheme_payload

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
WHEN = NOW.date()
PADDING = "<!--" + "x" * 20_000 + "-->"  # real pages are 250-510 KB; the gate rejects tiny ones


def page_for(source_id: str) -> str:
    source = SOURCES[source_id]
    if source_id == "hdfc-amc":
        return amc_html()
    if source_id == "hdfc-elss":
        # The rendered page must agree with the JSON (exit load "Nil"), or the cross-check flags it.
        return scheme_html(
            elss_payload(), lock_in_header="ELSS • 3Y Lock-in", display={"exit_load": "Nil"}
        )
    slug = source.url.rsplit("/", 1)[-1]
    payload = scheme_payload(
        search_id=slug, scheme_name=f"Synthetic {source.category}", sub_category=source.category
    )
    return scheme_html(payload)


def good_doc(source_id: str = "hdfc-mid-cap") -> ProcessedDoc:
    return extract_doc(SOURCES[source_id], page_for(source_id), scraped_at=WHEN).doc


@pytest.fixture
def data(tmp_path, monkeypatch):
    """Point the loader and the snapshot store at a temporary data directory."""
    dirs = SimpleNamespace(
        raw_dir=tmp_path / "raw",
        processed_dir=tmp_path / "processed",
        reports_dir=tmp_path / "reports",
    )
    monkeypatch.setattr(load, "get_settings", lambda: dirs)
    monkeypatch.setattr(fetch, "get_settings", lambda: dirs)
    return dirs


def write_snapshots(
    data, overrides: dict[str, str] | None = None, skip: tuple[str, ...] = ()
) -> None:
    data.raw_dir.mkdir(parents=True, exist_ok=True)
    for source_id in SOURCES:
        if source_id in skip:
            continue
        html = (overrides or {}).get(source_id) or page_for(source_id)
        (data.raw_dir / f"{source_id}.html").write_text(html, encoding="utf-8")


def report(data) -> dict:
    return json.loads((data.reports_dir / "load.json").read_text(encoding="utf-8"))


# --- validate_doc -----------------------------------------------------------------------


@pytest.mark.parametrize("source_id", list(SOURCES))
def test_good_documents_pass_the_gate(source_id: str):
    assert load.validate_doc(good_doc(source_id)) == []


def without(doc: ProcessedDoc, *keys: str) -> ProcessedDoc:
    return doc.model_copy(update={"facts": {k: v for k, v in doc.facts.items() if k not in keys}})


def test_missing_required_scheme_facts_are_named():
    problems = load.validate_doc(without(good_doc(), "expense_ratio", "benchmark"))
    assert problems == ["missing required facts: expense_ratio, benchmark"]


def test_only_elss_requires_a_lock_in():
    assert load.required_facts(good_doc("hdfc-elss")) == [*load.REQUIRED_FACTS["scheme"], "lock_in"]
    assert "lock_in" not in load.required_facts(good_doc("hdfc-mid-cap"))
    assert load.validate_doc(without(good_doc("hdfc-elss"), "lock_in")) == [
        "missing required facts: lock_in"
    ]
    assert load.validate_doc(without(good_doc("hdfc-mid-cap"), "lock_in")) == []


def test_the_amc_page_requires_its_aum():
    assert load.required_facts(good_doc("hdfc-amc")) == ["aum"]
    assert load.validate_doc(without(good_doc("hdfc-amc"), "aum")) == [
        "missing required facts: aum"
    ]


def test_blank_values_names_and_sections_are_problems():
    doc = good_doc()
    blank = doc.model_copy(update={"facts": doc.facts | {"exit_load": "   "}})
    assert any("empty fact values: exit_load" in p for p in load.validate_doc(blank))
    assert "empty scheme_name" in load.validate_doc(doc.model_copy(update={"scheme_name": " "}))
    assert "no sections" in load.validate_doc(doc.model_copy(update={"sections": []}))
    empty_section = doc.sections[0].model_copy(update={"text": "  "})
    problems = load.validate_doc(doc.model_copy(update={"sections": [empty_section]}))
    assert any(p.startswith("empty section") for p in problems)


def test_performance_titles_and_hard_terms_in_bodies_are_problems():
    doc = good_doc()
    titled = doc.sections[0].model_copy(update={"title": "Annualised returns"})
    assert any(
        "performance denylist" in p
        for p in load.validate_doc(doc.model_copy(update={"sections": [titled]}))
    )
    cagr = doc.sections[0].model_copy(update={"text": "The fund has a 5Y CAGR of 12%."})
    assert any(
        "CAGR or XIRR" in p for p in load.validate_doc(doc.model_copy(update={"sections": [cagr]}))
    )
    tax = doc.sections[0].model_copy(update={"text": "returns are taxed at 20%"})
    assert load.validate_doc(doc.model_copy(update={"sections": [tax]})) == []  # tax text is fine


def test_the_source_url_must_be_on_the_allowlist_and_match_the_id():
    doc = good_doc()
    off = doc.model_copy(update={"source_url": "https://groww.in/mutual-funds/other-fund"})
    assert any("not on the allowlist" in p for p in load.validate_doc(off))
    other = doc.model_copy(update={"source_url": SOURCES["hdfc-elss"].url})
    assert any("does not belong to source_id" in p for p in load.validate_doc(other))


# --- document files ---------------------------------------------------------------------


def test_write_doc_is_sorted_utf8_with_a_trailing_newline(data):
    path = load.write_doc(good_doc(), data.processed_dir)
    text = path.read_text(encoding="utf-8")
    assert text.endswith("\n") and "₹" in text and "\\u20b9" not in text
    parsed = json.loads(text)
    assert list(parsed) == sorted(parsed) and list(parsed["facts"]) == sorted(parsed["facts"])
    assert load.read_doc(path) == good_doc()


# --- offline load -----------------------------------------------------------------------


def test_offline_load_writes_five_valid_documents_and_a_clean_report(data):
    write_snapshots(data)
    docs = load.load_all(offline=True, now=NOW)

    assert [d.source_id for d in docs] == list(SOURCES)
    for source_id in SOURCES:
        doc = load.read_doc(load.doc_path(source_id))
        assert load.validate_doc(doc) == []
        assert doc.scraped_at == WHEN
    rep = report(data)
    assert rep["ok"] is True
    assert set(rep["sources"]) == set(SOURCES)
    mid = rep["sources"]["hdfc-mid-cap"]
    assert mid["problems"] == [] and mid["missing"] == [] and mid["extractor"] == "next_data"
    assert "expense_ratio" in mid["facts_found"] and mid["sections"] == 7
    assert "return_stats" in mid["dropped"]
    assert set(mid["crosscheck"].values()) == {"ok"}


def test_offline_load_makes_no_network_calls(data, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("network used in offline mode")

    monkeypatch.setattr(httpx.Client, "send", boom)
    monkeypatch.setattr(load, "fetch_all", boom)
    write_snapshots(data)
    assert len(load.load_all(offline=True, now=NOW)) == 5


def test_two_runs_with_a_fixed_now_produce_identical_files(data):
    write_snapshots(data)
    load.load_all(offline=True, now=NOW)
    first = {
        p.name: p.read_bytes() for p in (*data.processed_dir.iterdir(), *data.reports_dir.iterdir())
    }
    load.load_all(offline=True, now=NOW)
    second = {
        p.name: p.read_bytes() for p in (*data.processed_dir.iterdir(), *data.reports_dir.iterdir())
    }
    assert first == second and len(first) == 6  # five documents and the report


def test_scraped_at_defaults_to_the_date_the_snapshot_was_captured(data):
    write_snapshots(data)
    stamp = datetime(2026, 11, 20, 12, 0, tzinfo=UTC).timestamp()
    for path in data.raw_dir.glob("*.html"):
        path.touch()
        import os

        os.utime(path, (stamp, stamp))
    docs = load.load_all(offline=True)
    assert {d.scraped_at for d in docs} == {date(2026, 11, 20)}


def test_a_missing_snapshot_is_a_problem_but_the_others_are_still_processed(data):
    write_snapshots(data, skip=("hdfc-elss",))
    with pytest.raises(GateFailed) as caught:
        load.load_all(offline=True, now=NOW)
    assert any(p.startswith("hdfc-elss:") and "make load" in p for p in caught.value.problems)
    assert load.doc_path("hdfc-mid-cap").is_file()
    assert not load.doc_path("hdfc-elss").exists()
    assert report(data)["ok"] is False


def test_a_failing_source_is_not_written_and_good_files_are_not_overwritten(data):
    broken = scheme_html(scheme_payload(expense_ratio=None), display={"expense": "n/a"})
    write_snapshots(data, overrides={"hdfc-mid-cap": broken})
    data.processed_dir.mkdir(parents=True)
    previous = load.doc_path("hdfc-mid-cap")
    previous.write_text("PREVIOUS GOOD DOCUMENT", encoding="utf-8")

    with pytest.raises(GateFailed) as caught:
        load.load_all(offline=True, now=NOW)

    assert caught.value.problems == ["hdfc-mid-cap: missing required facts: expense_ratio"]
    assert previous.read_text(encoding="utf-8") == "PREVIOUS GOOD DOCUMENT"
    assert load.doc_path("hdfc-large-cap").is_file()  # the other sources were fine
    entry = report(data)["sources"]["hdfc-mid-cap"]
    assert entry["problems"] == ["missing required facts: expense_ratio"]
    assert entry["missing"] == ["expense_ratio"]


def test_an_extraction_error_is_recorded_as_a_problem(data):
    write_snapshots(data, overrides={"hdfc-large-cap": "<html><body>nothing useful</body></html>"})
    with pytest.raises(GateFailed) as caught:
        load.load_all(offline=True, now=NOW)
    assert any("hdfc-large-cap: extraction failed" in p for p in caught.value.problems)


def test_only_limits_the_run_and_unknown_ids_are_refused(data):
    write_snapshots(data)
    docs = load.load_all(offline=True, only=["hdfc-elss"], now=NOW)
    assert [d.source_id for d in docs] == ["hdfc-elss"]
    assert [p.name for p in data.processed_dir.iterdir()] == ["hdfc-elss.json"]
    with pytest.raises(SourceNotAllowed):
        load.load_all(offline=True, only=["hdfc-small-cap"], now=NOW)


def test_strategy_dom_loads_every_page_without_the_json(data):
    write_snapshots(data)
    docs = load.load_all(offline=True, strategy="dom", now=NOW)
    assert {d.extractor for d in docs} == {"dom"}


@pytest.mark.parametrize("strategy", ["playwright", "bogus"])
def test_an_unsupported_strategy_fails_before_any_work(data, strategy: str):
    write_snapshots(data)
    with pytest.raises(ExtractionError, match="unsupported strategy"):
        load.load_all(offline=True, strategy=strategy, now=NOW)
    assert not data.processed_dir.exists()


# --- online load ------------------------------------------------------------------------


def online_client(pages: dict[str, object], robots: httpx.Response | None = None) -> httpx.Client:
    paths = {s.url.replace("https://groww.in", ""): s.id for s in SOURCES.values()}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return robots or httpx.Response(200, text="User-agent: *\nAllow: /\n")
        source_id = paths.get(request.url.path)
        if source_id is None:
            return httpx.Response(404)
        page = pages[source_id]
        return page if isinstance(page, httpx.Response) else httpx.Response(200, text=page)

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def padded_pages() -> dict[str, object]:
    return {source_id: page_for(source_id) + PADDING for source_id in SOURCES}


def test_online_load_saves_snapshots_with_sidecars_and_uses_the_fetch_date(data):
    before = datetime.now(UTC).date()
    docs = load.load_all(client=online_client(padded_pages()), sleep=lambda s: None)
    after = datetime.now(UTC).date()

    assert len(docs) == 5
    for source_id in SOURCES:
        assert (data.raw_dir / f"{source_id}.html").is_file()
        meta = json.loads((data.raw_dir / f"{source_id}.meta.json").read_text(encoding="utf-8"))
        assert meta["status"] == 200 and meta["url"] == SOURCES[source_id].url
    assert {d.scraped_at for d in docs} <= {before, after}


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx.Response(403, text="Forbidden" + "x" * 30_000), "HTTP 403"),
        (httpx.Response(200, text="<html>tiny</html>"), "characters"),
        (httpx.Response(200, text="<html>Access Denied</html>" + "x" * 30_000), "bot-challenge"),
        (
            httpx.Response(200, text="<html>Please complete the CAPTCHA</html>" + "x" * 30_000),
            "bot-challenge",
        ),
    ],
)
def test_an_unusable_response_is_a_problem_and_the_snapshot_is_still_saved(
    data, response: httpx.Response, expected: str
):
    pages = padded_pages() | {"hdfc-elss": response}
    with pytest.raises(GateFailed) as caught:
        load.load_all(client=online_client(pages), sleep=lambda s: None)
    problems = [p for p in caught.value.problems if p.startswith("hdfc-elss:")]
    assert len(problems) == 1 and "unusable response" in problems[0] and expected in problems[0]
    assert (data.raw_dir / "hdfc-elss.html").is_file()  # kept for diagnosis
    assert not load.doc_path("hdfc-elss").exists()
    assert load.doc_path("hdfc-mid-cap").is_file()


def test_diagnose_response_describes_why_a_page_is_unusable():
    when = datetime.now(UTC)
    url = SOURCES["hdfc-amc"].url
    assert load.diagnose_response(FetchResult(200, url, "x" * 30_000, when)) == ""
    assert "HTTP 503" in load.diagnose_response(FetchResult(503, url, "x" * 30_000, when))
    assert "only 12 characters" in load.diagnose_response(FetchResult(200, url, "x" * 12, when))
    both = load.diagnose_response(FetchResult(403, url, "captcha", when))
    assert "HTTP 403" in both and "characters" in both and "bot-challenge" in both


def test_a_robots_failure_aborts_the_whole_run_before_any_page(data):
    client = online_client(padded_pages(), robots=httpx.Response(500))
    with pytest.raises(FetchError, match="robots.txt"):
        load.load_all(client=client, sleep=lambda s: None)
    assert not data.raw_dir.exists() and not data.processed_dir.exists()


# --- --check ----------------------------------------------------------------------------


def test_check_processed_reports_each_kind_of_problem(data):
    write_snapshots(data)
    load.load_all(offline=True, now=NOW)
    assert load.check_processed() == {sid: [] for sid in SOURCES}

    load.doc_path("hdfc-amc").unlink()
    load.doc_path("hdfc-large-cap").write_text("{not json", encoding="utf-8")
    damaged = json.loads(load.doc_path("hdfc-mid-cap").read_text(encoding="utf-8"))
    del damaged["facts"]["expense_ratio"]
    load.doc_path("hdfc-mid-cap").write_text(json.dumps(damaged), encoding="utf-8")
    load.doc_path("hdfc-flexi-cap").write_text(
        load.doc_path("hdfc-elss").read_text(encoding="utf-8"), encoding="utf-8"
    )

    results = load.check_processed()
    assert "missing file" in results["hdfc-amc"][0]
    assert results["hdfc-large-cap"][0].startswith("invalid document")
    assert results["hdfc-mid-cap"] == ["missing required facts: expense_ratio"]
    assert any("holds source_id 'hdfc-elss'" in p for p in results["hdfc-flexi-cap"])
    assert results["hdfc-elss"] == []
    assert load.check_processed(only=["hdfc-elss"]) == {"hdfc-elss": []}


# --- command line -----------------------------------------------------------------------


def test_cli_offline_success_prints_a_summary_and_exits_zero(data, capsys):
    write_snapshots(data)
    assert load.main(["--offline"]) == 0
    out = capsys.readouterr().out
    for source_id in SOURCES:
        assert source_id in out
    assert "MISMATCH" not in out


def test_cli_reports_a_failed_gate_with_exit_one(data, capsys):
    broken = scheme_html(scheme_payload(expense_ratio=None), display={"expense": "n/a"})
    write_snapshots(data, overrides={"hdfc-mid-cap": broken})
    assert load.main(["--offline"]) == 1
    err = capsys.readouterr().err
    assert "GATE FAILED" in err and "hdfc-mid-cap: missing required facts: expense_ratio" in err


def test_cli_without_snapshots_fails_the_gate(data, capsys):
    assert load.main(["--offline"]) == 1
    assert "make load" in capsys.readouterr().err


def test_cli_check_exit_codes(data, capsys):
    write_snapshots(data)
    load.load_all(offline=True, now=NOW)
    assert load.main(["--check"]) == 0
    assert capsys.readouterr().out.count("OK") == 5
    load.doc_path("hdfc-amc").unlink()
    assert load.main(["--check"]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "missing file" in out
    assert load.main(["--check", "--only", "hdfc-elss"]) == 0


def test_cli_errors_exit_two(data, capsys):
    write_snapshots(data)
    assert load.main(["--offline", "--strategy", "playwright"]) == 2
    assert "unsupported strategy" in capsys.readouterr().err
    assert load.main(["--offline", "--only", "nope"]) == 2


def test_cli_warns_about_json_page_mismatches_without_failing(data, capsys):
    write_snapshots(data, overrides={"hdfc-mid-cap": scheme_html(display={"expense": "7.77%"})})
    assert load.main(["--offline"]) == 0
    out = capsys.readouterr().out
    assert "MISMATCH in expense_ratio" in out and "7.77%" in out

"""Phase 1: the real pages. Network tests: run with `make test-network` (--run-network).

One fetch is shared by every test here: one request per page plus robots.txt, with the usual
pause between pages (about 15 s). These assert structure only (never specific figures) so they
keep passing as the numbers change.
"""

from __future__ import annotations

import json

import pytest

from ingest import load
from ingest.sources import SOURCES

pytestmark = pytest.mark.network


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    base = tmp_path_factory.mktemp("live")
    docs = load.load_all(
        raw_dir=base / "raw", processed_dir=base / "processed", reports_dir=base / "reports"
    )
    report = json.loads((base / "reports" / "load.json").read_text(encoding="utf-8"))
    return docs, report


def test_the_five_live_pages_load_and_pass_the_gate(live):
    docs, report = live
    assert [d.source_id for d in docs] == list(SOURCES)
    for doc in docs:
        assert load.validate_doc(doc) == [], doc.source_id
        assert doc.extractor == "next_data", f"{doc.source_id} fell back to {doc.extractor}"
        assert doc.sections
    assert report["ok"] is True


def test_json_and_rendered_page_agree_on_every_live_fact(live):
    _, report = live
    for source_id, entry in report["sources"].items():
        bad = {k: v for k, v in entry["crosscheck"].items() if v.startswith("MISMATCH")}
        assert not bad, f"{source_id}: JSON and rendered page disagree: {bad}"
        assert entry["dropped"], f"{source_id}: expected performance content to be dropped"


def test_the_live_pages_are_free_of_performance_content(live):
    docs, _ = live
    for doc in docs:
        assert not any(load.is_performance_text(s.title) for s in doc.sections), doc.source_id
        assert not any(load.mentions_hard_performance_terms(s.text) for s in doc.sections)

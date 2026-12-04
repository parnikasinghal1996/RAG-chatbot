"""The committed fixtures (pages for Phase 1, processed documents for Phase 2) stay in sync with
the builders that generate them."""

from __future__ import annotations

from pathlib import Path

from tests.html_builders import SYNTHETIC_NOTE, amc_html, scheme_html
from tests.processed_builders import FIXTURE_FILES, doc_json, fixture_docs

FIXTURES = Path(__file__).parent / "fixtures"
REGENERATE = (
    'Regenerate with: PYTHONPATH=. .venv/bin/python -c "from pathlib import Path; '
    "from tests.html_builders import amc_html, scheme_html; "
    "Path('tests/fixtures/scheme_page.html').write_text(scheme_html(), encoding='utf-8'); "
    "Path('tests/fixtures/amc_page.html').write_text(amc_html(), encoding='utf-8')\""
)


def test_committed_fixtures_match_the_builders():
    assert (FIXTURES / "scheme_page.html").read_text(encoding="utf-8") == scheme_html(), REGENERATE
    assert (FIXTURES / "amc_page.html").read_text(encoding="utf-8") == amc_html(), REGENERATE


def test_fixtures_are_labelled_synthetic():
    for name in ("scheme_page.html", "amc_page.html"):
        assert SYNTHETIC_NOTE in (FIXTURES / name).read_text(encoding="utf-8")


PROCESSED_REGENERATE = (
    'Regenerate with: PYTHONPATH=. .venv/bin/python -c "from pathlib import Path; '
    "from tests.processed_builders import FIXTURE_FILES, doc_json, fixture_docs; "
    "docs = fixture_docs(); "
    "[Path('tests/fixtures', n).write_text(doc_json(docs[s]), encoding='utf-8') "
    'for n, s in FIXTURE_FILES.items()]" '
    "then refresh the golden chunks: UPDATE_GOLDEN=1 .venv/bin/python -m pytest "
    "tests/test_chunk.py -k golden"
)


def test_committed_processed_fixtures_match_the_builders():
    docs = fixture_docs()
    for name, source_id in FIXTURE_FILES.items():
        text = (FIXTURES / name).read_text(encoding="utf-8")
        assert text == doc_json(docs[source_id]), f"{name} is stale. {PROCESSED_REGENERATE}"


def test_processed_fixtures_contain_only_synthetic_values():
    for name in FIXTURE_FILES:
        text = (FIXTURES / name).read_text(encoding="utf-8")
        assert "Synthetic" in text
        for real_marker in ("HDFC Mid Cap Fund", "0.73%", "Chirag Setalvad", "NIFTY Midcap"):
            assert real_marker not in text, f"{name} looks like real data ({real_marker})"

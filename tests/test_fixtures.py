"""Phase 1: the committed fixture pages stay in sync with the builders that generate them."""

from __future__ import annotations

from pathlib import Path

from tests.html_builders import SYNTHETIC_NOTE, amc_html, scheme_html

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

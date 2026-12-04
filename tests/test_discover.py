"""Phase 1: scripts/discover_source.py reports structure and never clobbers hand-written notes."""

from __future__ import annotations

import importlib.util
import re
import sys
from types import SimpleNamespace

import pytest

from config.settings import PROJECT_ROOT
from ingest import fetch
from ingest.sources import SOURCES
from tests.html_builders import amc_html, elss_payload, scheme_html

# scripts/ is not a package: load the script by path (registered first, like test_check_env).
_spec = importlib.util.spec_from_file_location(
    "discover_source_script", PROJECT_ROOT / "scripts" / "discover_source.py"
)
discover = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = discover
_spec.loader.exec_module(discover)

MID = SOURCES["hdfc-mid-cap"]
ELSS = SOURCES["hdfc-elss"]
AMC = SOURCES["hdfc-amc"]


def test_analyze_reports_structure_extraction_and_a_tiny_page_diagnosis():
    info = discover.analyze(MID, scheme_html(), origin="test")
    assert info["has_next_data"] is True
    assert info["payload_path"] == "props.pageProps.mfServerSideData"
    assert info["extraction"].doc.facts["expense_ratio"] == "9.99%"
    assert info["error"] is None
    assert "characters" in info["diagnosis"]  # a few KB is not a full page


def test_analyze_never_raises_on_a_broken_page():
    info = discover.analyze(MID, "<html><body>nothing</body></html>")
    assert info["extraction"] is None and info["payload"] is None
    assert "no extraction strategy" in info["error"]


def test_render_markdown_covers_facts_denylist_candidates_and_structure():
    mid = discover.analyze(MID, scheme_html(), origin="test")
    markdown = discover.render_markdown([mid])
    assert "### hdfc-mid-cap" in markdown
    assert "| expense_ratio | 9.99% |" in markdown
    assert "Denylisted JSON nodes present" in markdown and "`return_stats`" in markdown
    assert "Candidate JSON locations by fact" in markdown
    assert "`launch_date` = '01-Jan-2000'" in markdown  # candidates include fields we do not use
    assert "`nfo_risk` = 'Low'" in markdown
    assert "h1: Synthetic Mid Cap Fund Direct Growth" in markdown
    assert "Key structure of the payload (depth 2), from hdfc-mid-cap" in markdown


def test_render_markdown_compares_key_sets_between_scheme_pages():
    mid = discover.analyze(MID, scheme_html(), origin="test")
    elss = discover.analyze(ELSS, scheme_html(elss_payload()), origin="test")
    markdown = discover.render_markdown([mid, elss])
    assert "Key differences against hdfc-mid-cap" in markdown
    assert "- hdfc-elss: extra keys none; missing keys none" in markdown


def test_render_markdown_handles_the_amc_page():
    markdown = discover.render_markdown([discover.analyze(AMC, amc_html(), origin="test")])
    assert "amcMainPageData" in markdown
    assert "amc_scheme_listing" in markdown
    assert "`key_information.total_aum`" in markdown


def test_find_candidates_walks_dicts_and_first_list_items():
    node = {"a": {"expense_ratio": "1"}, "rows": [{"expense": 2}, {"expense": 3}]}
    found = discover.find_candidates(node, discover.FACT_KEY_PATTERNS["expense_ratio"])
    assert [path for path, _ in found] == ["a.expense_ratio", "rows[0].expense"]


def test_key_tree_describes_values_without_dumping_them():
    lines = discover.key_tree({"a": 1, "b": {"c": "x" * 80}, "d": [{"e": 1}]}, max_depth=2)
    assert "a: 1" in lines and "b: {1 keys}" in lines and "d: [1 items]" in lines
    assert any(line.startswith("  c: '") and line.endswith("...'") for line in lines)


def test_splice_creates_replaces_and_preserves():
    begin, end = discover.BEGIN, discover.END
    created = discover.splice(None, "AUTO ONE")
    assert begin in created and end in created and "AUTO ONE" in created

    hand = "# My findings\n\nHand-written text.\n\n"
    tail = "\n## Hand-written appendix\n"
    existing = f"{hand}{begin}\nOLD\n{end}\n{tail}"
    updated = discover.splice(existing, "NEW")
    assert "OLD" not in updated and "NEW" in updated
    assert updated.startswith(hand) and updated.rstrip().endswith("## Hand-written appendix")

    assert discover.splice(updated, "NEW") == updated  # idempotent
    appended = discover.splice("# No markers yet\n", "AUTO")
    assert appended.startswith("# No markers yet") and begin in appended


@pytest.fixture
def snapshots(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    raw.mkdir()
    monkeypatch.setattr(fetch, "get_settings", lambda: SimpleNamespace(raw_dir=raw))
    (raw / "hdfc-mid-cap.html").write_text(scheme_html(), encoding="utf-8")
    return tmp_path


def test_main_offline_prints_and_writes_only_between_the_markers(snapshots, monkeypatch, capsys):
    doc = snapshots / "source_schema.md"
    doc.write_text(
        f"# Notes\n\nKeep me.\n\n{discover.BEGIN}\nold\n{discover.END}\n", encoding="utf-8"
    )
    monkeypatch.setattr(discover, "DOC_PATH", doc)

    assert discover.main(["hdfc-mid-cap", "--offline"]) == 0
    captured = capsys.readouterr()
    assert "## Discovery output (auto-generated)" in captured.out
    assert "updated" in captured.err
    text = doc.read_text(encoding="utf-8")
    assert (
        text.startswith("# Notes\n\nKeep me.") and "| expense_ratio |" in text and "old" not in text
    )


def test_main_no_write_leaves_the_document_alone(snapshots, monkeypatch, capsys):
    doc = snapshots / "source_schema.md"
    monkeypatch.setattr(discover, "DOC_PATH", doc)
    assert discover.main(["hdfc-mid-cap", "--offline", "--no-write"]) == 0
    assert not doc.exists()
    assert "Discovery output" in capsys.readouterr().out


def test_main_from_file_needs_one_source_and_argument_errors_exit(tmp_path, capsys):
    saved = tmp_path / "saved.html"
    saved.write_text(scheme_html(), encoding="utf-8")
    assert discover.main(["hdfc-mid-cap", "--from-file", str(saved), "--no-write"]) == 0
    assert re.search(r"Input: file .*saved\.html", capsys.readouterr().out)
    for bad in (["--all", "hdfc-mid-cap"], [], ["--all", "--from-file", str(saved)]):
        with pytest.raises(SystemExit):
            discover.main([*bad, "--no-write"])

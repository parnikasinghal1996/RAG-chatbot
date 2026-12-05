"""Phase 5: the corpus info used to cite pages. It reads data/processed and trusts nothing in it."""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from common.corpus import CorpusInfo, load_corpus_info
from common.errors import AppError, CorpusError
from config.settings import PROJECT_ROOT
from ingest.sources import SOURCES, assert_allowed

REAL = PROJECT_ROOT / "data" / "processed"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A writable copy of the real processed documents."""
    copy = tmp_path / "processed"
    shutil.copytree(REAL, copy, ignore=shutil.ignore_patterns(".gitkeep"))
    return copy


def edit(folder: Path, page: str, **changes) -> None:
    path = folder / f"{page}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(changes)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_the_real_corpus_has_all_five_pages_with_allowlisted_urls():
    corpus = load_corpus_info()
    assert list(corpus) == list(SOURCES)  # in the allowlist's order
    for source_id, info in corpus.items():
        assert isinstance(info, CorpusInfo) and info.source_id == source_id
        assert assert_allowed(info.url).id == source_id
        assert info.url == SOURCES[source_id].url
        assert info.title.strip() and isinstance(info.scraped_at, date)
        assert info.page_type == SOURCES[source_id].page_type


def test_the_title_is_the_pages_own_name_and_the_date_is_when_it_was_loaded():
    doc = json.loads((REAL / "hdfc-mid-cap.json").read_text(encoding="utf-8"))
    info = load_corpus_info()["hdfc-mid-cap"]
    assert info.title == doc["scheme_name"]
    assert info.scraped_at == date.fromisoformat(doc["scraped_at"])


def test_a_copy_of_the_real_files_loads_the_same(folder: Path):
    assert load_corpus_info(folder) == load_corpus_info()


def test_a_missing_page_is_named_and_the_fix_is_suggested(folder: Path):
    (folder / "hdfc-elss.json").unlink()
    (folder / "hdfc-amc.json").unlink()
    with pytest.raises(CorpusError, match=r"hdfc-amc, hdfc-elss.*make load"):
        load_corpus_info(folder)


def test_a_document_for_another_page_is_refused(folder: Path):
    edit(folder, "hdfc-mid-cap", source_id="hdfc-elss")
    with pytest.raises(CorpusError, match="holds source 'hdfc-elss', not 'hdfc-mid-cap'"):
        load_corpus_info(folder)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "https://groww.in/mutual-funds/some-other-fund",
        "http://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth?utm=x",
    ],
)
def test_a_url_outside_the_allowlist_is_refused_whatever_the_file_says(folder: Path, url: str):
    edit(folder, "hdfc-mid-cap", source_url=url)
    with pytest.raises(CorpusError, match="outside the allowlist"):
        load_corpus_info(folder)


def test_the_url_of_another_allowlisted_page_is_refused_too(folder: Path):
    edit(folder, "hdfc-mid-cap", source_url=SOURCES["hdfc-elss"].url)
    with pytest.raises(CorpusError, match="not its own page"):
        load_corpus_info(folder)


@pytest.mark.parametrize("content", ["{not json", "[]", json.dumps({"source_id": "hdfc-amc"})])
def test_an_unreadable_or_invalid_document_is_a_corpus_error(folder: Path, content: str):
    (folder / "hdfc-amc.json").write_text(content, encoding="utf-8")
    with pytest.raises(CorpusError, match="hdfc-amc.json is unreadable or invalid"):
        load_corpus_info(folder)


def test_other_files_in_the_folder_are_ignored(folder: Path):
    (folder / "notes.json").write_text("{not json", encoding="utf-8")
    (folder / "README.txt").write_text("hello", encoding="utf-8")
    assert list(load_corpus_info(folder)) == list(SOURCES)


def test_a_factsheet_link_is_carried_through_when_the_page_has_one(folder: Path):
    assert load_corpus_info(folder)["hdfc-mid-cap"].factsheet_url is None  # none of the five has
    edit(folder, "hdfc-mid-cap", factsheet_url="https://example.com/factsheet.pdf")
    assert (
        load_corpus_info(folder)["hdfc-mid-cap"].factsheet_url
        == "https://example.com/factsheet.pdf"
    )


def test_corpus_error_is_an_app_error_and_never_echoes_file_contents(folder: Path):
    (folder / "hdfc-amc.json").write_text('{"secret": "do-not-echo"', encoding="utf-8")
    with pytest.raises(AppError) as caught:
        load_corpus_info(folder)
    assert "do-not-echo" not in str(caught.value)


def test_the_allowlisted_url_is_cited_even_if_the_file_has_a_harmless_trailing_slash(folder: Path):
    edit(folder, "hdfc-mid-cap", source_url=SOURCES["hdfc-mid-cap"].url + "/")
    assert load_corpus_info(folder)["hdfc-mid-cap"].url == SOURCES["hdfc-mid-cap"].url

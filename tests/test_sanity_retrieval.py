"""Phase 3: the sanity script reports page and exact-fact hits and sets its exit code."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from common.chroma import get_client, get_collection
from config.settings import PROJECT_ROOT, get_settings
from ingest import embed
from ingest.chunk import read_chunks

_spec = importlib.util.spec_from_file_location(
    "sanity_retrieval_script", PROJECT_ROOT / "scripts" / "sanity_retrieval.py"
)
sanity = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = sanity
_spec.loader.exec_module(sanity)

FIXTURES = Path(__file__).parent / "fixtures"
# Questions about the synthetic fixture documents (the script's own list is about real HDFC pages).
FIXTURE_QUERIES = [
    sanity.Query("Expense ratio of Synthetic Mid Cap Fund", "hdfc-mid-cap", "expense_ratio"),
    sanity.Query("ELSS lock-in period of Synthetic ELSS Fund", "hdfc-elss", "lock_in"),
    sanity.Query("Total AUM of Synthetic Mutual Fund", "hdfc-amc", "aum"),
]


@pytest.fixture(scope="module")
def model():
    return embed.load_model()


@pytest.fixture(scope="module")
def index_path(tmp_path_factory, model):
    path = tmp_path_factory.mktemp("sanity-index") / "chroma"
    embed.build_index(
        read_chunks(FIXTURES / "chunks_golden.jsonl"),
        chunk_cfg_hash="f" * 40,
        chroma_path=path,
        model=model,
    )
    return path


@pytest.fixture
def collection(index_path):
    return get_collection(get_client(index_path), get_settings().collection)


def test_the_script_asks_ten_questions_one_per_fact_type_across_the_five_pages():
    assert len(sanity.QUERIES) == 10
    assert {q.source_id for q in sanity.QUERIES} == {
        "hdfc-mid-cap", "hdfc-large-cap", "hdfc-flexi-cap", "hdfc-elss", "hdfc-amc",
    }  # fmt: skip
    kinds = {q.fact_key for q in sanity.QUERIES}
    assert {"expense_ratio", "exit_load", "min_sip", "lock_in", "riskometer", "benchmark",
            "fund_manager", "aum", "min_lumpsum"} <= kinds  # fmt: skip


def test_evaluate_finds_the_right_page_and_the_exact_fact_chunk(collection, model):
    results = sanity.evaluate(FIXTURE_QUERIES, collection, model, top_k=3)
    assert [r.query for r in results] == FIXTURE_QUERIES
    for result in results:
        assert len(result.hits) == 3
        assert [h.rank for h in result.hits] == [1, 2, 3]
        assert all(-1.0 <= h.similarity <= 1.0 for h in result.hits)
        similarities = [h.similarity for h in result.hits]
        assert similarities == sorted(similarities, reverse=True)
        assert result.scheme_rank is not None and result.fact_rank is not None
    assert sanity.summarize(results) == (3, 3)


def test_a_wrong_expectation_counts_as_a_miss(collection, model):
    wrong = [sanity.Query("Expense ratio of Synthetic Mid Cap Fund", "hdfc-amc", "expense_ratio")]
    [result] = sanity.evaluate(wrong, collection, model, top_k=1)
    assert result.scheme_rank is None and result.fact_rank is None
    assert sanity.summarize([result]) == (0, 0)


def test_render_lists_hits_marks_the_expected_page_and_summarises(collection, model):
    text = sanity.render(sanity.evaluate(FIXTURE_QUERIES, collection, model, top_k=3))
    assert "Expense ratio of Synthetic Mid Cap Fund" in text
    assert "expects hdfc-mid-cap / expense_ratio" in text
    assert "hdfc-mid-cap:fact:expense_ratio" in text
    assert "right page: rank 1" in text
    assert "right page among the hits:   3/3" in text
    assert "exact fact chunk among them: 3/3" in text
    assert " *" in text  # hits from the expected page are starred


def test_main_exit_code_follows_min_hits(index_path, capsys):
    # The script's own questions are about real pages, which the fixture index does not contain.
    assert sanity.main(["--chroma", str(index_path), "--min-hits", "0"]) == 0
    assert "right page among the hits" in capsys.readouterr().out
    assert sanity.main(["--chroma", str(index_path), "--min-hits", "8"]) == 1
    assert "FAIL: only" in capsys.readouterr().err


def test_main_reports_a_missing_index(tmp_path: Path, capsys):
    assert sanity.main(["--chroma", str(tmp_path / "nothing"), "--min-hits", "0"]) == 1
    assert "make embed" in capsys.readouterr().err

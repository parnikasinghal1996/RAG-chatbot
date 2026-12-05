"""Phase 4: the retriever.

Most tests use a fake collection whose distances are chosen by the test, so ordering, the
one-page rule, ``top_k``, the threshold and missing facts are each checked against a number the
test controls. The last section builds a real (temporary) Chroma index with the real model.
"""

from __future__ import annotations

import statistics
import threading
import time
import warnings
from pathlib import Path

import pytest

from common.chroma import get_client, get_collection
from common.errors import IndexMismatch, IndexMissing
from common.models import Chunk, QueryPrep, RetrievalResult
from config.aliases import load_aliases
from config.settings import Settings, get_settings
from ingest import embed
from ingest.chunk import config_hash, read_chunks
from rag import retrieve as retrieve_module
from rag.query_prep import prepare
from rag.retrieve import SEARCH_DEPTH, Retriever
from tests.retrieval_builders import (
    AMC,
    ELSS,
    LARGE,
    MID,
    SETTINGS,
    FakeCollection,
    FakeModel,
    fact,
    glossary,
    good_metadata,
    section,
)

FIXTURES = Path(__file__).parent / "fixtures"


def retriever(
    rows, settings: Settings | None = None
) -> tuple[Retriever, FakeCollection, FakeModel]:
    collection, model = FakeCollection(rows), FakeModel()
    return Retriever(model, collection, settings or SETTINGS), collection, model


def ids(result: RetrievalResult) -> list[str]:
    return [hit.chunk.chunk_id for hit in result.chunks]


# --- the search ---------------------------------------------------------------------------


def test_the_expanded_question_is_what_gets_embedded():
    r, _, model = retriever([(fact(ELSS, "lock_in"), 0.2)])
    prep = prepare("ELSS lock-in?")
    r.retrieve(prep)
    assert model.seen == [prep.expanded]


def test_a_score_is_one_minus_the_distance():
    r, _, _ = retriever(
        [(fact(ELSS, "lock_in"), 0.25), (section(ELSS, "Investment objective"), 0.4)]
    )
    result = r.retrieve(prepare("ELSS lock-in?"))
    assert [round(hit.score, 6) for hit in result.chunks] == [0.75, 0.6]
    assert result.top_score == pytest.approx(0.75)


def test_every_hit_carries_the_chunks_text_and_metadata_as_stored():
    chunk = fact(ELSS, "lock_in")
    r, _, _ = retriever([(chunk, 0.2)])
    (hit,) = r.retrieve(prepare("ELSS lock-in?")).chunks
    assert hit.chunk == chunk


def test_the_search_is_limited_to_the_named_page():
    rows = [(fact(MID, "exit_load"), 0.3), (fact(ELSS, "exit_load"), 0.1)]
    r, collection, _ = retriever(rows)
    result = r.retrieve(prepare("exit load of mid cap"))
    assert collection.calls[0]["where"] == {"source_id": MID}
    assert collection.calls[0]["n_results"] == SEARCH_DEPTH
    assert ids(result) == [f"{MID}:fact:exit_load"]  # the nearer ELSS chunk is never seen


def test_the_fact_chunks_are_searched_for_on_their_own():
    r, collection, _ = retriever([(fact(ELSS, "lock_in"), 0.2)])
    r.retrieve(prepare("ELSS lock-in?"))
    assert collection.calls[1]["where"] == {
        "$and": [{"kind": "fact"}, {"fact_key": {"$in": ["lock_in"]}}, {"source_id": ELSS}]
    }
    assert collection.calls[1]["n_results"] == 1  # one fact asked for, one page: one chunk


def test_a_question_that_names_no_page_searches_every_page():
    r, collection, _ = retriever([(section(ELSS, "How to Redeem x"), 0.3)])
    r.retrieve(prepare("how do I redeem my money?"))
    assert [call["where"] for call in collection.calls] == [None]  # and no fact search


def test_amc_only_facts_are_searched_for_on_the_amc_page_even_if_a_scheme_is_named():
    rows = [(fact(AMC, "sponsor"), 0.3), (section(LARGE, "Investment objective"), 0.1)]
    r, collection, _ = retriever(rows)
    result = r.retrieve(prepare("who is the sponsor of HDFC Large Cap Fund?"))
    assert collection.calls[0]["where"] == {"source_id": AMC}
    assert result.source_id == AMC and ids(result) == [f"{AMC}:fact:sponsor"]


def test_a_fact_asked_for_on_the_fund_house_is_searched_for_on_its_page():
    r, collection, _ = retriever([(fact(AMC, "aum"), 0.1), (fact(MID, "aum"), 0.05)])
    result = r.retrieve(prepare("what is the AUM of HDFC Mutual Fund?"))
    assert collection.calls[0]["where"] == {"source_id": AMC}
    assert ids(result) == [f"{AMC}:fact:aum"]


def test_nothing_needs_embedding_for_a_blank_question():
    r, collection, model = retriever([(fact(ELSS, "lock_in"), 0.2)])
    for question in ["", "   ", "?!"]:
        result = r.retrieve(prepare(question))
        assert not result.confident and result.chunks == [] and result.top_score == 0.0
    assert collection.calls == [] and model.seen == []


# --- ordering -----------------------------------------------------------------------------


def test_facts_asked_for_come_before_nearer_sections():
    rows = [
        (section(MID, "Investment objective"), 0.10),
        (section(MID, "Minimum investments"), 0.15),
        (fact(MID, "exit_load"), 0.40),
    ]
    r, _, _ = retriever(rows)
    result = r.retrieve(prepare("exit load of mid cap"))
    assert ids(result)[0] == f"{MID}:fact:exit_load"
    assert [hit.score for hit in result.chunks[1:]] == sorted(
        (hit.score for hit in result.chunks[1:]), reverse=True
    )  # the rest follow best first


def test_several_facts_come_in_the_order_they_were_asked():
    rows = [
        (section(MID, "Investment objective"), 0.05),
        (fact(MID, "benchmark"), 0.20),  # nearer than riskometer...
        (fact(MID, "riskometer"), 0.30),
    ]
    r, _, _ = retriever(rows)
    result = r.retrieve(prepare("riskometer and benchmark of mid cap"))
    assert ids(result)[:2] == [
        f"{MID}:fact:riskometer",
        f"{MID}:fact:benchmark",
    ]  # ...but asked first
    assert result.missing_facts == []
    result = r.retrieve(prepare("benchmark and riskometer of mid cap"))
    assert ids(result)[:2] == [f"{MID}:fact:benchmark", f"{MID}:fact:riskometer"]


def test_a_fact_chunk_that_the_plain_search_would_miss_is_still_found():
    far = fact(MID, "exit_load")
    sections = [(section(MID, f"Topic {n}"), 0.10 + n / 100) for n in range(SEARCH_DEPTH + 2)]
    r, collection, _ = retriever([*sections, (far, 0.90)])
    result = r.retrieve(prepare("exit load of mid cap"))
    plain = collection.query(query_embeddings=[[0.0]], n_results=SEARCH_DEPTH, where=None)
    assert far.chunk_id not in plain["ids"][0]  # nearest-neighbour search alone loses it
    assert ids(result)[0] == far.chunk_id  # the fact search does not
    assert result.chunks[0].score == pytest.approx(0.10)
    assert result.missing_facts == []


def test_other_facts_of_the_page_do_not_jump_the_queue():
    rows = [
        (fact(MID, "min_sip"), 0.05),  # not asked for
        (fact(MID, "exit_load"), 0.50),
    ]
    r, _, _ = retriever(rows)
    assert ids(r.retrieve(prepare("exit load of mid cap")))[0] == f"{MID}:fact:exit_load"


def test_ties_are_broken_by_page_order_then_chunk_id_so_results_are_stable():
    rows = [
        (section(MID, "How to Redeem x"), 0.30),
        (section(ELSS, "How to Redeem x"), 0.30),
        (section(LARGE, "How to Redeem x"), 0.30),
    ]
    for shuffled in (rows, rows[::-1]):
        r, _, _ = retriever(shuffled)
        result = r.retrieve(prepare("how do I redeem my money?"))
        assert result.source_id == LARGE  # first in the allowlist: large cap, flexi, ELSS, mid cap
        assert len(result.chunks) == 1


# --- glossary questions -------------------------------------------------------------------


def glossary_rows() -> list[tuple[Chunk, float]]:
    return [
        (fact(ELSS, "exit_load"), 0.40),
        (section(ELSS, "Exit load, stamp duty and tax"), 0.45),
        (glossary(ELSS, "Expense ratio"), 0.45),  # nearer than the Exit load entry below
        (glossary(ELSS, "Exit load"), 0.60),
        (glossary(MID, "Exit load"), 0.55),  # the same definition, nearer on another page
    ]


def test_a_glossary_question_gets_the_glossary_entry_first():
    r, collection, _ = retriever(glossary_rows())
    result = r.retrieve(prepare("what is exit load?"))
    assert ids(result)[0].endswith("understand-terms:-exit-load:0")
    assert result.chunks[0].chunk.metadata.section == "Understand terms: Exit load"
    assert len(collection.calls) == 1  # a meaning is wanted, so no one scheme's figure is searched


def test_the_entry_asked_about_wins_over_a_nearer_entry_for_another_term():
    r, _, _ = retriever(glossary_rows())
    first = r.retrieve(prepare("what is exit load?")).chunks[0].chunk.metadata
    assert first.section == "Understand terms: Exit load"  # not the nearer "Expense ratio" entry


def test_the_definition_is_taken_from_the_first_page_that_has_it():
    r, _, _ = retriever(glossary_rows())
    result = r.retrieve(prepare("what is exit load?"))
    assert result.source_id == ELSS  # not MID, though its copy is nearer: the page order decides
    assert {hit.chunk.metadata.source_id for hit in result.chunks} == {ELSS}


def test_a_plural_or_hyphenated_ask_still_finds_the_entry():
    rows = [(glossary(ELSS, "Lock-in period"), 0.5), (section(ELSS, "Other"), 0.1)]
    r, _, _ = retriever(rows)
    first = r.retrieve(prepare("what are lock in periods")).chunks[0].chunk.metadata
    assert first.section == "Understand terms: Lock-in period"


def test_no_glossary_entry_is_promoted_when_none_was_asked_about():
    rows = [(section(ELSS, "Investment objective"), 0.1), (glossary(ELSS, "Exit load"), 0.5)]
    r, _, _ = retriever(rows)
    result = r.retrieve(prepare("what is a mutual fund"))
    assert ids(result)[0] == f"{ELSS}:section:investment-objective:0"  # plain best-first order


def test_a_figure_question_is_not_answered_with_a_glossary_entry_first():
    r, _, _ = retriever([*glossary_rows(), (fact(MID, "exit_load"), 0.50)])
    result = r.retrieve(prepare("what is the exit load of HDFC Mid Cap Fund?"))
    assert ids(result)[0] == f"{MID}:fact:exit_load"


# --- one page, top_k, and confidence ------------------------------------------------------


def test_chunks_from_other_pages_are_dropped_once_the_first_chunk_fixes_the_page():
    rows = [
        (section(MID, "How to Redeem x"), 0.30),
        (section(ELSS, "How to Redeem x"), 0.31),
        (section(MID, "Investment objective"), 0.35),
        (section(AMC, "Key information"), 0.36),
    ]
    r, _, _ = retriever(rows)
    result = r.retrieve(prepare("how do I redeem my money?"))
    assert ids(result) == [
        f"{MID}:section:how-to-redeem-x:0",
        f"{MID}:section:investment-objective:0",
    ]
    assert result.source_id == MID


@pytest.mark.parametrize("top_k", [1, 2, 3])
def test_no_more_than_top_k_chunks_are_returned(top_k: int):
    rows = [(section(MID, f"Topic {n}"), 0.1 + n / 100) for n in range(6)]
    r, _, _ = retriever(rows, Settings(_env_file=None, top_k=top_k))
    result = r.retrieve(prepare("tell me about mid cap"))
    assert len(result.chunks) == top_k
    assert ids(result) == [f"{MID}:section:topic-{n}:0" for n in range(top_k)]  # the best ones


def test_the_default_top_k_is_what_the_settings_say():
    rows = [(section(MID, f"Topic {n}"), 0.1 + n / 100) for n in range(8)]
    r, _, _ = retriever(rows)
    assert len(r.retrieve(prepare("tell me about mid cap")).chunks) == SETTINGS.top_k


@pytest.mark.parametrize(
    ("distance", "confident"),
    [(0.10, True), (0.50, True), (0.5001, False), (0.90, False)],
)
def test_confident_means_the_best_chunk_reaches_min_sim(distance: float, confident: bool):
    r, _, _ = retriever([(section(MID, "Topic"), distance)], Settings(_env_file=None, min_sim=0.5))
    result = r.retrieve(prepare("tell me about mid cap"))
    assert result.confident is confident
    assert result.top_score == pytest.approx(1 - distance)


def test_confidence_judges_the_best_chunk_kept_not_the_first():
    rows = [(fact(MID, "exit_load"), 0.80), (section(MID, "Investment objective"), 0.20)]
    r, _, _ = retriever(rows, Settings(_env_file=None, min_sim=0.5))
    result = r.retrieve(prepare("exit load of mid cap"))
    assert (
        ids(result)[0] == f"{MID}:fact:exit_load"
    )  # the fact chunk leads, though it is a weak match
    assert result.top_score == pytest.approx(0.80) and result.confident


def test_a_weak_match_is_not_confident_but_still_reports_its_page():
    r, _, _ = retriever([(section(MID, "Topic"), 0.90)])
    result = r.retrieve(prepare("tell me about mid cap"))
    assert not result.confident and result.source_id == MID and result.chunks


def test_an_empty_index_is_never_confident():
    r, _, _ = retriever([])
    result = r.retrieve(prepare("something about nothing"))
    assert (result.chunks, result.top_score, result.confident, result.source_id) == (
        [],
        0.0,
        False,
        None,
    )


# --- facts that are not on the page -------------------------------------------------------


def test_when_every_fact_asked_for_is_missing_nothing_else_is_returned():
    rows = [
        (section(MID, "Investment objective"), 0.10),  # near, but not the answer
        (fact(MID, "exit_load"), 0.30),
    ]
    r, _, _ = retriever(rows)
    result = r.retrieve(prepare("lock-in period of HDFC Mid Cap Fund"))
    assert result.chunks == [] and not result.confident and result.top_score == 0.0
    assert result.missing_facts == ["lock_in"]
    assert result.source_id == MID  # the page to cite when saying it was not found there


def test_a_launch_date_is_never_found_because_it_is_never_stored():
    r, _, _ = retriever(
        [(fact(MID, "expense_ratio"), 0.1), (section(MID, "Investment objective"), 0.1)]
    )
    result = r.retrieve(prepare("When was HDFC Mid Cap Fund launched?"))
    assert result.missing_facts == ["launch_date"] and result.chunks == []


def test_when_only_some_facts_are_missing_the_rest_are_returned_and_the_gap_is_named():
    rows = [(fact(MID, "expense_ratio"), 0.2), (section(MID, "Investment objective"), 0.3)]
    r, _, _ = retriever(rows)
    result = r.retrieve(prepare("expense ratio and launch date of HDFC Mid Cap Fund"))
    assert ids(result)[0] == f"{MID}:fact:expense_ratio"
    assert result.missing_facts == ["launch_date"] and result.confident


def test_a_fact_missing_from_one_page_is_not_borrowed_from_another():
    rows = [(fact(ELSS, "lock_in"), 0.1), (fact(MID, "exit_load"), 0.1)]
    r, _, _ = retriever(rows)
    result = r.retrieve(prepare("lock-in period of HDFC Mid Cap Fund"))
    assert result.chunks == [] and result.missing_facts == ["lock_in"]


def test_a_fact_with_no_page_to_look_on_cannot_be_called_missing():
    r, _, _ = retriever([(fact(MID, "exit_load"), 0.1)])
    prep = prepare("lock in period")  # no scheme: the pipeline would ask first
    assert prep.clarify == "no_scheme"
    assert r.retrieve(prep).missing_facts == []


# --- how many vectors the index holds (for /api/health) -----------------------------------


def test_count_is_the_number_of_vectors_in_the_index():
    r, _, _ = retriever([(fact(ELSS, "lock_in"), 0.2), (fact(MID, "min_sip"), 0.3)])
    assert r.count() == 2
    assert retriever([])[0].count() == 0


def test_count_is_zero_while_there_is_no_index_to_count():
    assert Retriever(FakeModel(), None, SETTINGS).count() == 0


def test_count_on_the_real_index_matches_the_chunks_that_went_in(tiny_retriever):
    assert tiny_retriever.count() == len(read_chunks(FIXTURES / "chunks_golden.jsonl"))


# --- warming up and refusing a mismatched index ------------------------------------------


def test_a_matching_index_warms_up_and_is_checked_once(monkeypatch):
    calls: list[str] = []
    for name in ("assert_model_match", "assert_config_match"):
        original = getattr(retrieve_module, name)
        monkeypatch.setattr(
            retrieve_module,
            name,
            lambda *args, _o=original, _n=name: (calls.append(_n), _o(*args))[1],
        )
    r, _, _ = retriever([(fact(ELSS, "lock_in"), 0.2)])
    r.warm()
    r.warm()
    r.retrieve(prepare("ELSS lock-in?"))
    assert calls == ["assert_model_match", "assert_config_match"]


def test_an_index_built_with_another_model_is_refused():
    collection = FakeCollection([], metadata=good_metadata() | {"embedding_model": "other/model"})
    with pytest.raises(IndexMismatch, match="embedding model"):
        Retriever(FakeModel(), collection, SETTINGS).warm()


def test_an_index_with_the_wrong_dimension_is_refused():
    collection = FakeCollection([], metadata=good_metadata() | {"dim": 768})
    with pytest.raises(IndexMismatch, match="dimension"):
        Retriever(FakeModel(), collection, SETTINGS).warm()


def test_an_index_built_from_differently_configured_chunks_is_refused():
    collection = FakeCollection([], metadata=good_metadata() | {"chunk_cfg_hash": "0" * 40})
    with pytest.raises(IndexMismatch, match="config hash"):
        Retriever(FakeModel(), collection, SETTINGS).warm()


def test_an_index_that_records_nothing_is_refused():
    with pytest.raises(IndexMismatch):
        Retriever(FakeModel(), FakeCollection([], metadata={}), SETTINGS).warm()


def test_retrieving_without_warming_up_still_refuses_a_mismatched_index():
    collection = FakeCollection([], metadata=good_metadata() | {"embedding_model": "other/model"})
    with pytest.raises(IndexMismatch):
        Retriever(FakeModel(), collection, SETTINGS).retrieve(prepare("ELSS lock-in?"))


def test_nothing_is_opened_until_the_retriever_is_used(tmp_path: Path):
    path = tmp_path / "chroma"
    r = Retriever(settings=Settings(_env_file=None, chroma_path=path))
    assert not path.exists()  # creating a Retriever touches neither the index nor the model
    with pytest.raises(IndexMissing):
        r.warm()


def test_a_missing_index_is_reported_as_missing_not_as_a_crash(tmp_path: Path):
    r = Retriever(FakeModel(), settings=Settings(_env_file=None, chroma_path=tmp_path / "empty"))
    with pytest.raises(IndexMissing, match="make embed"):
        r.retrieve(prepare("ELSS lock-in?"))


def test_the_model_loads_once_even_when_many_threads_warm_up_together(monkeypatch):
    loads: list[int] = []

    def slow_load():
        loads.append(1)
        time.sleep(0.05)
        return FakeModel()

    monkeypatch.setattr(retrieve_module, "load_model", slow_load)
    r = Retriever(collection=FakeCollection([]), settings=SETTINGS)
    threads = [threading.Thread(target=r.warm) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert loads == [1]


def test_the_results_validate_as_the_shared_contract():
    rows = [(fact(MID, "exit_load"), 0.2), (section(MID, "Investment objective"), 0.3)]
    r, _, _ = retriever(rows)
    result = r.retrieve(prepare("exit load of mid cap"))
    assert RetrievalResult.model_validate(result.model_dump()) == result
    assert isinstance(result.prep, QueryPrep)


# --- the real model and a real (temporary) Chroma index -----------------------------------


@pytest.fixture(scope="session")
def model():
    return embed.load_model()


@pytest.fixture(scope="module")
def real(tmp_path_factory, model):
    """The synthetic documents' chunks, embedded and indexed exactly as `make embed` would."""
    chunks = read_chunks(FIXTURES / "chunks_golden.jsonl")
    path = tmp_path_factory.mktemp("retrieve-index") / "chroma"
    settings = Settings(_env_file=None, chroma_path=path)
    embed.build_index(
        chunks, chunk_cfg_hash=config_hash(load_aliases()), chroma_path=path, model=model
    )
    collection = get_collection(get_client(path), settings.collection)
    return Retriever(model, collection, settings), collection, settings, chunks


def test_a_real_index_passes_the_checks_and_serves_the_named_page(real):
    r, _, _, _ = real
    r.warm()
    for question, source in [
        ("expense ratio of mid cap", MID),
        ("ELSS lock-in", ELSS),
        ("how to redeem HDFC Mid Cap Fund", MID),
        ("who is the CEO of HDFC Mutual Fund", AMC),
    ]:
        result = r.retrieve(prepare(question))
        assert result.chunks, question
        assert {hit.chunk.metadata.source_id for hit in result.chunks} == {source}, question
        assert result.source_id == source


def test_a_real_index_returns_one_page_even_when_none_is_named(real):
    r, _, _, _ = real
    for question in ["how do I redeem my money", "what is the exit load", "tell me about the fund"]:
        result = r.retrieve(prepare(question))
        assert len({hit.chunk.metadata.source_id for hit in result.chunks}) <= 1, question


def test_a_real_index_puts_the_asked_fact_chunk_first(real):
    r, _, _, _ = real
    for question, key, source in [
        ("exit load of mid cap", "exit_load", MID),
        ("what is the expense ratio of HDFC Mid Cap Fund", "expense_ratio", MID),
        ("ELSS lock-in?", "lock_in", ELSS),
        ("total AUM of HDFC Mutual Fund", "aum", AMC),
    ]:
        result = r.retrieve(prepare(question))
        assert result.chunks[0].chunk.chunk_id == f"{source}:fact:{key}", question
        assert result.confident and result.missing_facts == []


def test_a_real_glossary_question_gets_the_glossary_entry(real):
    r, _, _, _ = real
    result = r.retrieve(prepare("what is exit load?"))
    assert result.chunks[0].chunk.metadata.section == "Understand terms: Exit load"
    assert result.source_id == ELSS  # the synthetic data has the entry on ELSS and mid cap pages


def test_a_real_index_reports_a_fact_it_does_not_have(real):
    r, _, _, _ = real
    result = r.retrieve(prepare("lock-in period of HDFC Mid Cap Fund"))  # only ELSS has a lock-in
    assert result.chunks == [] and result.missing_facts == ["lock_in"] and result.source_id == MID


def test_a_real_nonsense_question_is_not_confident(real):
    r, _, settings, _ = real
    result = r.retrieve(prepare("zxqv blorp fnord quux wibble"))
    assert not result.confident and result.top_score < settings.min_sim


def test_a_real_scores_equal_one_minus_the_distance_chroma_reports(real, model):
    r, collection, _, _ = real
    prep = prepare("expense ratio of mid cap")
    result = r.retrieve(prep)
    vector = embed.embed_texts([prep.expanded], model)
    direct = collection.query(
        query_embeddings=vector,
        n_results=collection.count(),
        where={"source_id": MID},
        include=["distances"],
    )
    distance = dict(zip(direct["ids"][0], direct["distances"][0], strict=True))
    for hit in result.chunks:
        assert hit.score == pytest.approx(1 - distance[hit.chunk.chunk_id], abs=1e-6)


def test_a_real_top_k_is_respected(real, model):
    _, collection, settings, _ = real
    small = Retriever(model, collection, Settings(_env_file=None, top_k=2))
    assert len(small.retrieve(prepare("tell me about HDFC Mid Cap Fund")).chunks) == 2
    assert settings.top_k >= 2


def test_a_real_index_built_with_a_stand_in_hash_is_refused(tmp_path: Path, model):
    chunks = read_chunks(FIXTURES / "chunks_golden.jsonl")
    embed.build_index(
        chunks, chunk_cfg_hash="c0ffee" * 6 + "c0ff", chroma_path=tmp_path, model=model
    )
    settings = Settings(_env_file=None, chroma_path=tmp_path)
    with pytest.raises(IndexMismatch, match="config hash"):
        Retriever(model, settings=settings).warm()


def test_a_real_index_for_another_embedding_model_is_refused(real, model):
    _, collection, _, _ = real
    other = Settings(_env_file=None, embed_model="sentence-transformers/another-model")
    with pytest.raises(IndexMismatch, match="embedding model"):
        Retriever(model, collection, other).warm()


def test_a_warm_question_takes_well_under_a_second(real):
    """Soft target 150 ms on CPU (logged, and a warning above it); a hard ceiling guards against
    a regression such as reloading the model for every question."""
    r, _, _, _ = real
    r.warm()
    prep = prepare("what is the expense ratio of HDFC Mid Cap Fund?")
    r.retrieve(prep)  # the first call pays for lazy initialisation inside the libraries
    timings = []
    for _ in range(20):
        started = time.perf_counter()
        r.retrieve(prep)
        timings.append((time.perf_counter() - started) * 1000)
    median, slowest = statistics.median(timings), max(timings)
    print(f"warm retrieval: median {median:.1f} ms, slowest {slowest:.1f} ms (target < 150 ms)")
    if median > 150:
        warnings.warn(
            f"warm retrieval median {median:.0f} ms is over the 150 ms target", stacklevel=1
        )
    assert median < 1000, f"warm retrieval median {median:.0f} ms"


def test_the_default_settings_are_what_these_tests_assume():
    assert get_settings().embed_model == SETTINGS.embed_model  # the fake index records this name

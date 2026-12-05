"""Phase 2: chunking. Facts, sections, packing, ids, determinism, the run and its gate."""

from __future__ import annotations

import json
import os
import random
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from common.errors import GateFailed
from common.models import Chunk, ChunkMeta, ProcessedDoc, Section
from common.text import split_sentences
from config.aliases import DEFAULT_PATH, load_aliases
from ingest import chunk as chunking
from ingest.chunk import MIN_TOKENS, OVERLAP, TARGET_MAX
from ingest.load import required_facts, write_doc
from ingest.sources import SOURCES
from ingest.tokenizer import MAX_TOKENS, count_tokens, count_wordpieces
from tests.processed_builders import FIXTURE_FILES, WHEN, fixture_docs

FIXTURES = Path(__file__).parent / "fixtures"
PREFIX = "Synthetic Fund | Section: "


# --- builders ---------------------------------------------------------------------------


def make_doc(
    source_id: str = "hdfc-mid-cap",
    *,
    facts: dict[str, str] | None = None,
    sections: list[Section] | None = None,
    name: str = "Synthetic Fund",
) -> ProcessedDoc:
    source = SOURCES[source_id]
    default_facts = (
        {"aum": "₹100 Cr"}
        if source.page_type == "amc"
        else {
            "expense_ratio": "9.99%",
            "exit_load": "Exit load of 9% within 9 days.",
            "min_sip": "₹111",
            "riskometer": "Very High",
            "benchmark": "Synthetic Index",
        }
    )
    return ProcessedDoc(
        source_id=source_id,
        source_url=source.url,
        page_type=source.page_type,
        scheme_name=name,
        category=source.category,
        scraped_at=WHEN,
        extractor="next_data",
        facts=default_facts if facts is None else facts,
        sections=[Section(title="About", text="A short synthetic text.")]
        if sections is None
        else sections,
    )


def section_doc(text: str, title: str = "Section") -> ProcessedDoc:
    return make_doc(sections=[Section(title=title, text=text)])


def line_of(label: str, wordpieces: int) -> str:
    """'Label: the the the ...' padded until it has at least ``wordpieces`` tokens."""
    line = f"{label}:"
    while count_wordpieces(line) < wordpieces:
        line += " the"
    return line


def body_lines(chunk: Chunk, prefix: str = PREFIX) -> list[str]:
    assert chunk.text.startswith(prefix)
    return chunk.text[len(prefix) :].split("\n")


def shared_run(previous: list[str], following: list[str]) -> int:
    """How many lines at the end of ``previous`` are repeated at the start of ``following``."""
    for size in range(min(len(previous), len(following)), 0, -1):
        if previous[-size:] == following[:size]:
            return size
    return 0


def copy_fixtures(directory: Path, *names: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name in names or FIXTURE_FILES:
        shutil.copy(FIXTURES / name, directory / name)
    return directory


def tiny_run(tmp_path: Path, *names: str) -> chunking.ChunkRun:
    return chunking.run_chunking(
        copy_fixtures(tmp_path / "in", *names), tmp_path / "chunks.jsonl", tmp_path / "report.json"
    )


# --- slug and text templates ------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        ("Understand terms: Exit load", "understand-terms-exit-load"),
        (
            "How to Invest in HDFC Mid Cap Fund Direct Growth?",
            "how-to-invest-in-hdfc-mid-cap-fund-direct-growth",
        ),
        ("Café  ₹ 100", "cafe-100"),
        ("!!!", "section"),
        ("", "section"),
        ("x" * 200, "x" * 80),
        ("a" * 79 + " b", "a" * 79),  # the cut never leaves a trailing dash
    ],
)
def test_slugify(title: str, slug: str):
    assert chunking.slugify(title) == slug


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0.73%", "0.73%."),
        ("Exit load of 1%.", "Exit load of 1%."),
        ("Why?", "Why?"),
        ("Done!", "Done!"),
        ("(Chief Officer)", "(Chief Officer)."),
    ],
)
def test_terminate_adds_a_full_stop_only_when_needed(value: str, expected: str):
    assert chunking.terminate(value) == expected


# --- fact chunks ------------------------------------------------------------------------


def test_fact_chunk_text_id_and_metadata():
    [chunk] = chunking.chunk_facts(make_doc(facts={"expense_ratio": "9.99%"}))
    assert chunk.chunk_id == "hdfc-mid-cap:fact:expense_ratio"
    assert (
        chunk.text
        == "Synthetic Fund | Expense ratio: 9.99%. Also called: total expense ratio, TER."
    )
    meta = chunk.metadata
    assert (meta.kind, meta.section, meta.fact_key, meta.fact_value) == (
        "fact",
        "Expense ratio",
        "expense_ratio",
        "9.99%",
    )
    assert meta.source_id == "hdfc-mid-cap" and meta.source_url == SOURCES["hdfc-mid-cap"].url
    assert meta.scheme_name == "Synthetic Fund" and meta.page_type == "scheme"
    assert meta.category == "Mid Cap" and meta.scraped_at == "2026-12-04"
    assert meta.token_count == count_tokens(chunk.text)


def test_a_value_that_already_ends_a_sentence_is_not_double_terminated():
    [chunk] = chunking.chunk_facts(make_doc(facts={"exit_load": "Exit load of 9% within 9 days."}))
    assert chunk.text == (
        "Synthetic Fund | Exit load: Exit load of 9% within 9 days. Also called: redemption charge."
    )


def test_a_fact_without_synonyms_has_no_also_called_clause():
    doc = make_doc("hdfc-amc", name="Synthetic AMC", facts={"compliance_officer": "Ms. Example"})
    [chunk] = chunking.chunk_facts(doc)
    assert chunk.text == "Synthetic AMC | Compliance officer: Ms. Example."


def test_one_chunk_per_present_fact_and_empty_values_are_skipped():
    doc = make_doc(facts={"expense_ratio": "9.99%", "exit_load": "  ", "min_sip": " ₹111 "})
    chunks = chunking.chunk_facts(doc)
    assert sorted(c.metadata.fact_key for c in chunks) == ["expense_ratio", "min_sip"]
    assert {c.metadata.fact_key: c.metadata.fact_value for c in chunks}["min_sip"] == "₹111"


def test_amc_pages_use_amc_labels_and_scheme_pages_use_scheme_labels():
    amc = chunking.chunk_facts(make_doc("hdfc-amc", facts={"aum": "₹100 Cr"}))[0]
    scheme = chunking.chunk_facts(make_doc(facts={"aum": "₹100 Cr"}))[0]
    assert "Total AUM (as of end of last quarter): ₹100 Cr." in amc.text
    assert "Fund size (AUM): ₹100 Cr." in scheme.text


def test_an_unlabelled_fact_still_gets_a_chunk_and_a_warning():
    warnings: list[str] = []
    [chunk] = chunking.chunk_facts(make_doc(facts={"mystery_fact": "x"}), warnings=warnings)
    assert chunk.text == "Synthetic Fund | Mystery fact: x."
    assert warnings == ["hdfc-mid-cap: no label for fact 'mystery_fact'; used 'Mystery fact'"]


# --- section chunks: basics -------------------------------------------------------------


def test_a_short_section_is_one_chunk_with_the_scheme_prefix():
    [chunk] = chunking.chunk_sections(section_doc("Grow money.", title="Investment objective"))
    assert chunk.chunk_id == "hdfc-mid-cap:section:investment-objective:0"
    assert chunk.text == "Synthetic Fund | Investment objective: Grow money."
    meta = chunk.metadata
    assert (meta.kind, meta.section, meta.fact_key, meta.fact_value) == (
        "section",
        "Investment objective",
        "",
        "",
    )
    assert meta.token_count == count_tokens(chunk.text)


def test_a_short_multi_line_section_stays_one_chunk_and_keeps_its_lines():
    text = "Min. for 1st investment: ₹222\nMin. for SIP: ₹111"
    [chunk] = chunking.chunk_sections(section_doc(text))
    assert chunk.text == PREFIX + text


def test_blank_lines_are_dropped_lines_are_stripped_and_empty_sections_vanish():
    [chunk] = chunking.chunk_sections(section_doc("  one  \n\n   \n two "))
    assert chunk.text == PREFIX + "one\ntwo"
    assert chunking.chunk_sections(section_doc("  \n \n")) == []


def test_different_titles_with_the_same_slug_get_distinct_ids():
    doc = make_doc(
        sections=[
            Section(title="Tax: Exit load", text="a"),
            Section(title="Tax - Exit load", text="b"),
        ]
    )
    ids = [c.chunk_id for c in chunking.chunk_sections(doc)]
    assert ids[0] == "hdfc-mid-cap:section:tax-exit-load:0"
    assert ids[1].startswith("hdfc-mid-cap:section:tax-exit-load-") and ids[1].endswith(":0")
    assert len(set(ids)) == 2
    assert [c.chunk_id for c in chunking.chunk_sections(doc)] == ids  # and it is stable


def test_identical_section_titles_are_refused_as_duplicate_ids():
    doc = make_doc(sections=[Section(title="Same", text="a"), Section(title="Same", text="b")])
    with pytest.raises(GateFailed, match="duplicate chunk ids") as caught:
        chunking.chunk_doc(doc)
    assert caught.value.problems == ["duplicate chunk id hdfc-mid-cap:section:same:0"]


def test_a_title_that_leaves_no_room_for_text_is_refused():
    title = "very long title " * 80  # about 240 tokens: the prefix alone exceeds the whole budget
    assert count_tokens(f"Synthetic Fund | {title}: ") + MIN_TOKENS > TARGET_MAX
    with pytest.raises(GateFailed, match="leaves no room"):
        chunking.chunk_sections(section_doc("text", title=title))


def test_a_title_just_inside_the_limit_is_accepted():
    for repeats in range(40, 80):  # find the longest title that still leaves MIN_TOKENS of room
        title = "very long title " * repeats
        if count_tokens(f"Synthetic Fund | {title}: ") + MIN_TOKENS > TARGET_MAX:
            break
        accepted = title
    chunks = chunking.chunk_sections(section_doc("short body", title=accepted))
    assert chunks and chunks[0].metadata.token_count <= TARGET_MAX


# --- section chunks: packing ------------------------------------------------------------


def test_every_chunk_fits_and_no_label_value_line_is_ever_split():
    lines = [line_of(f"Label {i}", 14) for i in range(40)]
    chunks = chunking.chunk_sections(section_doc("\n".join(lines)))
    assert len(chunks) > 1
    seen_order: list[int] = []
    for chunk in chunks:
        assert chunk.metadata.token_count <= TARGET_MAX
        assert count_tokens(chunk.text) <= TARGET_MAX
        for line in body_lines(chunk):
            assert line in lines, f"a line was cut: {line!r}"
        first = lines.index(body_lines(chunk)[0])
        assert not seen_order or first > seen_order[-1]  # each chunk starts later than the last
        seen_order.append(first)
    assert {line for chunk in chunks for line in body_lines(chunk)} == set(lines)


def test_consecutive_chunks_repeat_whole_lines_within_the_overlap_budget():
    lines = [line_of(f"Row {i}", 14) for i in range(40)]
    chunks = chunking.chunk_sections(section_doc("\n".join(lines)))
    for earlier, later in zip(chunks, chunks[1:], strict=False):
        run = shared_run(body_lines(earlier), body_lines(later))
        assert run >= 1, "the next chunk should start with the end of the previous one"
        repeated = "\n".join(body_lines(earlier)[-run:])
        assert count_wordpieces(repeated) <= OVERLAP


def test_a_long_last_line_is_not_repeated_because_it_exceeds_the_overlap_budget():
    lines = [line_of(f"Long {i}", 60) for i in range(10)]
    chunks = chunking.chunk_sections(section_doc("\n".join(lines)))
    assert len(chunks) > 1
    for earlier, later in zip(chunks, chunks[1:], strict=False):
        assert shared_run(body_lines(earlier), body_lines(later)) == 0


def test_a_long_paragraph_is_split_into_whole_sentences_joined_by_spaces():
    sentences = [f"Sentence {i} is about the fund and its fees." for i in range(40)]
    chunks = chunking.chunk_sections(section_doc(" ".join(sentences)))
    assert len(chunks) >= 3
    bodies = [c.text[len(PREFIX) :] for c in chunks]
    for chunk, body in zip(chunks, bodies, strict=True):
        assert chunk.metadata.token_count <= TARGET_MAX
        assert "\n" not in body  # sentences of one paragraph stay on one line
        assert body.startswith("Sentence ") and body.endswith("fees.")
    assert all(any(s in body for body in bodies) for s in sentences)
    for earlier, later in zip(bodies, bodies[1:], strict=False):
        assert shared_run(split_sentences(earlier), split_sentences(later)) >= 1


def test_decimals_abbreviations_and_initials_are_never_split_across_chunks():
    sentences = [
        f"Plan {i} charges 0.77% on Rs. 100 per SIP, e.g. an ELSS fund." for i in range(30)
    ]
    chunks = chunking.chunk_sections(section_doc(" ".join(sentences)))
    assert len(chunks) > 1
    for chunk in chunks:
        body = chunk.text[len(PREFIX) :]
        assert body.startswith("Plan ") and body.endswith("ELSS fund.")
        assert body.count("Rs. 100") == body.count("0.77%") == body.count("e.g. an ELSS")
        assert body.count("Plan ") == body.count("Rs. 100")


def test_an_over_long_sentence_is_hard_split_on_word_boundaries_losing_nothing():
    original = " ".join(f"w{i}" for i in range(500))  # one sentence, no full stop
    chunks = chunking.chunk_sections(section_doc(original))
    assert len(chunks) > 3
    bodies = [c.text[len(PREFIX) :] for c in chunks]
    assert all(c.metadata.token_count <= TARGET_MAX for c in chunks)
    assert " ".join(bodies) == original


def test_a_word_over_100_characters_is_one_unknown_token_so_it_never_needs_cutting():
    # BERT's tokenizer maps any word longer than 100 characters to a single [UNK].
    junk = "x" * 3000
    assert count_tokens(junk) == 3  # [CLS] [UNK] [SEP]
    [chunk] = chunking.chunk_sections(section_doc(junk))
    assert chunk.text == PREFIX + junk


def test_a_single_unbreakable_word_is_cut_inside_the_word_as_a_last_resort(monkeypatch):
    monkeypatch.setattr(chunking, "TARGET_MAX", 40)  # a tiny budget, so one word can overflow it
    original = "qzxjkvwy" * 12  # 96 characters: short enough to be tokenized, long in word pieces
    assert count_tokens(PREFIX + original) > 40
    chunks = chunking.chunk_sections(section_doc(original))
    assert len(chunks) > 1
    assert all(c.metadata.token_count <= 40 for c in chunks)
    assert "".join(c.text[len(PREFIX) :] for c in chunks) == original


def _filled_pair(second_target_total: int) -> tuple[str, str]:
    """Two lines that together bring a chunk to ``second_target_total`` tokens (prefix included)."""
    first = line_of("Alpha", 110)
    second = "Beta:"
    while count_tokens(PREFIX + first + "\n" + second + " the") <= second_target_total:
        second += " the"
    return first, second


def test_a_tiny_trailing_chunk_borrows_the_previous_chunks_last_line():
    first, second = _filled_pair(196)
    third = line_of("Gamma", 12)
    assert count_tokens(PREFIX + first + "\n" + second) <= TARGET_MAX  # one chunk holds two lines
    assert count_tokens(PREFIX + "\n".join([first, second, third])) > TARGET_MAX  # but not three
    assert count_wordpieces(second) > OVERLAP  # so there is no ordinary overlap either
    assert count_wordpieces(third) < MIN_TOKENS

    chunks = chunking.chunk_sections(section_doc("\n".join([first, second, third])))
    assert [body_lines(c) for c in chunks] == [[first, second], [second, third]]
    assert count_wordpieces("\n".join(body_lines(chunks[1]))) >= MIN_TOKENS


def test_a_tiny_trailing_chunk_stays_tiny_when_nothing_can_be_borrowed():
    big = line_of("Big", 185)
    third = line_of("Tiny", 12)
    assert count_tokens(PREFIX + big) <= TARGET_MAX  # the big line fits on its own
    assert count_tokens(PREFIX + big + "\n" + third) > TARGET_MAX  # so borrowing it cannot fit
    assert count_wordpieces(third) < MIN_TOKENS
    chunks = chunking.chunk_sections(section_doc("\n".join([big, third])))
    assert [body_lines(c) for c in chunks] == [[big], [third]]


def test_chunk_invariants_hold_on_random_sections():
    rng = random.Random(20261204)

    def random_text() -> str:
        lines = []
        for _ in range(rng.randint(1, 25)):
            kind = rng.choice(["short", "mid", "sentences", "plain"])
            if kind == "short":
                lines.append(line_of(f"L{rng.randint(0, 999)}", rng.randint(3, 25)))
            elif kind == "mid":
                lines.append(line_of(f"M{rng.randint(0, 999)}", rng.randint(30, 120)))
            elif kind == "sentences":
                count = rng.randint(8, 40)
                lines.append(
                    " ".join(
                        f"Fact {rng.randint(0, 99)} is stated for the record." for _ in range(count)
                    )
                )
            else:
                lines.append(
                    " ".join(f"w{rng.randint(0, 9999)}" for _ in range(rng.randint(60, 400)))
                )
        return "\n".join(lines)

    for _ in range(40):
        text = random_text()
        chunks = chunking.chunk_sections(section_doc(text))
        assert chunks
        assert all(c.metadata.token_count <= TARGET_MAX for c in chunks)
        assert [c.chunk_id.rsplit(":", 1)[1] for c in chunks] == [
            str(i) for i in range(len(chunks))
        ]
        bodies = [c.text[len(PREFIX) :] for c in chunks]
        original_words = set(text.split())
        assert original_words <= {w for body in bodies for w in body.split()}, "text was lost"
        for line in text.split("\n"):
            if count_tokens(PREFIX + line) <= TARGET_MAX:  # an atomic line must survive whole
                assert any(line in body for body in bodies), f"line was split: {line[:40]!r}"


# --- ids, ordering, determinism ---------------------------------------------------------


def test_natural_key_orders_numbers_numerically():
    ids = ["a:section:x:10", "a:section:x:2", "a:section:x:1", "a:fact:y"]
    assert sorted(ids, key=chunking.natural_key) == [
        "a:fact:y",
        "a:section:x:1",
        "a:section:x:2",
        "a:section:x:10",
    ]


def test_chunk_ids_are_unique_stable_and_ordered_naturally(tmp_path: Path):
    long_section = "\n".join(line_of(f"Row {i}", 60) for i in range(60))  # more than ten chunks
    docs_dir = tmp_path / "in"
    docs_dir.mkdir()
    write_doc(make_doc(sections=[Section(title="Long", text=long_section)]), docs_dir)

    first = chunking.build(docs_dir)
    second = chunking.build(docs_dir)
    assert not first.problems
    ids = [c.chunk_id for c in first.chunks]
    assert len(ids) == len(set(ids))
    assert ids == [c.chunk_id for c in second.chunks]
    assert ids == sorted(ids, key=chunking.natural_key)  # the output file is in sorted order
    numbers = [int(i.rsplit(":", 1)[1]) for i in ids if ":section:long:" in i]
    assert numbers == list(range(len(numbers))) and len(numbers) > 10


def test_two_runs_produce_byte_identical_files(tmp_path: Path):
    first = tiny_run(tmp_path / "a")
    second = tiny_run(tmp_path / "b")
    assert first.chunks_text == second.chunks_text
    assert first.report_text == second.report_text
    assert (tmp_path / "a" / "chunks.jsonl").read_bytes() == (
        tmp_path / "b" / "chunks.jsonl"
    ).read_bytes()


def test_chunk_metadata_is_scalar_only_for_chroma(tmp_path: Path):
    run = tiny_run(tmp_path)
    for chunk in run.chunks:
        values = chunk.metadata.model_dump().values()
        assert all(isinstance(v, str | int) and v is not None for v in values)
        assert ChunkMeta.model_validate(chunk.metadata.model_dump()) == chunk.metadata


# --- the run: files, report, gate -------------------------------------------------------


def test_run_writes_both_files_and_the_chunks_read_back(tmp_path: Path):
    run = tiny_run(tmp_path)
    assert chunking.read_chunks(tmp_path / "chunks.jsonl") == run.chunks
    lines = (tmp_path / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(run.chunks) and all(json.loads(line) for line in lines)
    assert (tmp_path / "chunks.jsonl").read_text(encoding="utf-8").endswith("\n")
    assert json.loads((tmp_path / "report.json").read_text(encoding="utf-8")) == run.report


def test_every_required_fact_has_a_fact_chunk_and_only_elss_has_a_lock_in(tmp_path: Path):
    run = tiny_run(tmp_path)
    ids = {c.chunk_id for c in run.chunks}
    for source_id, doc in fixture_docs().items():
        for key in required_facts(doc):
            assert f"{source_id}:fact:{key}" in ids
    assert "hdfc-elss:fact:lock_in" in ids
    assert "hdfc-mid-cap:fact:lock_in" not in ids


def test_the_report_summarises_counts_tokens_config_and_hash(tmp_path: Path):
    run = tiny_run(tmp_path)
    report = run.report
    assert report["ok"] is True and report["problems"] == [] and report["warnings"] == []
    assert report["chunk_cfg_hash"] == chunking.config_hash(load_aliases())
    assert report["config"] == {
        "target_max": TARGET_MAX,
        "overlap": OVERLAP,
        "min_tokens": MIN_TOKENS,
        "max_tokens": MAX_TOKENS,
        "template_version": chunking.TEMPLATE_VERSION,
        "tokenizer": "all-MiniLM-L6-v2",
    }
    totals = report["totals"]
    assert totals["documents"] == 3 and totals["chunks"] == len(run.chunks)
    assert totals["fact"] + totals["section"] == totals["chunks"]
    assert report["sources"]["hdfc-elss"]["fact"] == 9  # the eight scheme facts plus lock_in
    assert report["sources"]["hdfc-mid-cap"]["fact"] == 8
    assert report["sources"]["hdfc-amc"]["fact"] == 10
    tokens = report["tokens"]
    counts = [c.metadata.token_count for c in run.chunks]
    assert (tokens["min"], tokens["max"]) == (min(counts), max(counts))
    assert report["over_target"] == []


def test_a_chunk_between_the_target_and_the_model_limit_is_a_warning_not_a_failure(tmp_path: Path):
    docs_dir = tmp_path / "in"
    docs_dir.mkdir()
    long_value = " ".join(["the"] * 190)
    write_doc(make_doc(facts=make_doc().facts | {"exit_load": long_value}), docs_dir)
    run = chunking.run_chunking(docs_dir, tmp_path / "c.jsonl", tmp_path / "r.json")
    [entry] = run.report["over_target"]
    assert entry["chunk_id"] == "hdfc-mid-cap:fact:exit_load"
    assert TARGET_MAX < entry["tokens"] <= MAX_TOKENS


def test_a_chunk_over_the_model_limit_fails_the_run_and_keeps_the_old_chunks(tmp_path: Path):
    docs_dir = tmp_path / "in"
    docs_dir.mkdir()
    write_doc(make_doc(facts=make_doc().facts | {"exit_load": " ".join(["the"] * 400)}), docs_dir)
    output = tmp_path / "c.jsonl"
    output.write_text("PREVIOUS GOOD CHUNKS\n", encoding="utf-8")

    with pytest.raises(GateFailed) as caught:
        chunking.run_chunking(docs_dir, output, tmp_path / "r.json")

    assert any(
        "hdfc-mid-cap:fact:exit_load" in p and f"limit of {MAX_TOKENS}" in p
        for p in caught.value.problems
    )
    assert (
        output.read_text(encoding="utf-8") == "PREVIOUS GOOD CHUNKS\n"
    )  # never replaced by bad data
    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert report["ok"] is False and report["problems"]  # but the report explains why


def test_a_processed_document_that_fails_the_phase_1_gate_is_refused(tmp_path: Path):
    docs_dir = tmp_path / "in"
    docs_dir.mkdir()
    broken = make_doc(facts={"exit_load": "x", "min_sip": "y", "riskometer": "z", "benchmark": "w"})
    write_doc(broken, docs_dir)
    with pytest.raises(GateFailed) as caught:
        chunking.run_chunking(docs_dir, tmp_path / "c.jsonl", tmp_path / "r.json")
    assert any(
        "missing required facts: expense_ratio" in p and "fix Phase 1 first" in p
        for p in caught.value.problems
    )
    assert not (tmp_path / "c.jsonl").exists()


def test_unreadable_documents_an_empty_folder_and_duplicate_ids_are_problems(tmp_path: Path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(GateFailed, match="1 problem") as caught:
        chunking.run_chunking(empty, tmp_path / "c.jsonl", tmp_path / "r.json")
    assert "make load" in caught.value.problems[0]

    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "broken.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(GateFailed) as caught:
        chunking.run_chunking(bad, tmp_path / "c2.jsonl", tmp_path / "r2.json")
    assert "not a valid processed document" in caught.value.problems[0]

    twice = tmp_path / "twice"
    twice.mkdir()
    write_doc(make_doc(), twice)
    shutil.copy(twice / "hdfc-mid-cap.json", twice / "copy.json")
    with pytest.raises(GateFailed) as caught:
        chunking.run_chunking(twice, tmp_path / "c3.jsonl", tmp_path / "r3.json")
    assert any("duplicate chunk id hdfc-mid-cap:fact:" in p for p in caught.value.problems)


def test_read_chunks_explains_a_missing_file(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="make chunk"):
        chunking.read_chunks(tmp_path / "nope.jsonl")


# --- --check ----------------------------------------------------------------------------


def test_check_up_to_date_detects_every_kind_of_staleness(tmp_path: Path):
    docs_dir = copy_fixtures(tmp_path / "in")
    out, rep = tmp_path / "chunks.jsonl", tmp_path / "report.json"
    chunking.run_chunking(docs_dir, out, rep)
    assert chunking.check_up_to_date(docs_dir, out, rep) == []

    out.write_text(out.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert any("chunks.jsonl is stale" in m for m in chunking.check_up_to_date(docs_dir, out, rep))
    chunking.run_chunking(docs_dir, out, rep)

    changed = json.loads((docs_dir / "processed_mid_cap.json").read_text(encoding="utf-8"))
    changed["facts"]["expense_ratio"] = "1.11%"
    (docs_dir / "processed_mid_cap.json").write_text(json.dumps(changed), encoding="utf-8")
    assert any("stale" in m for m in chunking.check_up_to_date(docs_dir, out, rep))

    out.unlink()
    assert any(
        "chunks.jsonl is missing" in m for m in chunking.check_up_to_date(docs_dir, out, rep)
    )


# --- config hash ------------------------------------------------------------------------


def aliases_with(tmp_path: Path, name: str, mutate):
    data = yaml.safe_load(DEFAULT_PATH.read_text(encoding="utf-8"))
    mutate(data)
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_aliases(path)


def test_the_hash_is_stable_and_ignores_keywords(tmp_path: Path):
    base = chunking.config_hash(load_aliases())
    assert len(base) == 40 and base == chunking.config_hash(load_aliases())
    keywords_only = aliases_with(
        tmp_path, "kw.yaml", lambda d: d["facts"]["exit_load"]["keywords"].append("new keyword")
    )
    assert chunking.config_hash(keywords_only) == base  # keywords steer retrieval, not chunk text

    def reword_phase_4_blocks(d):
        d["schemes"]["hdfc-mid-cap"].append("a brand new alias")
        d["amc"].append("another name for the fund house")
        d["definitional"].append("spell out")

    phase_4 = aliases_with(tmp_path, "phase4.yaml", reword_phase_4_blocks)
    assert phase_4.schemes != load_aliases().schemes  # the edit did change the loaded aliases
    assert chunking.config_hash(phase_4) == base  # so a retrieval-only edit never forces a rebuild


def test_the_hash_changes_with_anything_that_shapes_chunk_text(tmp_path: Path, monkeypatch):
    base = chunking.config_hash(load_aliases())
    relabelled = aliases_with(
        tmp_path, "l.yaml", lambda d: d["facts"]["exit_load"].update(label="Exit fee")
    )
    reworded = aliases_with(
        tmp_path, "s.yaml", lambda d: d["facts"]["exit_load"]["synonyms"].append("fee")
    )
    amc = aliases_with(tmp_path, "a.yaml", lambda d: d["amc_facts"]["ceo"].update(label="Chief"))
    assert len({base, *map(chunking.config_hash, (relabelled, reworded, amc))}) == 4

    for name, value in (
        ("TEMPLATE_VERSION", "2"),
        ("TARGET_MAX", 150),
        ("OVERLAP", 20),
        ("MIN_TOKENS", 10),
        ("MAX_TOKENS", 128),
    ):
        monkeypatch.setattr(chunking, name, value)
        assert chunking.config_hash(load_aliases()) != base, name
        monkeypatch.undo()
    monkeypatch.setattr(
        chunking, "get_settings", lambda: SimpleNamespace(embed_model="other/model")
    )
    assert chunking.config_hash(load_aliases()) != base


# --- golden file and the committed artifacts --------------------------------------------


def test_golden_chunks_for_the_fixture_documents(tmp_path: Path):
    """Any change to chunk text changes the embeddings, so changes must be deliberate."""
    run = tiny_run(tmp_path)
    golden = FIXTURES / "chunks_golden.jsonl"
    if os.environ.get("UPDATE_GOLDEN"):
        golden.write_text(run.chunks_text, encoding="utf-8", newline="\n")
    assert golden.is_file(), "missing golden file; create it with UPDATE_GOLDEN=1"
    assert run.chunks_text == golden.read_text(encoding="utf-8"), (
        "chunk text changed. If intended, regenerate with: "
        "UPDATE_GOLDEN=1 .venv/bin/python -m pytest tests/test_chunk.py -k golden"
    )


def test_the_committed_chunks_match_a_fresh_run_on_the_committed_documents():
    from config.settings import get_settings

    if not list(get_settings().processed_dir.glob("*.json")):
        pytest.skip("no processed documents (run `make load`)")
    assert chunking.check_up_to_date() == []
    chunks = chunking.read_chunks()
    assert all(c.metadata.token_count <= MAX_TOKENS for c in chunks)
    assert all(c.metadata.token_count <= TARGET_MAX for c in chunks if c.metadata.kind == "section")


# --- command line -----------------------------------------------------------------------


def test_cli_success_prints_a_summary_and_exits_zero(tmp_path: Path, capsys):
    docs_dir = copy_fixtures(tmp_path / "in")
    args = [
        "--input",
        str(docs_dir),
        "--output",
        str(tmp_path / "c.jsonl"),
        "--report",
        str(tmp_path / "r.json"),
    ]
    assert chunking.main(args) == 0
    out = capsys.readouterr().out
    assert "hdfc-elss" in out and "chunk_cfg_hash" in out and "total" in out
    assert chunking.main([*args, "--check"]) == 0
    assert "up to date" in capsys.readouterr().out


def test_cli_failure_exits_one_and_lists_the_problems(tmp_path: Path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    args = [
        "--input",
        str(empty),
        "--output",
        str(tmp_path / "c.jsonl"),
        "--report",
        str(tmp_path / "r.json"),
    ]
    assert chunking.main(args) == 1
    assert "GATE FAILED" in capsys.readouterr().err
    assert chunking.main([*args, "--check"]) == 1
    assert "STALE" in capsys.readouterr().err

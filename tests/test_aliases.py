"""Phase 2: config/aliases.yaml loads, validates, and keeps its vocabulary unambiguous."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from common.models import AMC_FACT_KEYS, FACT_KEYS
from common.text import normalize_query
from config.aliases import DEFAULT_PATH, load_aliases
from ingest.sources import SOURCES


def write(tmp_path: Path, data: dict, name: str = "aliases.yaml") -> Path:
    """Write a YAML file. Use a new ``name`` per variant: the loader caches by path."""
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def entry(label: str = "A label", **extra) -> dict:
    return {"label": label, "synonyms": [], "keywords": [], **extra}


def valid(**overrides) -> dict:
    data = {
        "facts": {key: entry(key) for key in FACT_KEYS},
        "amc_facts": {key: entry(key) for key in AMC_FACT_KEYS},
        "schemes": {"hdfc-large-cap": ["large cap"], "hdfc-mid-cap": ["mid cap"]},
        "amc": ["hdfc mutual fund"],
        "definitional": ["what is"],
    }
    data.update(overrides)
    return data


# --- the real file ----------------------------------------------------------------------


def test_the_real_file_covers_every_fact_key():
    aliases = load_aliases()
    assert set(aliases.facts) == set(FACT_KEYS)
    assert set(aliases.amc_facts) == set(AMC_FACT_KEYS)
    for spec in [*aliases.facts.values(), *aliases.amc_facts.values()]:
        assert spec.label.strip() and spec.keywords


def test_keywords_are_lowercase_and_not_shared_between_facts():
    aliases = load_aliases()
    for block in (aliases.facts, aliases.amc_facts):
        seen: dict[str, str] = {}
        for spec in block.values():
            for keyword in spec.keywords:
                assert keyword == keyword.lower(), f"{spec.key}: {keyword!r} is not lowercase"
                assert seen.setdefault(keyword, spec.key) == spec.key, (
                    f"{keyword!r} is claimed by both {seen[keyword]} and {spec.key}"
                )


def test_amc_pages_use_their_own_labels_and_scheme_pages_do_not():
    aliases = load_aliases()
    assert aliases.fact_spec("aum", "amc").label == "Total AUM (as of end of last quarter)"
    assert aliases.fact_spec("aum", "scheme").label == "Fund size (AUM)"
    assert aliases.fact_spec("ceo", "amc").label == "CEO"
    assert aliases.fact_spec("ceo", "scheme") is None  # an AMC-only fact has no scheme label
    assert aliases.fact_spec("expense_ratio", "amc").label == "Expense ratio"  # falls back
    assert aliases.fact_spec("not_a_fact", "scheme") is None


def test_loading_is_cached_per_path():
    assert load_aliases() is load_aliases()
    assert load_aliases(DEFAULT_PATH) is load_aliases()


# --- validation -------------------------------------------------------------------------


def test_a_valid_minimal_file_loads(tmp_path: Path):
    aliases = load_aliases(write(tmp_path, valid()))
    assert aliases.facts["expense_ratio"].label == "expense_ratio"


def test_unknown_top_level_blocks_are_ignored_so_later_phases_can_add_their_own(tmp_path: Path):
    aliases = load_aliases(write(tmp_path, valid(some_future_block={"anything": ["goes"]})))
    assert set(aliases.facts) == set(FACT_KEYS)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["facts"].update({"made_up": entry()}), "not a known fact key"),
        (lambda d: d["amc_facts"].update({"expense_ratio": entry()}), "not a known fact key"),
        (
            lambda d: d["facts"]["exit_load"].update({"label": ""}),
            "label must be a non-empty string",
        ),
        (lambda d: d["facts"]["exit_load"].pop("label"), "label must be a non-empty string"),
        (
            lambda d: d["facts"]["exit_load"].update({"synonyms": "TER"}),
            "list of non-empty strings",
        ),
        (lambda d: d["facts"]["exit_load"].update({"keywords": [""]}), "list of non-empty strings"),
        (lambda d: d["facts"].update({"exit_load": "just text"}), "must be a mapping"),
        (lambda d: d.update({"facts": {}}), "non-empty mapping"),
        (lambda d: d.pop("facts"), "non-empty mapping"),
        (lambda d: d.pop("amc_facts"), "non-empty mapping"),
        (lambda d: d["facts"].pop("lock_in"), "no entry for lock_in"),
        (lambda d: d.pop("schemes"), "'schemes' must be a non-empty mapping"),
        (lambda d: d.update({"schemes": {}}), "'schemes' must be a non-empty mapping"),
        (lambda d: d["schemes"].update({"hdfc-mid-cap": []}), "schemes.hdfc-mid-cap must not be"),
        (lambda d: d["schemes"].update({"hdfc-mid-cap": "mid cap"}), "list of non-empty strings"),
        (lambda d: d["schemes"].update({"hdfc-mid-cap": ["!!!"]}), "has no words in it"),
        (
            lambda d: d["schemes"].update({"hdfc-mid-cap": ["Large-Cap"]}),
            "names both hdfc-large-cap and hdfc-mid-cap",
        ),
        (lambda d: d.pop("amc"), "amc must be a list"),
        (lambda d: d.update({"amc": []}), "amc must not be empty"),
        (lambda d: d.pop("definitional"), "definitional must be a list"),
        (lambda d: d.update({"definitional": []}), "definitional must not be empty"),
        (
            lambda d: (
                d["amc_facts"]["ceo"].update({"keywords": ["Expense  Ratio"]})
                or d["facts"]["expense_ratio"].update({"keywords": ["expense ratio"]})
            ),
            "means both expense_ratio and ceo",
        ),
    ],
)
def test_invalid_files_are_rejected_with_a_clear_message(tmp_path: Path, mutate, message: str):
    data = valid()
    mutate(data)
    with pytest.raises(ValueError, match=message):
        load_aliases(write(tmp_path, data))


def test_an_amc_fact_without_its_own_label_may_borrow_from_facts(tmp_path: Path):
    data = valid()
    del data["amc_facts"]["aum"]  # "aum" is also a scheme fact, so a label still exists
    assert load_aliases(write(tmp_path, data)).fact_spec("aum", "amc").label == "aum"
    del data["amc_facts"]["ceo"]  # but "ceo" has no label anywhere
    with pytest.raises(ValueError, match="no label for AMC facts ceo"):
        load_aliases(write(tmp_path, data, name="without_ceo.yaml"))


# --- the Phase 4 blocks -----------------------------------------------------------------


def test_the_real_scheme_phrases_cover_exactly_the_scheme_pages():
    scheme_ids = {s.id for s in SOURCES.values() if s.page_type == "scheme"}
    assert set(load_aliases().schemes) == scheme_ids
    assert all(load_aliases().schemes[sid] for sid in scheme_ids)


def test_every_real_phrase_is_already_normalised_so_it_can_be_matched_as_is():
    aliases = load_aliases()
    phrases = [
        *[p for group in aliases.schemes.values() for p in group],
        *aliases.amc,
        *aliases.definitional,
        *[
            k
            for spec in (*aliases.facts.values(), *aliases.amc_facts.values())
            for k in spec.keywords
        ],
    ]
    assert phrases and all(p == normalize_query(p) and p for p in phrases)


def test_phrases_are_normalised_on_load_and_repeats_removed(tmp_path: Path):
    data = valid(
        amc=["HDFC  Mutual-Fund", "hdfc mutual fund"],
        definitional=["What's", "what is", "WHATS"],
    )
    data["facts"]["lock_in"] = entry(keywords=["Lock-In", "lock in", "lockin"])
    aliases = load_aliases(write(tmp_path, data))
    assert aliases.amc == ("hdfc mutual fund",)
    assert aliases.definitional == ("what is",)  # what's and whats both mean "what is"
    assert aliases.facts["lock_in"].keywords == ("lock in", "lockin")


def test_the_real_file_reads_lock_in_and_whats_the_same_way_a_question_does():
    aliases = load_aliases()
    assert "lock in" in aliases.facts["lock_in"].keywords
    assert not any("-" in k for spec in aliases.facts.values() for k in spec.keywords)
    assert "what is" in aliases.definitional and not any("'" in p for p in aliases.definitional)


def test_the_same_keyword_may_appear_in_both_blocks_for_the_same_fact():
    aliases = load_aliases()  # "aum" is a scheme fact and an AMC fact, with shared keywords
    assert set(aliases.facts["aum"].keywords) & set(aliases.amc_facts["aum"].keywords)


def test_scheme_phrases_keep_the_order_they_were_written_in(tmp_path: Path):
    data = valid(schemes={"hdfc-mid-cap": ["zeta", "alpha", "mid"], "hdfc-large-cap": ["beta"]})
    assert load_aliases(write(tmp_path, data)).schemes["hdfc-mid-cap"] == ("zeta", "alpha", "mid")

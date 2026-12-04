"""Phase 2: config/aliases.yaml loads, validates, and keeps its vocabulary unambiguous."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from common.models import AMC_FACT_KEYS, FACT_KEYS
from config.aliases import DEFAULT_PATH, load_aliases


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
    aliases = load_aliases(write(tmp_path, valid(schemes={"hdfc-elss": ["elss"]})))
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

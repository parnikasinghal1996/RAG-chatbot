"""Load and validate ``config/aliases.yaml``: fact labels and the vocabulary for reading questions.

Phase 2 (chunking) uses each fact's ``label`` and ``synonyms``. Phase 4 (retrieval) uses the fact
``keywords`` and the ``schemes``, ``amc`` and ``definitional`` blocks. Phrases for Phase 4 are
normalised with ``normalize_query`` as they are loaded, so they compare directly against a
normalised question. Unknown top-level blocks are ignored so a later phase can add its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from common.models import AMC_FACT_KEYS, FACT_KEYS
from common.text import normalize_query
from config.settings import PROJECT_ROOT

DEFAULT_PATH = PROJECT_ROOT / "config" / "aliases.yaml"


@dataclass(frozen=True)
class FactSpec:
    key: str
    label: str
    synonyms: tuple[str, ...]
    keywords: tuple[str, ...]  # normalised phrases that mean this fact when found in a question


@dataclass(frozen=True)
class Aliases:
    facts: dict[str, FactSpec]  # scheme pages
    amc_facts: dict[str, FactSpec]  # the AMC overview page
    schemes: dict[str, tuple[str, ...]]  # source id -> normalised phrases that name the scheme
    amc: tuple[str, ...]  # normalised phrases that name the fund house
    definitional: tuple[str, ...]  # normalised phrases that ask what a term means

    def fact_spec(self, key: str, page_type: str) -> FactSpec | None:
        """The spec for ``key`` on a page type. AMC pages try ``amc_facts`` first."""
        if page_type == "amc" and key in self.amc_facts:
            return self.amc_facts[key]
        return self.facts.get(key)


def _strings(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ValueError(f"{where} must be a list of non-empty strings")
    return tuple(value)


def _phrases(value: Any, where: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    """A list of phrases, normalised like a question, with repeats removed (order kept)."""
    items = _strings(value, where)
    if not items and not allow_empty:
        raise ValueError(f"{where} must not be empty")
    phrases: list[str] = []
    for item in items:
        phrase = normalize_query(item)
        if not phrase:
            raise ValueError(f"{where}: {item!r} has no words in it")
        if phrase not in phrases:
            phrases.append(phrase)
    return tuple(phrases)


def _block(raw: Any, block: str, allowed: list[str]) -> dict[str, FactSpec]:
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"aliases.yaml: '{block}' must be a non-empty mapping")
    specs: dict[str, FactSpec] = {}
    for key, entry in raw.items():
        where = f"aliases.yaml: {block}.{key}"
        if key not in allowed:
            raise ValueError(f"{where} is not a known fact key (expected one of {allowed})")
        if not isinstance(entry, dict):
            raise ValueError(f"{where} must be a mapping with label, synonyms and keywords")
        label = entry.get("label")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"{where}.label must be a non-empty string")
        specs[key] = FactSpec(
            key=key,
            label=label.strip(),
            synonyms=_strings(entry.get("synonyms", []), f"{where}.synonyms"),
            keywords=_phrases(entry.get("keywords", []), f"{where}.keywords", allow_empty=True),
        )
    return specs


def _schemes(raw: Any) -> dict[str, tuple[str, ...]]:
    if not isinstance(raw, dict) or not raw:
        raise ValueError("aliases.yaml: 'schemes' must be a non-empty mapping")
    schemes: dict[str, tuple[str, ...]] = {}
    owner: dict[str, str] = {}
    for source_id, entry in raw.items():
        phrases = _phrases(entry, f"aliases.yaml: schemes.{source_id}")
        for phrase in phrases:
            if owner.setdefault(phrase, source_id) != source_id:
                raise ValueError(
                    f"aliases.yaml: the phrase {phrase!r} names both {owner[phrase]} "
                    f"and {source_id}; a phrase may name one scheme only"
                )
        schemes[str(source_id)] = phrases
    return schemes


def _check_keywords_name_one_fact(*blocks: dict[str, FactSpec]) -> None:
    """A keyword may not mean two different facts (the scheme and AMC blocks are read together)."""
    owner: dict[str, str] = {}
    for block in blocks:
        for key, spec in block.items():
            for keyword in spec.keywords:
                if owner.setdefault(keyword, key) != key:
                    raise ValueError(
                        f"aliases.yaml: the keyword {keyword!r} means both {owner[keyword]} "
                        f"and {key}"
                    )


@lru_cache(maxsize=4)
def _load(path: str) -> Aliases:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    facts = _block(raw.get("facts"), "facts", FACT_KEYS)
    amc_facts = _block(raw.get("amc_facts"), "amc_facts", AMC_FACT_KEYS)
    missing = [key for key in FACT_KEYS if key not in facts]
    if missing:
        raise ValueError(f"aliases.yaml: facts has no entry for {', '.join(missing)}")
    missing = [key for key in AMC_FACT_KEYS if key not in amc_facts and key not in facts]
    if missing:
        raise ValueError(f"aliases.yaml: no label for AMC facts {', '.join(missing)}")
    _check_keywords_name_one_fact(facts, amc_facts)
    return Aliases(
        facts=facts,
        amc_facts=amc_facts,
        schemes=_schemes(raw.get("schemes")),
        amc=_phrases(raw.get("amc"), "aliases.yaml: amc"),
        definitional=_phrases(raw.get("definitional"), "aliases.yaml: definitional"),
    )


def load_aliases(path: Path | None = None) -> Aliases:
    """Parse and validate the aliases file (cached per path)."""
    return _load(str(path or DEFAULT_PATH))

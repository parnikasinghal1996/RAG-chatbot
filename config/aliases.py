"""Load and validate ``config/aliases.yaml`` (fact labels and vocabulary).

Phase 2 uses ``label`` and ``synonyms``; Phase 4 will use ``keywords`` and add more blocks.
Unknown top-level blocks are ignored here so a later phase can add its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from common.models import AMC_FACT_KEYS, FACT_KEYS
from config.settings import PROJECT_ROOT

DEFAULT_PATH = PROJECT_ROOT / "config" / "aliases.yaml"


@dataclass(frozen=True)
class FactSpec:
    key: str
    label: str
    synonyms: tuple[str, ...]
    keywords: tuple[str, ...]


@dataclass(frozen=True)
class Aliases:
    facts: dict[str, FactSpec]  # scheme pages
    amc_facts: dict[str, FactSpec]  # the AMC overview page

    def fact_spec(self, key: str, page_type: str) -> FactSpec | None:
        """The spec for ``key`` on a page type. AMC pages try ``amc_facts`` first."""
        if page_type == "amc" and key in self.amc_facts:
            return self.amc_facts[key]
        return self.facts.get(key)


def _strings(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ValueError(f"{where} must be a list of non-empty strings")
    return tuple(value)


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
            keywords=_strings(entry.get("keywords", []), f"{where}.keywords"),
        )
    return specs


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
    return Aliases(facts=facts, amc_facts=amc_facts)


def load_aliases(path: Path | None = None) -> Aliases:
    """Parse and validate the aliases file (cached per path)."""
    return _load(str(path or DEFAULT_PATH))

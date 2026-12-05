"""Phase 5: decide what a question is before anything is searched (ARCHITECTURE 5.5).

Rules live in ``config/router_rules.yaml``. They are matched against the normalised question, in
the order advice, performance, out of scope; the first rule that fires decides, and a question no
rule fires on is factual. Rules are plain regular expressions, so the router is fast, needs no
model and gives the same answer every time. (An optional LLM classifier, ``LLM_ROUTER``, is not
built in v0.1.)

Personal data is dealt with before this (``rag.guardrails.scan_pii``). Whether a question names
one scheme, several, or none is ``prepare``'s business: "Which is better, large cap or mid cap?"
is advice here even though ``prepare`` would ask which scheme.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from common.models import Intent, QueryPrep
from common.text import normalize_query
from config.settings import PROJECT_ROOT

DEFAULT_PATH = PROJECT_ROOT / "config" / "router_rules.yaml"
KINDS = ("advice", "performance", "out_of_scope")  # in priority order
FACTUAL_RULE_ID = "default"


@dataclass(frozen=True)
class Rule:
    id: str
    kind: str
    pattern: re.Pattern[str]
    unless: re.Pattern[str] | None = None

    def fires_on(self, text: str) -> bool:
        return bool(self.pattern.search(text)) and not (self.unless and self.unless.search(text))


@dataclass(frozen=True)
class Rules:
    rules: tuple[Rule, ...]  # in priority order: advice, then performance, then out of scope

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(rule.id for rule in self.rules)


def _compile(value: Any, where: str) -> re.Pattern[str]:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where} must be a non-empty regular expression")
    try:
        return re.compile(value, re.IGNORECASE)
    except re.error as exc:
        raise ValueError(f"{where} is not a valid regular expression ({exc})") from exc


@lru_cache(maxsize=4)
def _load(path: str) -> Rules:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("router_rules.yaml must be a mapping of kind to rules")
    unknown = [kind for kind in raw if kind not in KINDS]
    if unknown:
        raise ValueError(f"router_rules.yaml: unknown kind(s) {unknown}; expected {list(KINDS)}")
    rules: list[Rule] = []
    seen: set[str] = set()
    for kind in KINDS:
        entries = raw.get(kind)
        if not isinstance(entries, list) or not entries:
            raise ValueError(f"router_rules.yaml: '{kind}' must be a non-empty list of rules")
        for number, entry in enumerate(entries, start=1):
            where = f"router_rules.yaml: {kind} rule {number}"
            if not isinstance(entry, dict):
                raise ValueError(f"{where} must be a mapping with id and pattern")
            rule_id = entry.get("id")
            if not isinstance(rule_id, str) or not rule_id.startswith(f"{kind}."):
                raise ValueError(f"{where}: id must be a string starting with '{kind}.'")
            if rule_id in seen:
                raise ValueError(f"{where}: id {rule_id!r} is used twice")
            seen.add(rule_id)
            unless = entry.get("unless")
            rules.append(
                Rule(
                    id=rule_id,
                    kind=kind,
                    pattern=_compile(entry.get("pattern"), f"{where} ({rule_id}) pattern"),
                    unless=_compile(unless, f"{where} ({rule_id}) unless") if unless else None,
                )
            )
    return Rules(rules=tuple(rules))


def load_rules(path: Path | None = None) -> Rules:
    """Parse and validate the rules file (cached per path)."""
    return _load(str(path or DEFAULT_PATH))


def classify(raw_query: str, prep: QueryPrep | None = None, rules: Rules | None = None) -> Intent:
    """What kind of question this is: advice, performance, out_of_scope, or factual.

    Matches the normalised question (``prep.normalized`` when ``prepare`` has run, else it is
    normalised here). Returns the id of the rule that fired, for the log.
    """
    text = prep.normalized if prep is not None else normalize_query(raw_query)
    for rule in (rules or load_rules()).rules:
        if rule.fires_on(text):
            return Intent(kind=rule.kind, rule_id=rule.id)  # type: ignore[arg-type]
    return Intent(kind="factual", rule_id=FACTUAL_RULE_ID)

"""Phase 1: turn one saved page into a validated ``ProcessedDoc`` (ARCHITECTURE 5.1).

Strategy ladder for facts (``--strategy`` can force one):
1. ``next_data``: the page's own ``__NEXT_DATA__`` JSON, mapped through ``field_map``.
2. ``dom``: label/value pairs in the rendered text. It only fills facts still missing, and it
   is always computed so it can cross-check the JSON.

Two kinds of section are added whichever strategy supplied the facts: the FAQ (a ``FAQPage``
ld+json block) and the glossary (``<h5>``/``<p>`` pairs under "Understand terms"; DOM only).
Every fact records where it came from in ``provenance``. Performance content is dropped here
(see ``denylist``) and listed in ``dropped``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date

from bs4 import BeautifulSoup

from common.errors import ExtractionError
from common.models import GLOSSARY_PREFIX, Extractor, ProcessedDoc, Section
from ingest import field_map
from ingest.denylist import denied_nodes_present, is_performance_text, keep_paragraphs
from ingest.normalize import (
    clean_text,
    format_inr,
    html_to_paragraphs,
)
from ingest.sources import Source

STRATEGIES = ("next_data", "dom")


# --- page wrapper -----------------------------------------------------------------------


class PageDoc:
    """Parsed HTML plus its visible text lines (what a reader sees, one element per line)."""

    def __init__(self, html: str) -> None:
        self.html = html
        self.soup = BeautifulSoup(html, "lxml")
        self._lines: list[str] | None = None

    @property
    def lines(self) -> list[str]:
        if self._lines is None:
            visible = BeautifulSoup(self.html, "lxml")
            for tag in visible(["script", "style", "noscript"]):
                tag.decompose()
            root = visible.body or visible
            cleaned = (clean_text(line) for line in root.get_text("\n").split("\n"))
            self._lines = [line for line in cleaned if line]
        return self._lines


@dataclass
class Facts:
    values: dict[str, str] = field(default_factory=dict)
    provenance: dict[str, str] = field(default_factory=dict)


@dataclass
class ExtractResult:
    doc: ProcessedDoc
    crosscheck: dict[str, str]  # fact -> "ok" | "no-dom" | "MISMATCH json=... dom=..."
    notes: list[str]


# --- layer 1: __NEXT_DATA__ -------------------------------------------------------------


def extract_next_data(page: PageDoc) -> dict | None:
    """The page's embedded JSON, or None if the script is absent."""
    tag = page.soup.find("script", id="__NEXT_DATA__")
    if tag is None:
        return None
    try:
        data = json.loads(tag.get_text())
    except json.JSONDecodeError as exc:
        raise ExtractionError("__NEXT_DATA__ is present but is not valid JSON") from exc
    if not isinstance(data, dict):
        raise ExtractionError("__NEXT_DATA__ is not a JSON object")
    return data


def _slug(source: Source) -> str:
    return source.url.rstrip("/").rsplit("/", 1)[-1]


def scheme_payload(next_data: dict, source: Source) -> dict:
    node = field_map.dig(next_data, ("props", "pageProps", "mfServerSideData"))
    if not isinstance(node, dict):
        raise ExtractionError("scheme data not found at props.pageProps.mfServerSideData")
    if node.get("search_id") != _slug(source):
        raise ExtractionError(
            f"payload search_id {node.get('search_id')!r} does not match {source.id} "
            f"({_slug(source)!r}); the page may have redirected"
        )
    return node


def amc_payload(next_data: dict, source: Source) -> dict:
    """The ``amcMainPageData`` item that holds this AMC's ``key_information``."""
    items = field_map.dig(next_data, ("props", "pageProps", "amcMainPageData"))
    if not isinstance(items, list):
        raise ExtractionError("AMC data not found at props.pageProps.amcMainPageData")
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("key_information"), dict):
            if item.get("search_id") != _slug(source):
                raise ExtractionError(
                    f"AMC search_id {item.get('search_id')!r} does not match {_slug(source)!r}"
                )
            return item
    raise ExtractionError("amcMainPageData has no item with key_information")


def resolve_facts(
    payload: dict,
    table: dict[str, tuple[list[field_map.Candidate], field_map.Formatter]],
    *,
    root: str,
    source_id: str,
) -> Facts:
    """Try each fact's candidate locations in order; first formatted value wins."""
    facts = Facts()
    overrides = field_map.SOURCE_OVERRIDES.get(source_id, {})
    for key, (candidates, formatter) in table.items():
        for candidate in overrides.get(key, candidates):
            raw = candidate(payload) if callable(candidate) else field_map.dig(payload, candidate)
            value = formatter(raw)
            if value:
                where = (
                    candidate.__name__ if callable(candidate) else field_map.render_path(candidate)
                )
                facts.values[key] = value
                facts.provenance[key] = f"next_data:{root}.{where}"
                break
    return facts


# --- sections ---------------------------------------------------------------------------

SectionWithSource = tuple[Section, str]


def scheme_core_sections(
    payload: dict | None, facts: dict[str, str], objective_fallback: str | None = None
) -> list[SectionWithSource]:
    """Objective, minimum investments, and exit load / stamp duty / tax."""
    out: list[SectionWithSource] = []
    data = payload or {}

    objective = clean_text(data.get("description"))
    source = "next_data:description"
    if not objective and objective_fallback:
        objective, source = objective_fallback, "dom:label 'Investment Objective'"
    if objective:
        out.append((Section(title="Investment objective", text=objective), source))

    minimums: list[str] = []
    first = format_inr(data.get("min_investment_amount")) or facts.get("min_lumpsum")
    second = format_inr(data.get("mini_additional_investment"))
    sip = facts.get("min_sip")
    if first:
        minimums.append(f"Min. for 1st investment: {first}")
    if second:
        minimums.append(f"Min. for 2nd investment: {second}")
    if sip:
        minimums.append(f"Min. for SIP: {sip}")
    if minimums:
        out.append((Section(title="Minimum investments", text="\n".join(minimums)), "facts"))

    charges: list[str] = []
    if facts.get("exit_load"):
        charges.append(f"Exit load: {facts['exit_load']}")
    stamp = clean_text(data.get("stamp_duty"))
    if stamp:
        charges.append(f"Stamp duty on investment: {stamp}")
    # Tax text legitimately says "returns are taxed at ..."; it is tax information, so it is kept.
    tax = clean_text(field_map.dig(data, ("category_info", "tax_impact")))
    if tax:
        charges.append(f"Tax implication: {tax}")
    if charges:
        out.append(
            (
                Section(title="Exit load, stamp duty and tax", text="\n".join(charges)),
                "next_data:exit_load,stamp_duty,category_info.tax_impact",
            )
        )
    return out


def _iter_ld_nodes(data: object) -> Iterator[dict]:
    if isinstance(data, list):
        for item in data:
            yield from _iter_ld_nodes(item)
    elif isinstance(data, dict):
        yield data
        yield from _iter_ld_nodes(data.get("@graph"))


def faq_sections(page: PageDoc) -> tuple[list[SectionWithSource], list[str]]:
    """FAQPage ld+json items as sections titled by their question; returns items are dropped."""
    sections: list[SectionWithSource] = []
    dropped: list[str] = []
    for tag in page.soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.get_text())
        except json.JSONDecodeError:
            continue
        for node in _iter_ld_nodes(data):
            if node.get("@type") != "FAQPage":
                continue
            for entry in node.get("mainEntity") or []:
                if not isinstance(entry, dict):
                    continue
                question = clean_text(entry.get("name"))
                answer = (entry.get("acceptedAnswer") or {}).get("text", "")
                paragraphs = html_to_paragraphs(answer)
                if not question or not paragraphs:
                    continue
                if is_performance_text(question) or any(is_performance_text(p) for p in paragraphs):
                    dropped.append(f"faq: {question}")
                else:
                    sections.append(
                        (Section(title=question, text="\n".join(paragraphs)), "ld+json:FAQPage")
                    )
    return sections, dropped


def glossary_sections(page: PageDoc) -> tuple[list[SectionWithSource], list[str]]:
    """``<h5>term</h5><p>definition</p>`` pairs under an "Understand terms" heading."""
    sections: list[SectionWithSource] = []
    dropped: list[str] = []
    seen: set[str] = set()
    heading = ""
    for element in page.soup.find_all(["h2", "h5"]):
        text = clean_text(element.get_text(""))
        if element.name == "h2":
            heading = text.lower()
            continue
        if heading != "understand terms":
            continue
        following = element.find_next_sibling()
        if following is None or following.name != "p":
            continue
        definition = clean_text(following.get_text(""))
        if not text or not definition or text in seen:
            continue
        seen.add(text)
        if is_performance_text(text) or is_performance_text(definition):
            dropped.append(f"glossary: {text}")
        else:
            sections.append(
                (Section(title=f"{GLOSSARY_PREFIX} {text}", text=definition), "dom:h2+h5/p")
            )
    return sections, dropped


def amc_sections(item: dict) -> tuple[list[SectionWithSource], list[str]]:
    """The "Key information" block and the AMC's narrative text (performance wording removed)."""
    sections: list[SectionWithSource] = []
    dropped: list[str] = []
    key_info = item["key_information"]

    lines = []
    for label, key, formatter in field_map.AMC_KEY_INFO_LINES:
        value = formatter(key_info.get(key))
        if value:
            lines.append(f"{label}: {value}")
    if lines:
        sections.append(
            (
                Section(title="Key information", text="\n".join(lines)),
                "next_data:amcMainPageData[key_information]",
            )
        )

    for entry in item.get("contentList") or []:
        if not isinstance(entry, dict):
            continue
        title = clean_text(entry.get("title"))
        kept, removed = keep_paragraphs(html_to_paragraphs(entry.get("content", "")))
        dropped.extend(f"paragraph in {title!r}: {text[:60]}" for text in removed)
        if title and kept:
            sections.append(
                (
                    Section(title=title, text="\n".join(kept)),
                    "next_data:amcMainPageData.contentList",
                )
            )
    return sections, dropped


def amc_key_information_from_facts(facts: dict[str, str]) -> list[SectionWithSource]:
    """DOM-only fallback: rebuild the "Key information" section from the facts found."""
    lines = [
        f"{label}: {facts[key]}"
        for key, label in field_map.AMC_FACT_LABELS.items()
        if facts.get(key)
    ]
    if not lines:
        return []
    return [(Section(title="Key information", text="\n".join(lines)), "dom:facts")]


def amc_dropped_nodes(next_data: dict) -> list[str]:
    """The AMC page's scheme listing carries return columns; record that it was not used."""
    items = field_map.dig(next_data, ("props", "pageProps", "amcMainPageData")) or []
    for item in items:
        rows = item.get("content") if isinstance(item, dict) else None
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            if any(key.startswith(("return", "sip_return")) for key in rows[0]):
                return ["amc_scheme_listing"]
    return []


# --- layer 2: DOM -----------------------------------------------------------------------

_PCT = re.compile(r"\d+(?:\.\d+)?%")
_INR = re.compile(r"₹[\d,]+(?:\.\d+)?")
_INR_CR = re.compile(r"₹[\d,]+(?:\.\d+)? ?Cr")
_DATE = re.compile(r"\d{1,2} [A-Za-z]{3} \d{4}")
_RISK = re.compile(rf"({'|'.join(field_map.RISK_LEVELS)}) Risk", re.IGNORECASE)
_LOCK = re.compile(r"(\d+)\s*([YM])\s*Lock-?in", re.IGNORECASE)
_INITIALS = re.compile(r"[A-Z]{2}")
_TENURE_START = re.compile(r"[A-Z][a-z]{2} \d{4}")
_PRESENT = re.compile(r"-\s*Present", re.IGNORECASE)


def _value_after(
    lines: list[str], label: str, pattern: re.Pattern[str] | None = None
) -> str | None:
    """The line right after a line equal to ``label`` (and matching ``pattern``, if given)."""
    target = label.lower()
    for index, line in enumerate(lines[:-1]):
        if line.lower() == target:
            candidate = lines[index + 1]
            if pattern is None or pattern.fullmatch(candidate):
                return candidate
    return None


def _spaced_cr(value: str | None) -> str | None:
    """'₹9,33,671.14Cr' -> '₹9,33,671.14 Cr' (only the AMC header omits the space)."""
    return re.sub(r"\s*Cr$", " Cr", value) if value else value


def dom_fund_managers(lines: list[str]) -> list[str]:
    """Current managers from the page's manager cards.

    Each card renders as four lines: initials, name, tenure start ("Jun 2023"), "- Present".
    Requiring the initials to match the name makes the pattern hard to hit by accident.
    """
    names: list[str] = []
    for index in range(len(lines) - 3):
        initials, name, start, until = lines[index : index + 4]
        if not (_INITIALS.fullmatch(initials) and _TENURE_START.fullmatch(start)):
            continue
        if not _PRESENT.fullmatch(until):
            continue
        words = name.split()
        if len(words) >= 2 and "".join(word[0] for word in words[:2]).upper() == initials:
            if name not in names:
                names.append(name)
    return names


def dom_scheme_facts(page: PageDoc) -> Facts:
    lines = page.lines
    facts = Facts()

    def put(key: str, value: str | None, how: str) -> None:
        if value:
            facts.values[key] = value
            facts.provenance[key] = f"dom:{how}"

    put("expense_ratio", _value_after(lines, "Expense ratio", _PCT), "label 'Expense ratio'")
    put("min_sip", _value_after(lines, "Min. for SIP", _INR), "label 'Min. for SIP'")
    put(
        "min_lumpsum",
        _value_after(lines, "Min. for 1st investment", _INR),
        "label 'Min. for 1st investment'",
    )
    put(
        "aum",
        _spaced_cr(_value_after(lines, "Fund size (AUM)", _INR_CR)),
        "label 'Fund size (AUM)'",
    )
    put("benchmark", _value_after(lines, "Fund benchmark"), "label 'Fund benchmark'")
    put("fund_manager", ", ".join(dom_fund_managers(lines)), "fund management cards")

    for line in lines:
        match = _RISK.fullmatch(line)
        if match:
            put("riskometer", field_map.format_risk(match.group(1)), "line '<level> Risk'")
            break
    for line in lines:
        match = _LOCK.search(line)
        if match:
            count, unit = int(match.group(1)), match.group(2).upper()
            word = "year" if unit == "Y" else "month"
            put("lock_in", f"{count} {word}{'' if count == 1 else 's'}", "line '<n>Y Lock-in'")
            break
    heading = "Exit load, stamp duty and tax"
    for index, line in enumerate(lines[:-2]):
        if line == heading and lines[index + 1].lower() == "exit load":
            put("exit_load", lines[index + 2], f"block '{heading}'")
            break
    return facts


def dom_amc_facts(page: PageDoc) -> Facts:
    lines = page.lines
    facts = Facts()

    def put(key: str, value: str | None, label: str) -> None:
        if value:
            facts.values[key] = value
            facts.provenance[key] = f"dom:label '{label}'"

    put("aum", _spaced_cr(_value_after(lines, "AUM", _INR_CR)), "AUM")
    put(
        "incorporation_date",
        _value_after(lines, "AMC Incorporation Date", _DATE),
        "AMC Incorporation Date",
    )
    for key, label in (
        ("trustee", "Trustee organisation"),
        ("managing_director", "MD"),
        ("ceo", "CEO"),
        ("cio", "CIO"),
        ("compliance_officer", "Compliance Officer"),
        ("investor_service_officer", "Investor Service Officer"),
    ):
        put(key, _value_after(lines, label), label)

    # Sponsors are listed one per line between two known labels.
    try:
        start = lines.index("Sponsor name") + 1
        end = lines.index("Trustee organisation", start)
    except ValueError:
        return facts
    put("sponsor", ", ".join(lines[start:end]), "Sponsor name")
    return facts


def dom_objective(page: PageDoc) -> str | None:
    return _value_after(page.lines, "Investment Objective")


def dom_h1(page: PageDoc) -> str:
    heading = page.soup.find("h1")
    return clean_text(heading.get_text("")) if heading else ""


def crosscheck(json_facts: dict[str, str], dom_facts: dict[str, str]) -> dict[str, str]:
    """Compare what the JSON said with what the rendered page shows (informational)."""

    def norm(text: str) -> str:
        return re.sub(r"\s+", "", text).lower().rstrip(".")

    report: dict[str, str] = {}
    for key, value in json_facts.items():
        shown = dom_facts.get(key)
        if shown is None:
            report[key] = "no-dom"
        elif norm(shown) == norm(value):
            report[key] = "ok"
        else:
            report[key] = f"MISMATCH json={value!r} dom={shown!r}"
    return report


# --- orchestration ----------------------------------------------------------------------


def extract_doc(
    source: Source,
    html: str,
    *,
    scraped_at: date,
    strategy: str | None = None,
) -> ExtractResult:
    """Extract one page. ``strategy`` limits where *facts* may come from (None = ladder)."""
    if strategy not in (None, *STRATEGIES):
        raise ExtractionError(
            f"unsupported strategy {strategy!r}; use one of {', '.join(STRATEGIES)} "
            "(the optional Playwright renderer is not implemented: not needed, because the "
            "static HTML carries __NEXT_DATA__)"
        )
    use_json = strategy in (None, "next_data")
    use_dom = strategy in (None, "dom")
    is_amc = source.page_type == "amc"

    page = PageDoc(html)
    notes: list[str] = []
    facts = Facts()
    json_facts: dict[str, str] = {}
    sections: list[SectionWithSource] = []
    dropped: set[str] = set()
    primary: Extractor | None = None
    name = ""
    category = source.category
    payload: dict | None = None
    next_data: dict | None = None

    # layer 1: __NEXT_DATA__
    if use_json:
        try:
            next_data = extract_next_data(page)
            if next_data is None:
                notes.append("no __NEXT_DATA__ script on the page")
            else:
                payload = (amc_payload if is_amc else scheme_payload)(next_data, source)
        except ExtractionError as exc:
            notes.append(str(exc))
            payload = None

    if payload is not None:
        primary = "next_data"
        if is_amc:
            info = payload["key_information"]
            facts = resolve_facts(
                info,
                field_map.AMC_FACTS,
                root="amcMainPageData[key_information]",
                source_id=source.id,
            )
            name = clean_text(info.get("fund_house"))
            dropped.update(amc_dropped_nodes(next_data or {}))
            amc_secs, amc_dropped = amc_sections(payload)
            sections.extend(amc_secs)
            dropped.update(amc_dropped)
        else:
            facts = resolve_facts(
                payload, field_map.SCHEME_FACTS, root="mfServerSideData", source_id=source.id
            )
            name = clean_text(payload.get("scheme_name"))
            category = clean_text(payload.get("sub_category")) or source.category
            dropped.update(denied_nodes_present(payload))
        json_facts = dict(facts.values)

    # layer 2: DOM (always computed: cross-check, and fills facts that are still missing)
    dom = dom_amc_facts(page) if is_amc else dom_scheme_facts(page)
    if use_dom:
        for key, value in dom.values.items():
            if key not in facts.values:
                facts.values[key] = value
                facts.provenance[key] = dom.provenance[key]
                primary = primary or "dom"

    if primary is None:
        tried = "; ".join(notes) or "none tried"
        raise ExtractionError(f"{source.id}: no extraction strategy produced data ({tried})")

    # name
    if name:
        facts.provenance["scheme_name"] = (
            "next_data:amcMainPageData[key_information].fund_house"
            if is_amc
            else "next_data:mfServerSideData.scheme_name"
        )
    elif dom_h1(page):
        name = dom_h1(page)
        facts.provenance["scheme_name"] = "dom:h1"
    else:
        name = source.display_name
        facts.provenance["scheme_name"] = "source:display_name"

    # sections
    if is_amc and payload is None:
        sections.extend(amc_key_information_from_facts(facts.values))
    if not is_amc:
        sections.extend(scheme_core_sections(payload, facts.values, dom_objective(page)))
        faq, faq_dropped = faq_sections(page)
        glossary, glossary_dropped = glossary_sections(page)
        sections.extend(faq)
        sections.extend(glossary)
        dropped.update(faq_dropped)
        dropped.update(glossary_dropped)

    seen: set[str] = set()
    final_sections: list[Section] = []
    for section, provenance in sections:
        if section.title in seen:
            notes.append(f"duplicate section title skipped: {section.title!r}")
            continue
        seen.add(section.title)
        final_sections.append(section)
        facts.provenance[f"section:{section.title}"] = provenance

    doc = ProcessedDoc(
        source_id=source.id,
        source_url=source.url,
        page_type=source.page_type,
        scheme_name=name,
        category=category,
        scraped_at=scraped_at,
        extractor=primary,
        facts=facts.values,
        provenance=facts.provenance,
        sections=final_sections,
        factsheet_url=None,  # none of the five pages links to a factsheet (see source_schema.md)
        dropped=sorted(dropped),
    )
    return ExtractResult(doc=doc, crosscheck=crosscheck(json_facts, dom.values), notes=notes)

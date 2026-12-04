"""Phase 1: normalisers, denylist, the extraction ladder, and the traps found in discovery."""

from __future__ import annotations

from datetime import date

import pytest

from common.errors import ExtractionError
from common.models import ProcessedDoc
from ingest import extract, field_map
from ingest.denylist import (
    denied_nodes_present,
    is_performance_text,
    keep_paragraphs,
    mentions_hard_performance_terms,
)
from ingest.extract import ExtractResult, PageDoc, extract_doc, extract_next_data
from ingest.normalize import (
    clean_text,
    format_aum_cr,
    format_date,
    format_inr,
    format_lock_in,
    format_names,
    format_percent,
    html_to_paragraphs,
    indian_grouping,
)
from ingest.sources import SOURCES
from tests.html_builders import (
    amc_html,
    amc_items,
    elss_payload,
    scheme_html,
    scheme_payload,
)

MID = SOURCES["hdfc-mid-cap"]
ELSS = SOURCES["hdfc-elss"]
AMC = SOURCES["hdfc-amc"]
WHEN = date(2026, 12, 4)

EXPECTED_SCHEME_FACTS = {
    "expense_ratio": "9.99%",
    "exit_load": "Exit load of 9% if redeemed within 9 days.",
    "min_sip": "₹111",
    "min_lumpsum": "₹222",
    "riskometer": "Very High",
    "benchmark": "Synthetic 150 Total Return Index",
    "fund_manager": "Alice Example, Bob Example",
    "aum": "₹12,34,567.89 Cr",
}
EXPECTED_AMC_FACTS = {
    "aum": "₹1,23,456.79 Cr",
    "incorporation_date": "02 Jan 2000",
    "sponsor": "Sponsor One Ltd., Sponsor Two Ltd.",
    "trustee": "Synthetic Trustee Co",
    "managing_director": "Mr. Managing Example",
    "ceo": "Chief Example(Chief Executive Officer)",
    "cio": "Head - Equities: C Example",
    "compliance_officer": "Ms. Compliance Example",
    "investor_service_officer": "Mr. Service Example",
    "address": "1 Synthetic Street, Example City",
}


def run(source, html: str, **kwargs) -> ExtractResult:
    return extract_doc(source, html, scraped_at=WHEN, **kwargs)


def all_text(doc: ProcessedDoc) -> str:
    return "\n".join(section.text for section in doc.sections)


def titles(doc: ProcessedDoc) -> list[str]:
    return [section.title for section in doc.sections]


# --- normalisers ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        (0, "0"),
        (999, "999"),
        (1000, "1,000"),
        (12345, "12,345"),
        (123456, "1,23,456"),
        (1234567, "12,34,567"),
        (100687, "1,00,687"),
        (933671, "9,33,671"),
        (12345678, "1,23,45,678"),
        (-1234567, "-12,34,567"),
    ],
)
def test_indian_grouping(number: int, expected: str):
    assert indian_grouping(number) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (100, "₹100"),
        ("500", "₹500"),
        (100.0, "₹100"),
        ("1,000", "₹1,000"),
        (1500.5, "₹1,500.50"),
        (0, None),
        (-5, None),
        (None, None),
        ("abc", None),
        (True, None),
    ],
)
def test_format_inr(value, expected):
    assert format_inr(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (100687.07, "₹1,00,687.07 Cr"),
        (37466.3, "₹37,466.30 Cr"),
        ("933671.13933074", "₹9,33,671.14 Cr"),
        (1.005, "₹1.01 Cr"),  # half-up, not banker's rounding
        (0, None),
        (None, None),
        ("n/a", None),
    ],
)
def test_format_aum_cr(value, expected):
    assert format_aum_cr(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0.73", "0.73%"),
        ("0.8", "0.8%"),
        (0.73, "0.73%"),
        ("1.18%", "1.18%"),
        (" 2 ", "2%"),
        ("abc", None),
        (None, None),
        ("", None),
    ],
)
def test_format_percent_keeps_the_numbers_own_digits(value, expected):
    assert format_percent(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"years": 3, "months": 0, "days": 0}, "3 years"),
        ({"years": 1}, "1 year"),
        ({"years": None, "months": 6}, "6 months"),
        ({"years": 3, "months": 6}, "3 years 6 months"),
        ({"years": None, "months": None, "days": None}, None),
        ({"years": 0, "months": 0, "days": 0}, None),
        (None, None),
        ("3", None),
    ],
)
def test_format_lock_in(value, expected):
    assert format_lock_in(value) == expected


def test_format_date_names_and_clean_text():
    assert format_date("1999-12-10T00:00") == "10 Dec 1999"
    assert format_date("2026-01-05") == "05 Jan 2026"
    assert format_date("garbage") == "garbage"
    assert format_date("") is None
    assert format_names(["A", "B", "A"]) == "A, B"
    assert format_names("Solo") == "Solo"
    assert format_names(["  A  ", "B\r\n"]) == "A, B"
    assert format_names([]) is None and format_names([None, ""]) is None
    assert clean_text("a\r\nb c​  d ") == "a b c d"
    assert clean_text(None) == ""


def test_html_to_paragraphs():
    assert html_to_paragraphs('<p>The term <a href="x"> Expense Ratio </a>for</p>') == [
        "The term Expense Ratio for"
    ]
    assert html_to_paragraphs("<ul><li>a</li><li>b</li></ul>") == ["a", "b"]
    assert html_to_paragraphs("<div><p>outer <b>bold</b></p></div>") == ["outer bold"]
    assert html_to_paragraphs("plain text") == ["plain text"]
    assert html_to_paragraphs("") == [] and html_to_paragraphs("   ") == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("very high", "Very High"),
        ("Low to Moderate", "Low to Moderate"),
        ("Moderately High", "Moderately High"),
        ("Moderately High Riskometer", None),
        ("Banana", None),
        (None, None),
    ],
)
def test_format_risk_accepts_only_known_levels(value, expected):
    assert field_map.format_risk(value) == expected


def test_dig_and_render_path():
    data = {"a": [{"b": 1}, {"b": None}, {"b": ""}, {"b": 4}], "c": {"d": "x"}}
    assert field_map.dig(data, ("c", "d")) == "x"
    assert field_map.dig(data, ("a", 0, "b")) == 1
    assert field_map.dig(data, ("a", -1, "b")) == 4
    assert field_map.dig(data, ("a", "*", "b")) == [1, 4]  # None and "" are skipped
    assert field_map.dig(data, ("a", 9, "b")) is None
    assert field_map.dig(data, ("c", 0)) is None
    assert field_map.dig(data, ("zzz",)) is None
    assert field_map.render_path(("return_stats", 0, "risk")) == "return_stats[0].risk"
    assert field_map.render_path(("fund_manager_details", "*", "person_name")) == (
        "fund_manager_details[*].person_name"
    )


# --- denylist ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "What kind of returns does X provide?",
        "Annualised returns",
        "5Y CAGR is high",
        "XIRR",
        "Rank within category",
        "The fund outperformed its benchmark",
        "Peer comparison",
        "Sharpe ratio",
        "track record of 13 years",
        "returns are taxed at 20%",  # flagged on purpose; the tax section is exempted by design
    ],
)
def test_performance_text_is_detected(text: str):
    assert is_performance_text(text)


@pytest.mark.parametrize(
    "text",
    [
        "How to Redeem X?",
        "Exit load of 1% if redeemed within 1 year.",
        "What is the AUM of X?",
        "Understand terms: Exit load",
        "Stamp duty on investment",
        "Minimum investments",
        "Frankfurt branch",
    ],
)
def test_ordinary_text_is_not_flagged(text: str):
    assert not is_performance_text(text)


def test_hard_terms_are_narrow_so_tax_text_is_fine():
    assert mentions_hard_performance_terms("CAGR of 5%") and mentions_hard_performance_terms("xirr")
    assert not mentions_hard_performance_terms("returns are taxed at 20%")
    assert not mentions_hard_performance_terms("NIFTY 100 Total Return Index")


def test_denied_nodes_and_keep_paragraphs():
    payload = {"stats": [1], "analysis": [], "meta_desc": "x", "sip_return": {}, "other": 1}
    assert denied_nodes_present(payload) == ["meta_desc", "stats"]  # empty values do not count
    assert keep_paragraphs(["fine", "high returns", "also fine"]) == (
        ["fine", "also fine"],
        ["high returns"],
    )


# --- __NEXT_DATA__ ----------------------------------------------------------------------


def test_extract_next_data_present_missing_malformed():
    assert extract_next_data(PageDoc(scheme_html()))["props"]["pageProps"]["mfServerSideData"]
    assert extract_next_data(PageDoc("<html><body>hi</body></html>")) is None
    bad = '<script id="__NEXT_DATA__" type="application/json">{not json</script>'
    with pytest.raises(ExtractionError, match="not valid JSON"):
        extract_next_data(PageDoc(bad))
    arr = '<script id="__NEXT_DATA__" type="application/json">[1, 2]</script>'
    with pytest.raises(ExtractionError, match="not a JSON object"):
        extract_next_data(PageDoc(arr))


def test_page_lines_are_one_element_per_line_without_scripts():
    page = PageDoc(
        "<body><div>A</div><script>var x=1;</script><div>B</div><style>p{}</style></body>"
    )
    assert page.lines == ["A", "B"]


# --- scheme page: the happy path --------------------------------------------------------


@pytest.fixture(scope="module")
def mid() -> ExtractResult:
    return run(MID, scheme_html())


def test_scheme_facts_are_exactly_what_the_page_displays(mid: ExtractResult):
    assert mid.doc.facts == EXPECTED_SCHEME_FACTS
    assert mid.doc.extractor == "next_data"
    assert mid.doc.scheme_name == "Synthetic Mid Cap Fund Direct Growth"
    assert mid.doc.category == "Mid Cap"
    assert mid.doc.page_type == "scheme" and mid.doc.source_id == "hdfc-mid-cap"
    assert mid.doc.source_url == MID.url and mid.doc.scraped_at == WHEN
    assert mid.doc.factsheet_url is None


def test_every_fact_records_where_it_came_from(mid: ExtractResult):
    prov = mid.doc.provenance
    assert prov["riskometer"] == "next_data:mfServerSideData.return_stats[0].risk"
    assert prov["benchmark"] == "next_data:mfServerSideData.benchmark_name"
    assert prov["fund_manager"] == "next_data:mfServerSideData.fund_manager_details[*].person_name"
    assert prov["scheme_name"] == "next_data:mfServerSideData.scheme_name"
    assert all(key in prov for key in mid.doc.facts)


def test_the_traps_from_discovery_are_avoided(mid: ExtractResult):
    facts = mid.doc.facts
    assert "Stale Manager" not in facts["fund_manager"]  # top-level fund_manager is stale
    assert facts["riskometer"] == "Very High"  # not the launch-time nfo_risk ("Low")
    assert facts["benchmark"] == "Synthetic 150 Total Return Index"  # the displayed name
    assert "launch_date" not in facts  # the page contradicts itself
    assert "lock_in" not in facts  # not on a non-ELSS page
    everything = all_text(mid.doc) + " ".join(facts.values())
    for leaked in ("10 Dec 1999", "9,99,999", "Stale Manager", "three year return"):
        assert leaked not in everything


def test_sections_are_core_then_faq_then_glossary(mid: ExtractResult):
    assert titles(mid.doc) == [
        "Investment objective",
        "Minimum investments",
        "Exit load, stamp duty and tax",
        "How much expense ratio is charged by Synthetic Mid Cap Fund Direct Growth?",
        "How to Redeem Synthetic Mid Cap Fund Direct Growth?",
        "Understand terms: Expense ratio",
        "Understand terms: Exit load",
    ]
    by_title = {s.title: s.text for s in mid.doc.sections}
    assert by_title["Minimum investments"] == (
        "Min. for 1st investment: ₹222\nMin. for 2nd investment: ₹333\nMin. for SIP: ₹111"
    )
    assert by_title["Exit load, stamp duty and tax"] == (
        "Exit load: Exit load of 9% if redeemed within 9 days.\n"
        "Stamp duty on investment: 0.005% (from July 1st, 2020)\n"
        "Tax implication: Synthetic tax text: returns are taxed at 9%."
    )
    assert by_title["How to Redeem Synthetic Mid Cap Fund Direct Growth?"] == (
        "Go to your holding.\nClick redeem.\nEnter an amount."
    )
    assert by_title["Understand terms: Exit load"] == "A synthetic definition of an exit load."


def test_performance_content_is_dropped_and_listed(mid: ExtractResult):
    assert set(mid.doc.dropped) == {
        "analysis",
        "meta_desc",
        "peerComparison",
        "return_stats",
        "simple_return",
        "sip_return",
        "stats",
        "faq: What kind of returns does Synthetic Mid Cap Fund Direct Growth provide?",
        "glossary: Annualised returns",
    }
    assert mid.doc.dropped == sorted(mid.doc.dropped)
    text = all_text(mid.doc)
    assert "average annual returns" not in text and "Annualised" not in text
    assert "category average" not in text
    assert not any(is_performance_text(t) for t in titles(mid.doc))


def test_tax_text_is_kept_even_though_it_says_returns(mid: ExtractResult):
    assert "returns are taxed at 9%" in all_text(mid.doc)


def test_section_provenance_names_the_layer(mid: ExtractResult):
    prov = mid.doc.provenance
    assert prov["section:Investment objective"] == "next_data:description"
    assert prov["section:How to Redeem Synthetic Mid Cap Fund Direct Growth?"] == "ld+json:FAQPage"
    assert prov["section:Understand terms: Exit load"] == "dom:h2+h5/p"


def test_the_document_is_a_valid_processeddoc(mid: ExtractResult):
    assert ProcessedDoc.model_validate(mid.doc.model_dump(mode="json")) == mid.doc


def test_json_and_page_agree_on_every_comparable_fact(mid: ExtractResult):
    assert set(mid.crosscheck.values()) == {"ok"}
    assert set(mid.crosscheck) == set(mid.doc.facts)


# --- ELSS and lock-in -------------------------------------------------------------------


def test_elss_lock_in_comes_from_json_and_agrees_with_the_header():
    result = run(ELSS, scheme_html(elss_payload(), lock_in_header="ELSS • 3Y Lock-in"))
    assert result.doc.facts["lock_in"] == "3 years"
    assert result.doc.facts["exit_load"] == "Nil"
    assert result.doc.provenance["lock_in"] == "next_data:mfServerSideData.lock_in"
    assert result.crosscheck["lock_in"] == "ok"
    assert result.doc.category == "ELSS"


def test_lock_in_header_is_only_a_fallback():
    payload = elss_payload(lock_in={"years": None, "months": None, "days": None})
    result = run(ELSS, scheme_html(payload, lock_in_header="ELSS • 3Y Lock-in"))
    assert result.doc.facts["lock_in"] == "3 years"
    assert result.doc.provenance["lock_in"].startswith("dom:")


# --- riskometer fallbacks ---------------------------------------------------------------


def test_riskometer_falls_back_to_the_schemes_own_peer_row():
    result = run(MID, scheme_html(scheme_payload(return_stats=[])))
    assert result.doc.facts["riskometer"] == "Very High"
    assert result.doc.provenance["riskometer"].endswith("peer_self_risk")


def test_riskometer_is_never_taken_from_nfo_risk():
    payload = scheme_payload(return_stats=[], peerComparison=[], nfo_risk="Low")
    result = run(MID, scheme_html(payload, display={"risk": "Unrated"}))
    assert "riskometer" not in result.doc.facts


def test_an_unrecognised_json_risk_value_is_ignored():
    payload = scheme_payload(return_stats=[{"risk": "Banana"}], peerComparison=[])
    result = run(MID, scheme_html(payload))
    assert result.doc.facts["riskometer"] == "Very High"
    assert result.doc.provenance["riskometer"].startswith("dom:")


# --- ladder: JSON problems fall through to the DOM --------------------------------------


def test_a_payload_for_the_wrong_page_is_rejected_and_the_dom_is_used():
    result = run(MID, scheme_html(scheme_payload(search_id="some-other-fund")))
    assert result.doc.extractor == "dom"
    assert any("does not match" in note for note in result.notes)
    assert result.doc.facts == EXPECTED_SCHEME_FACTS


def test_a_missing_data_node_falls_back_to_the_dom():
    html = scheme_html().replace("mfServerSideData", "somethingElse")
    result = run(MID, html)
    assert result.doc.extractor == "dom"
    assert any("scheme data not found" in note for note in result.notes)


def test_dom_fills_only_the_facts_json_is_missing():
    payload = scheme_payload(expense_ratio=None, benchmark_name=None, benchmark=None)
    result = run(MID, scheme_html(payload))
    assert result.doc.extractor == "next_data"
    assert result.doc.facts["expense_ratio"] == "9.99%"
    assert result.doc.provenance["expense_ratio"] == "dom:label 'Expense ratio'"
    assert result.doc.provenance["benchmark"] == "dom:label 'Fund benchmark'"
    assert result.doc.provenance["aum"].startswith("next_data:")  # untouched


def test_json_wins_when_json_and_page_disagree_and_the_mismatch_is_reported():
    result = run(MID, scheme_html(display={"expense": "7.77%"}))
    assert result.doc.facts["expense_ratio"] == "9.99%"
    assert result.crosscheck["expense_ratio"].startswith("MISMATCH")
    assert (
        "9.99%" in result.crosscheck["expense_ratio"]
        and "7.77%" in result.crosscheck["expense_ratio"]
    )
    assert result.crosscheck["min_sip"] == "ok"


# --- DOM-only extraction (the fallback) -------------------------------------------------


@pytest.fixture(scope="module")
def mid_dom() -> ExtractResult:
    return run(MID, scheme_html(next_data=False))


def test_dom_only_reproduces_the_same_facts(mid_dom: ExtractResult):
    assert mid_dom.doc.extractor == "dom"
    assert mid_dom.doc.facts == EXPECTED_SCHEME_FACTS
    assert all(
        p.startswith("dom:")
        for k, p in mid_dom.doc.provenance.items()
        if k in EXPECTED_SCHEME_FACTS
    )
    assert mid_dom.doc.provenance["scheme_name"] == "dom:h1"


def test_dom_only_finds_both_managers_across_long_gaps(mid_dom: ExtractResult):
    assert mid_dom.doc.facts["fund_manager"] == "Alice Example, Bob Example"


def test_dom_only_does_not_pick_up_the_amcs_launch_date(mid_dom: ExtractResult):
    assert "launch_date" not in mid_dom.doc.facts
    assert "10 Dec 1999" not in all_text(mid_dom.doc)


def test_dom_only_sections_include_objective_faq_and_glossary(mid_dom: ExtractResult):
    by_title = {s.title: s.text for s in mid_dom.doc.sections}
    assert by_title["Investment objective"].startswith("The scheme seeks synthetic growth")
    assert (
        mid_dom.doc.provenance["section:Investment objective"] == "dom:label 'Investment Objective'"
    )
    assert by_title["Minimum investments"] == "Min. for 1st investment: ₹222\nMin. for SIP: ₹111"
    assert by_title["Exit load, stamp duty and tax"] == (
        "Exit load: Exit load of 9% if redeemed within 9 days."
    )
    assert "Understand terms: Exit load" in by_title
    assert "How to Redeem Synthetic Mid Cap Fund Direct Growth?" in by_title


def test_dom_only_lock_in_comes_from_the_header():
    result = run(
        ELSS, scheme_html(elss_payload(), next_data=False, lock_in_header="ELSS • 3Y Lock-in")
    )
    assert result.doc.facts["lock_in"] == "3 years"


# --- forcing a strategy -----------------------------------------------------------------


def test_strategy_dom_ignores_the_json_even_when_present():
    result = run(MID, scheme_html(), strategy="dom")
    assert result.doc.extractor == "dom"
    assert all(
        p.startswith("dom:") for k, p in result.doc.provenance.items() if k in result.doc.facts
    )
    assert result.doc.facts == EXPECTED_SCHEME_FACTS


def test_strategy_next_data_without_json_fails():
    with pytest.raises(ExtractionError, match="no extraction strategy produced data"):
        run(MID, scheme_html(next_data=False), strategy="next_data")


@pytest.mark.parametrize("strategy", ["playwright", "bogus"])
def test_unsupported_strategies_are_refused(strategy: str):
    with pytest.raises(ExtractionError, match="unsupported strategy"):
        run(MID, scheme_html(), strategy=strategy)


def test_a_page_with_nothing_usable_raises():
    with pytest.raises(ExtractionError, match="no extraction strategy produced data"):
        run(MID, "<html><body><p>Nothing here.</p></body></html>")


def test_scheme_name_falls_back_to_the_display_name():
    html = scheme_html(next_data=False).replace("<h1>", "<h4>").replace("</h1>", "</h4>")
    result = run(MID, html)
    assert result.doc.scheme_name == MID.display_name
    assert result.doc.provenance["scheme_name"] == "source:display_name"


# --- sections: FAQ and glossary details -------------------------------------------------


def test_invalid_ld_json_blocks_are_ignored():
    html = scheme_html().replace(
        "</head>", '<script type="application/ld+json">{not json</script></head>'
    )
    assert titles(run(MID, html).doc) == titles(run(MID, scheme_html()).doc)


def test_faq_in_list_and_graph_forms_and_answer_level_filtering():
    def ld(payload: str) -> str:
        return f'<html><head><script type="application/ld+json">{payload}</script></head></html>'

    item = '{"@type":"Question","name":"Is it open?","acceptedAnswer":{"text":"<p>Yes.</p>"}}'
    bad = (
        '{"@type":"Question","name":"What is the fund size?",'
        '"acceptedAnswer":{"text":"<p>It has strong performance.</p>"}}'
    )
    empty = '{"@type":"Question","name":"Empty?","acceptedAnswer":{"text":""}}'
    faq = f'{{"@type":"FAQPage","mainEntity":[{item},{bad},{empty},"junk"]}}'
    for wrapped in (f"[{faq}]", f'{{"@graph":[{faq}]}}', faq):
        sections, dropped = extract.faq_sections(PageDoc(ld(wrapped)))
        assert [s.title for s, _ in sections] == ["Is it open?"]
        assert dropped == ["faq: What is the fund size?"]  # the answer mentions performance


def test_glossary_dedupes_ignores_other_headings_and_orphan_terms():
    html = """<body>
    <h2>Understand terms</h2>
    <div><h5>Exit load</h5><p>A fee.</p></div>
    <div><h5>Exit load</h5><p>A fee, repeated.</p></div>
    <div><h5>No definition here</h5></div>
    <div><h5>Alpha ratio</h5><p>Excess performance.</p></div>
    <h2>Something else</h2>
    <div><h5>Ignored term</h5><p>Not under the glossary heading.</p></div>
    </body>"""
    sections, dropped = extract.glossary_sections(PageDoc(html))
    assert [(s.title, s.text) for s, _ in sections] == [("Understand terms: Exit load", "A fee.")]
    assert dropped == ["glossary: Alpha ratio"]


def test_duplicate_section_titles_are_skipped_with_a_note():
    faq = [("Same question?", "<p>One.</p>"), ("Same question?", "<p>Two.</p>")]
    result = run(MID, scheme_html(faq=faq))
    assert titles(result.doc).count("Same question?") == 1
    assert any("duplicate section title" in note for note in result.notes)


# --- manager cards ----------------------------------------------------------------------


def test_dom_fund_managers_requires_matching_initials_and_present():
    lines = [
        "AE",
        "Alice Example",
        "Jun 2023",
        "- Present",
        "ZZ",
        "Bob Example",
        "Jun 2023",
        "- Present",  # initials do not match the name
        "CE",
        "Carol Example",
        "Jun 2023",
        "- Jan 2025",  # tenure has ended
        "AE",
        "Alice Example",
        "Jun 2023",
        "- Present",  # duplicate
        "DE",
        "Dan Example",
        "June 2023",
        "- Present",  # not a "Mon YYYY" date
        "EE",
        "Eve Example",
        "Feb 2026",
        "- present",
    ]
    assert extract.dom_fund_managers(lines) == ["Alice Example", "Eve Example"]
    assert extract.dom_fund_managers([]) == []


# --- AMC page ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def amc() -> ExtractResult:
    return run(AMC, amc_html())


def test_amc_facts_and_name(amc: ExtractResult):
    assert amc.doc.facts == EXPECTED_AMC_FACTS
    assert amc.doc.scheme_name == "Synthetic Mutual Fund"
    assert amc.doc.page_type == "amc" and amc.doc.category == ""
    assert amc.doc.extractor == "next_data"
    assert (
        amc.doc.provenance["scheme_name"] == "next_data:amcMainPageData[key_information].fund_house"
    )


def test_amc_json_and_page_agree_except_address_which_the_page_does_not_show(amc: ExtractResult):
    checks = dict(amc.crosscheck)
    assert checks.pop("address") == "no-dom"
    assert set(checks.values()) == {"ok"}


def test_amc_sections_keep_key_information_and_narrative_without_performance(amc: ExtractResult):
    assert titles(amc.doc) == ["Key information", "Synthetic Mutual Fund", "How to invest?"]
    by_title = {s.title: s.text for s in amc.doc.sections}
    assert "Total AUM (as of end of last quarter): ₹1,23,456.79 Cr" in by_title["Key information"]
    assert "Name of trustees: Mr. A (Chairman), Ms. B (Director)" in by_title["Key information"]
    assert by_title["Synthetic Mutual Fund"] == "A synthetic introduction."
    assert by_title["How to invest?"] == "Step one.\nStep two."


def test_amc_drops_the_returns_listing_and_never_uses_navigation(amc: ExtractResult):
    assert "amc_scheme_listing" in amc.doc.dropped
    assert any(d.startswith("paragraph in 'Synthetic Mutual Fund'") for d in amc.doc.dropped)
    text = all_text(amc.doc)
    assert "Other AMC" not in text and "Fund X" not in text and "delivered high returns" not in text


def test_the_amc_item_is_found_by_content_not_position():
    result = run(AMC, amc_html(list(reversed(amc_items()))))
    assert result.doc.facts == EXPECTED_AMC_FACTS


def test_amc_dom_only_gives_facts_and_a_rebuilt_key_information_section():
    result = run(AMC, amc_html(next_data=False))
    assert result.doc.extractor == "dom"
    expected = {k: v for k, v in EXPECTED_AMC_FACTS.items() if k != "address"}
    assert result.doc.facts == expected
    assert titles(result.doc) == ["Key information"]
    assert "Sponsor name: Sponsor One Ltd., Sponsor Two Ltd." in result.doc.sections[0].text
    assert result.doc.provenance["section:Key information"] == "dom:facts"


def test_an_amc_payload_for_the_wrong_page_is_rejected():
    items = amc_items()
    items[1]["search_id"] = "some-other-amc"
    result = run(AMC, amc_html(items))
    assert result.doc.extractor == "dom"
    assert any("does not match" in note for note in result.notes)

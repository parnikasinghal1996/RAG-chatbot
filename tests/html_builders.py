"""SYNTHETIC page builders for Phase 1 tests.

Every value here is fake (9.99%, ₹111, "Alice Example", ...) and must never be mistaken for real
fund data. The shapes mirror the live Groww pages as found in discovery (docs/source_schema.md),
including the traps: stale ``fund_manager`` and ``nfo_risk`` fields, an About paragraph that
quotes the AMC's AUM, returns-bearing nodes, a returns FAQ item and a returns glossary block.
"""

from __future__ import annotations

import json
from html import escape

SYNTHETIC_NOTE = "SYNTHETIC test fixture: fake values, not real fund data."
MID_CAP_SLUG = "hdfc-mid-cap-fund-direct-growth"
ELSS_SLUG = "hdfc-elss-tax-saver-fund-direct-plan-growth"
AMC_SLUG = "hdfc-mutual-funds"

DEFAULT_FAQ: list[tuple[str, str]] = [
    (
        "How much expense ratio is charged by Synthetic Mid Cap Fund Direct Growth?",
        "<p>The term <a href=https://example.test/p/expense-ratio/ class=x> Expense Ratio </a>"
        "for this fund is 9.99% as of 01 Jan 2000.</p>",
    ),
    (
        "What kind of returns does Synthetic Mid Cap Fund Direct Growth provide?",
        "<p>The average annual returns provided by this fund is 9.99% since its inception.</p>",
    ),
    (
        "How to Redeem Synthetic Mid Cap Fund Direct Growth?",
        "<p>Go to your holding.</p><ol><li>Click redeem.</li><li>Enter an amount.</li></ol>",
    ),
]


def scheme_payload(**overrides) -> dict:
    """A fake ``mfServerSideData`` node. Keyword overrides replace top-level keys."""
    payload = {
        "scheme_name": "Synthetic Mid Cap Fund Direct Growth",
        "search_id": MID_CAP_SLUG,
        "category": "Equity",
        "sub_category": "Mid Cap",
        "expense_ratio": "9.99",
        "base_expense_ratio": "8.88",
        "exit_load": "Exit load of 9% if redeemed within 9 days.\r\n",
        "historic_exit_loads": [{"note": "Historic exit load note.", "as_on_date": "2000-01-01"}],
        "min_sip_investment": 111,
        "min_investment_amount": 222,
        "mini_additional_investment": 333,
        "lock_in": {"years": None, "months": None, "days": None},
        "nfo_risk": "Low",  # TRAP: launch-time label; the page shows "Very High Risk"
        "return_stats": [{"risk": "Very High", "return1y": 1.23, "sharpe_ratio": 0.5}],
        "benchmark": "SYN 150 TRI",
        "benchmark_name": "Synthetic 150 Total Return Index",
        "fund_manager": "Stale Manager",  # TRAP: not what the page displays
        "fund_manager_details": [{"person_name": "Alice Example"}, {"person_name": "Bob Example"}],
        "aum": 1234567.891,
        "launch_date": "01-Jan-2000",  # TRAP: contradicts the page's own About text
        "stamp_duty": "0.005% (from July 1st, 2020)",
        "description": "The scheme seeks synthetic growth by investing in synthetic companies.",
        "category_info": {"tax_impact": "Synthetic tax text: returns are taxed at 9%."},
        "meta_desc": "Synthetic fund with a three year return of 9.9.",
        "analysis": [{"analysis_desc": "returns higher than category average"}],
        "stats": [{"type": "FUND_RETURN", "stat_1y": 1.0}],
        "sip_return": {"return1y": 1.0},
        "simple_return": {"return1y": 1.0},
        "peerComparison": [{"search_id": MID_CAP_SLUG, "risk": "Very High", "return1y": 1.0}],
    }
    payload.update(overrides)
    return payload


def elss_payload(**overrides) -> dict:
    return scheme_payload(
        **{
            "scheme_name": "Synthetic ELSS Fund Direct Growth",
            "search_id": ELSS_SLUG,
            "sub_category": "ELSS",
            "lock_in": {"years": 3, "months": 0, "days": 0},
            "exit_load": "Nil",
            "peerComparison": [],
            **overrides,
        }
    )


def amc_items(**key_info_overrides) -> list:
    """A fake ``amcMainPageData`` list: navigation item, the HDFC item, a returns listing."""
    key_info = {
        "fund_house": "Synthetic Mutual Fund",
        "asset_management_company": "Synthetic Mutual Fund",
        "amc_incorporation_date": "2000-01-02T00:00",
        "sponsor_name": ["Sponsor One Ltd.", "Sponsor Two Ltd."],
        "trustee_organisation": "Synthetic Trustee Co",
        "name_of_trustee": ["Mr. A (Chairman)", "Ms. B (Director)"],
        "md": "Mr. Managing Example",
        "ceo": "Chief Example(Chief Executive Officer)",
        "cio": "Head - Equities: C Example",
        "compliance_officer": "Ms. Compliance Example",
        "investor_service_officer": "Mr. Service Example",
        "total_aum": "123456.789",
        "address": "1 Synthetic Street, Example City",
        "email": None,
        "phone": None,
    }
    key_info.update(key_info_overrides)
    return [
        {"amcs": [{"name": "Other AMC", "deep_link": "amc/other"}], "content_list": []},
        {
            "search_id": AMC_SLUG,
            "key_information": key_info,
            "contentList": [
                {
                    "title": "Synthetic Mutual Fund",
                    "content": "<p>A synthetic introduction.</p><p>It delivered high returns.</p>",
                },
                {
                    "title": "How to invest?",
                    "content": "<ul><li>Step one.</li><li>Step two.</li></ul>",
                },
            ],
        },
        {
            "total_results": 3,
            "average_return3y": None,
            "content": [{"fund_name": "Fund X", "return3y": 1.0, "return1y": 2.0}],
        },
    ]


def _manager_cards(names: list[str]) -> str:
    out = []
    for name in names:
        initials = "".join(word[0] for word in name.split()[:2]).upper()
        out.append(
            f"<div><span>{initials}</span><span>{escape(name)}</span>"
            "<span>Jun 2023</span><span>- Present</span></div>"
        )
        # A long "also manages" list between cards: a fixed look-ahead window would miss the next.
        out.append(
            "<ul>"
            + "".join(f"<li>Synthetic Fund {i} Direct Growth</li>" for i in range(50))
            + "</ul>"
        )
    return "".join(out)


def _ld_json(obj: dict) -> str:
    return f'<script type="application/ld+json">{json.dumps(obj)}</script>'


def _faq_ld(items: list[tuple[str, str]]) -> str:
    entities = [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
        for q, a in items
    ]
    return _ld_json({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": entities})


def _next_data(page_props: dict) -> str:
    return (
        '<script id="__NEXT_DATA__" type="application/json">'
        + json.dumps({"props": {"pageProps": page_props}, "page": "/x"})
        + "</script>"
    )


def scheme_html(
    payload: dict | None = None,
    *,
    next_data: bool = True,
    faq: list[tuple[str, str]] | None = None,
    display: dict | None = None,
    lock_in_header: str | None = None,
) -> str:
    """A fake scheme page. ``display`` overrides what the rendered DOM shows (not the JSON)."""
    payload = payload if payload is not None else scheme_payload()
    show = {
        "name": payload.get("scheme_name", "Synthetic Fund"),
        "risk": "Very High",
        "expense": "9.99%",
        "sip": "₹111",
        "first": "₹222",
        "second": "₹333",
        "aum": "₹12,34,567.89 Cr",
        "benchmark": "Synthetic 150 Total Return Index",
        "exit_load": "Exit load of 9% if redeemed within 9 days.",
        "objective": "The scheme seeks synthetic growth by investing in synthetic companies.",
        "managers": ["Alice Example", "Bob Example"],
    }
    show.update(display or {})
    header_extra = f"<div>{escape(lock_in_header)}</div>" if lock_in_header else ""
    faq_items = DEFAULT_FAQ if faq is None else faq
    scripts = (
        _ld_json({"@context": "https://schema.org", "@type": "WebPage", "name": show["name"]})
        + _faq_ld(faq_items)
        + (_next_data({"mfServerSideData": payload}) if next_data else "")
    )
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{escape(show["name"])} - NAV</title>{scripts}</head>
<body>
<!-- {SYNTHETIC_NOTE} -->
<header><a href="https://groww.in/stocks">Stocks</a>
<a href="https://groww.in/mutual-funds/some-other-fund">Another fund</a></header>
<h1>{escape(show["name"])}</h1>
<div><div>Equity</div><div>Mid Cap</div><div>{escape(show["risk"])} Risk</div>{header_extra}</div>
<div><div>NAV: 01 Jan '00</div><div>₹111.11</div></div>
<div><div>Min. for SIP</div><div>{show["sip"]}</div></div>
<div><div>Fund size (AUM)</div><div>{show["aum"]}</div></div>
<div><div>Expense ratio</div><div>{show["expense"]}</div></div>
<h2>Minimum investments</h2>
<div><div>Min. for 1st investment</div><div>{show["first"]}</div></div>
<div><div>Min. for 2nd investment</div><div>{show["second"]}</div></div>
<div><div>Min. for SIP</div><div>{show["sip"]}</div></div>
<h2>Fund management</h2>{_manager_cards(show["managers"])}
<h2>About</h2>
<p>This scheme was made available to investors on 10 Dec 1999. The fund currently has an Asset
Under Management(AUM) of ₹9,99,999 Cr and rated Very High risk.</p>
<h3>Investment Objective</h3><p>{escape(show["objective"])}</p>
<div>Fund benchmark</div><div>{escape(show["benchmark"])}</div>
<div>Scheme Information Document(SID)</div>
<div>Fund house</div><div>Synthetic Mutual Fund</div>
<div>Launch Date</div><div>10 Dec 1999</div>
<div><h2>Understand terms</h2><div><div><h5>Annualised returns</h5>
<p>Average of the yearly returns of a fund over a given period.</p></div></div></div>
<div><div><h2>Understand terms</h2><button>close</button></div><div>
<div><h5>Expense ratio</h5><p>A synthetic definition of an expense ratio.</p></div>
<div><h5>Exit load</h5><p>A synthetic definition of an exit load.</p></div></div></div>
<h2>Exit load, stamp duty and tax</h2>
<div>Exit load</div><div>{escape(show["exit_load"])}</div>
<div>Stamp duty on investment:</div><div>0.005% (from July 1st, 2020)</div>
</body></html>
"""


def amc_html(items: list | None = None, *, next_data: bool = True) -> str:
    """A fake AMC page. The DOM prints the AUM without a space, like the real header."""
    items = items if items is not None else amc_items()
    scripts = _ld_json({"@type": "WebPage", "name": "Synthetic Mutual Fund"})
    if next_data:
        scripts += _next_data({"amcMainPageData": items})
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Synthetic Mutual Fund</title>{scripts}</head>
<body>
<!-- {SYNTHETIC_NOTE} -->
<h1>Synthetic Mutual Fund</h1>
<div><div>AUM</div><div>₹1,23,456.79Cr</div></div>
<h2>Key information about Synthetic Mutual Fund</h2>
<div>Mutual fund name</div><div>Synthetic Mutual Fund</div>
<div>AMC Incorporation Date</div><div>02 Jan 2000</div>
<div>Sponsor name</div><div>Sponsor One Ltd.</div><div>Sponsor Two Ltd.</div>
<div>Trustee organisation</div><div>Synthetic Trustee Co</div>
<div>Name of trustees</div><div>Mr. A (Chairman)</div>
<div>CIO</div><div>Head - Equities: C Example</div>
<div>MD</div><div>Mr. Managing Example</div>
<div>CEO</div><div>Chief Example(Chief Executive Officer)</div>
<div>Compliance Officer</div><div>Ms. Compliance Example</div>
<div>Investor Service Officer</div><div>Mr. Service Example</div>
<div>Total AUM (as of end of last quarter)</div><div>₹1,23,456.79Cr</div>
</body></html>
"""

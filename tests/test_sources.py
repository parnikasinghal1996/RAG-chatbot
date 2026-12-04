"""Phase 1: the five-page allowlist and the gate every fetch goes through."""

from __future__ import annotations

import pytest

from common.errors import SourceNotAllowed
from ingest.sources import SOURCES, assert_allowed, get_source, source_for_url

# The five URLs from the PRD. A change to the allowlist must be a deliberate edit here too.
EXPECTED = {
    "hdfc-amc": "https://groww.in/mutual-funds/amc/hdfc-mutual-funds",
    "hdfc-large-cap": "https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth",
    "hdfc-flexi-cap": "https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth",
    "hdfc-elss": "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
    "hdfc-mid-cap": "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
}


def test_exactly_the_five_prd_sources():
    assert {sid: source.url for sid, source in SOURCES.items()} == EXPECTED
    assert [s.id for s in SOURCES.values() if s.page_type == "amc"] == ["hdfc-amc"]
    assert sum(s.page_type == "scheme" for s in SOURCES.values()) == 4


@pytest.mark.parametrize("source_id", list(EXPECTED))
def test_each_url_is_allowed_with_or_without_one_trailing_slash(source_id: str):
    url = EXPECTED[source_id]
    assert assert_allowed(url).id == source_id
    assert assert_allowed(url + "/").id == source_id
    assert source_for_url(url) is SOURCES[source_id]


def test_host_is_case_insensitive_but_path_is_exact():
    assert assert_allowed("https://GROWW.IN/mutual-funds/hdfc-mid-cap-fund-direct-growth")
    with pytest.raises(SourceNotAllowed):
        assert_allowed("https://groww.in/mutual-funds/HDFC-Mid-Cap-Fund-Direct-Growth")


@pytest.mark.parametrize(
    "url",
    [
        "https://groww.in/mutual-funds/hdfc-top-100-fund-direct-growth",  # another Groww page
        "https://groww.in/mutual-funds/amc/hdfc-mutual-fund",  # near miss
        "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth/extra",
        "https://groww.in/",
        "https://groww.in/robots.txt",
        "https://example.com/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "https://groww.in.evil.test/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "https://evil.test/https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "http://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "ftp://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth?utm_source=x",
        "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth#section",
        "https://groww.in:443/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "https://user@groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth//",
        "//groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        "",
        "not a url",
        "https://",
    ],
)
def test_everything_else_is_rejected(url: str):
    with pytest.raises(SourceNotAllowed):
        assert_allowed(url)


def test_get_source_rejects_unknown_ids():
    assert get_source("hdfc-elss").category == "ELSS"
    with pytest.raises(SourceNotAllowed, match="unknown source id"):
        get_source("hdfc-small-cap")


def test_sources_are_immutable():
    with pytest.raises(AttributeError):
        SOURCES["hdfc-amc"].url = "https://example.com"  # type: ignore[misc]

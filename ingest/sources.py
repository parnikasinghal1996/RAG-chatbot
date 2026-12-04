"""Phase 1: the five-page allowlist. Nothing outside this list may ever be fetched.

The list is hard-coded on purpose. ``assert_allowed`` is the single gate every fetch goes
through, including each redirect hop, so link-following is impossible by construction.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from common.errors import SourceNotAllowed
from common.models import PageType

HOST = "groww.in"
ROBOTS_URL = f"https://{HOST}/robots.txt"


@dataclass(frozen=True)
class Source:
    id: str
    url: str
    page_type: PageType
    display_name: str
    category: str


_SOURCE_LIST: tuple[Source, ...] = (
    Source(
        id="hdfc-amc",
        url="https://groww.in/mutual-funds/amc/hdfc-mutual-funds",
        page_type="amc",
        display_name="HDFC Mutual Fund",
        category="",
    ),
    Source(
        id="hdfc-large-cap",
        url="https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth",
        page_type="scheme",
        display_name="HDFC Large Cap Fund Direct Growth",
        category="Large Cap",
    ),
    Source(
        id="hdfc-flexi-cap",
        url="https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth",
        page_type="scheme",
        display_name="HDFC Flexi Cap Direct Plan Growth",
        category="Flexi Cap",
    ),
    Source(
        id="hdfc-elss",
        url="https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
        page_type="scheme",
        display_name="HDFC ELSS Tax Saver Fund Direct Plan Growth",
        category="ELSS",
    ),
    Source(
        id="hdfc-mid-cap",
        url="https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        page_type="scheme",
        display_name="HDFC Mid Cap Fund Direct Growth",
        category="Mid Cap",
    ),
)

SOURCES: dict[str, Source] = {source.id: source for source in _SOURCE_LIST}


def get_source(source_id: str) -> Source:
    try:
        return SOURCES[source_id]
    except KeyError:
        raise SourceNotAllowed(
            f"unknown source id {source_id!r}; allowed: {', '.join(SOURCES)}"
        ) from None


def _canonical(url: str) -> tuple[str, str] | None:
    """(host, path) for a plain https URL, else None. Query, fragment, userinfo, port: rejected."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or parts.query or parts.fragment or port is not None:
        return None
    if parts.username is not None or parts.password is not None or not parts.hostname:
        return None
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path  # one trailing slash
    return parts.hostname.lower(), path


def source_for_url(url: str) -> Source:
    """Return the Source whose URL matches exactly (https, one trailing slash ignored)."""
    canonical = _canonical(url)
    if canonical is not None:
        for source in _SOURCE_LIST:
            if canonical == _canonical(source.url):
                return source
    raise SourceNotAllowed(f"URL is not one of the {len(_SOURCE_LIST)} allowlisted pages: {url!r}")


def assert_allowed(url: str) -> Source:
    """Raise ``SourceNotAllowed`` unless ``url`` is exactly one of the allowlisted pages."""
    return source_for_url(url)

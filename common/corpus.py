"""Phase 5: what the app needs to cite each page: its title, URL and the date it was loaded.

Read from ``data/processed`` (the output of Phase 1). Every document must be one of the five
allowlisted pages with exactly the allowlisted URL, so an answer can never cite anything else,
whatever a file on disk says.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from common.errors import CorpusError, SourceNotAllowed
from common.models import ProcessedDoc
from config.settings import get_settings
from ingest.sources import SOURCES, assert_allowed


@dataclass(frozen=True)
class CorpusInfo:
    source_id: str
    title: str  # the page's name, as shown on the "Source" link
    url: str  # always one of the five allowlisted URLs
    scraped_at: date  # shown as "Last updated from sources"
    page_type: str  # "scheme" or "amc"
    factsheet_url: str | None = None  # a factsheet link found on the page itself, if any


def _read(path: Path) -> CorpusInfo:
    try:
        doc = ProcessedDoc.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError, ValueError) as exc:
        raise CorpusError(f"{path.name} is unreadable or invalid ({type(exc).__name__})") from exc
    if doc.source_id != path.stem:
        raise CorpusError(f"{path.name} holds source {doc.source_id!r}, not {path.stem!r}")
    try:
        allowed = assert_allowed(doc.source_url)
    except SourceNotAllowed as exc:
        raise CorpusError(f"{path.name} names a URL outside the allowlist") from exc
    if allowed.id != doc.source_id:
        raise CorpusError(f"{path.name} names the URL of {allowed.id!r}, not its own page")
    return CorpusInfo(
        source_id=doc.source_id,
        title=doc.scheme_name,
        url=allowed.url,
        scraped_at=doc.scraped_at,
        page_type=doc.page_type,
        factsheet_url=doc.factsheet_url,
    )


def load_corpus_info(processed_dir: Path | None = None) -> dict[str, CorpusInfo]:
    """``source_id -> CorpusInfo`` for all five pages. Raises ``CorpusError`` if any is missing."""
    folder = processed_dir or get_settings().processed_dir
    found = {
        path.stem: _read(path) for path in sorted(folder.glob("*.json")) if path.stem in SOURCES
    }
    missing = [source_id for source_id in SOURCES if source_id not in found]
    if missing:
        raise CorpusError(
            f"no processed document for {', '.join(missing)} in {folder}; run `make load`"
        )
    return {source_id: found[source_id] for source_id in SOURCES}

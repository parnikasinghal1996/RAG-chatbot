"""SYNTHETIC processed documents (the shape Phase 1 writes) for Phase 2 tests.

Built by running the real extractor over the Phase 1 synthetic pages, so they stay consistent
with it. Every value is fake; none is real fund data.
"""

from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path

from common.models import ProcessedDoc
from ingest.extract import extract_doc
from ingest.load import write_doc
from ingest.sources import SOURCES
from tests.html_builders import amc_html, elss_payload, scheme_html

WHEN = date(2026, 12, 4)

# fixture file name -> source id
FIXTURE_FILES = {
    "processed_mid_cap.json": "hdfc-mid-cap",
    "processed_elss.json": "hdfc-elss",
    "processed_amc.json": "hdfc-amc",
}


def fixture_docs() -> dict[str, ProcessedDoc]:
    """source id -> synthetic processed document."""
    pages = {
        "hdfc-mid-cap": scheme_html(),
        "hdfc-elss": scheme_html(
            elss_payload(), lock_in_header="ELSS • 3Y Lock-in", display={"exit_load": "Nil"}
        ),
        "hdfc-amc": amc_html(),
    }
    return {
        source_id: extract_doc(SOURCES[source_id], html, scraped_at=WHEN).doc
        for source_id, html in pages.items()
    }


def doc_json(doc: ProcessedDoc) -> str:
    """The exact text Phase 1 would write for ``doc``."""
    with tempfile.TemporaryDirectory() as directory:
        return write_doc(doc, Path(directory)).read_text(encoding="utf-8")

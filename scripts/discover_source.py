"""Phase 1 discovery: what do the five pages contain, and what does the extractor make of them?

    python scripts/discover_source.py --all                 # fetch, save snapshots, analyse
    python scripts/discover_source.py --all --offline       # analyse data/raw, no network
    python scripts/discover_source.py hdfc-elss --from-file saved.html
    python scripts/discover_source.py --all --offline --no-write

Prints a Markdown report and splices it into docs/source_schema.md between the AUTO-GENERATED
markers. Everything outside the markers (the written findings and decisions) is preserved.
Re-run this whenever the extractor stops matching the pages.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.errors import ExtractionError  # noqa: E402
from config.settings import PROJECT_ROOT  # noqa: E402
from ingest.denylist import DENIED_JSON_NODES, denied_nodes_present  # noqa: E402
from ingest.extract import (  # noqa: E402
    PageDoc,
    amc_payload,
    extract_doc,
    extract_next_data,
    scheme_payload,
)
from ingest.fetch import FetchResult, fetch_all, load_raw, save_raw  # noqa: E402
from ingest.load import diagnose_response  # noqa: E402
from ingest.sources import SOURCES, Source, get_source  # noqa: E402

DOC_PATH = PROJECT_ROOT / "docs" / "source_schema.md"
BEGIN = "<!-- BEGIN AUTO-GENERATED DISCOVERY (scripts/discover_source.py) -->"
END = "<!-- END AUTO-GENERATED DISCOVERY -->"

# Key-name patterns used to propose where each fact might live in the page JSON.
FACT_KEY_PATTERNS: dict[str, re.Pattern[str]] = {
    "expense_ratio": re.compile(r"expense|^ter$", re.I),
    "exit_load": re.compile(r"exit_?load", re.I),
    "min_sip": re.compile(r"sip", re.I),
    "min_lumpsum": re.compile(r"min.*invest", re.I),
    "lock_in": re.compile(r"lock", re.I),
    "riskometer": re.compile(r"risk", re.I),
    "benchmark": re.compile(r"bench", re.I),
    "fund_manager": re.compile(r"manager", re.I),
    "aum": re.compile(r"aum|fund_size", re.I),
    "launch_date": re.compile(r"launch|inception|incorporation", re.I),
}
MAX_CANDIDATES = 8


def describe(value: object) -> str:
    if isinstance(value, dict):
        return f"{{{len(value)} keys}}"
    if isinstance(value, list):
        return f"[{len(value)} items]"
    if isinstance(value, str):
        return repr(value[:40] + ("..." if len(value) > 40 else ""))
    return repr(value)


def key_tree(node: object, max_depth: int = 2, depth: int = 0, prefix: str = "") -> list[str]:
    lines: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            lines.append(f"{prefix}{key}: {describe(value)}")
            if depth + 1 < max_depth and isinstance(value, dict | list):
                lines.extend(key_tree(value, max_depth, depth + 1, prefix + "  "))
    elif isinstance(node, list) and node:
        lines.extend(key_tree(node[0], max_depth, depth, prefix + "[0]."))
    return lines


def find_candidates(
    node: object, pattern: re.Pattern[str], path: str = "", depth: int = 0
) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if depth > 5:
        return found
    if isinstance(node, dict):
        for key, value in node.items():
            where = f"{path}.{key}" if path else key
            if pattern.search(key):
                found.append((where, describe(value)))
            found.extend(find_candidates(value, pattern, where, depth + 1))
    elif isinstance(node, list) and node:
        found.extend(find_candidates(node[0], pattern, f"{path}[0]", depth + 1))
    return found


def analyze(source: Source, html: str, *, status: int = 200, origin: str = "") -> dict:
    """Facts about one page: structure, candidate fact locations, and the extractor's result."""
    page = PageDoc(html)
    info: dict = {
        "source": source,
        "origin": origin,
        "chars": len(html),
        "diagnosis": diagnose_response(
            FetchResult(
                status=status, final_url=source.url, html=html, fetched_at=datetime.now(UTC)
            )
        ),
        "has_next_data": False,
        "payload_path": None,
        "payload": None,
        "headings": [
            f"h{h.name[1]}: {h.get_text(' ', strip=True)[:70]}"
            for h in page.soup.find_all(["h1", "h2", "h3"])
        ][:30],
        "extraction": None,
        "error": None,
    }
    try:
        next_data = extract_next_data(page)
        info["has_next_data"] = next_data is not None
        if next_data is not None:
            if source.page_type == "scheme":
                info["payload"] = scheme_payload(next_data, source)
                info["payload_path"] = "props.pageProps.mfServerSideData"
            else:
                info["payload"] = amc_payload(next_data, source)
                info["payload_path"] = (
                    "props.pageProps.amcMainPageData[<item with key_information>]"
                )
    except ExtractionError as exc:
        info["error"] = str(exc)
    try:
        info["extraction"] = extract_doc(source, html, scraped_at=datetime.now(UTC).date())
    except ExtractionError as exc:
        info["error"] = (info["error"] + "; " if info["error"] else "") + str(exc)
    return info


def render_markdown(analyses: list[dict]) -> str:
    out: list[str] = ["## Discovery output (auto-generated)", ""]
    out.append(
        "Generated by `scripts/discover_source.py`. Do not edit between the markers; "
        "re-run the script instead."
    )
    out.append("")
    representative = next((a for a in analyses if a["payload"] is not None), None)
    for info in analyses:
        source: Source = info["source"]
        out.append(f"### {source.id}: {source.display_name}")
        out.append("")
        out.append(f"- URL: {source.url}")
        out.append(f"- Input: {info['origin'] or 'unknown'}; {info['chars']:,} characters")
        out.append(f"- Response diagnosis: {info['diagnosis'] or 'looks like a normal page'}")
        out.append(f"- `__NEXT_DATA__` present: {'yes' if info['has_next_data'] else 'no'}")
        out.append(f"- Payload node: `{info['payload_path'] or 'not found'}`")
        if info["error"]:
            out.append(f"- Extraction error: {info['error']}")
        result = info["extraction"]
        if result is not None:
            doc = result.doc
            out += [
                "",
                f"Extractor `{doc.extractor}`, scheme name {doc.scheme_name!r}, "
                f"{len(doc.sections)} sections.",
                "",
            ]
            out += ["| fact | value | where it came from | JSON vs page |", "|---|---|---|---|"]
            for key in sorted(doc.facts):
                check = result.crosscheck.get(key, "")
                out.append(
                    f"| {key} | {doc.facts[key]} | {doc.provenance.get(key, '')} | {check} |"
                )
            out += [
                "",
                "Dropped (performance or comparison content): "
                + (", ".join(f"`{d}`" for d in doc.dropped) or "nothing"),
                "",
            ]
        payload = info["payload"]
        if payload is not None:
            present = denied_nodes_present(payload) if info["source"].page_type == "scheme" else []
            if present:
                reasons = "; ".join(f"`{k}` ({DENIED_JSON_NODES[k]})" for k in present)
                out += [f"Denylisted JSON nodes present: {reasons}", ""]
            out += ["Candidate JSON locations by fact (key-name search; first list item only):", ""]
            out += ["| fact | candidates |", "|---|---|"]
            for fact, pattern in FACT_KEY_PATTERNS.items():
                hits = find_candidates(payload, pattern)[:MAX_CANDIDATES]
                cell = "<br>".join(f"`{p}` = {s}" for p, s in hits) or "none"
                out.append(f"| {fact} | {cell} |")
            out.append("")
        out += ["Headings in the rendered page (h1 to h3, first 30):", ""]
        out += [f"- {h}" for h in info["headings"]] or ["- none"]
        out.append("")

    if representative is not None:
        rep_source: Source = representative["source"]
        out += [f"### Key structure of the payload (depth 2), from {rep_source.id}", "", "```"]
        out += key_tree(representative["payload"], max_depth=2)
        out += ["```", ""]
        same_type = [
            a
            for a in analyses
            if a is not representative
            and a["payload"] is not None
            and a["source"].page_type == rep_source.page_type
        ]
        if same_type:
            out += [f"### Key differences against {rep_source.id}", ""]
            rep_keys = set(representative["payload"])
            for info in same_type:
                keys = set(info["payload"])
                added, missing = sorted(keys - rep_keys), sorted(rep_keys - keys)
                name = info["source"].id
                out.append(
                    f"- {name}: extra keys {added or 'none'}; missing keys {missing or 'none'}"
                )
            out.append("")
    return "\n".join(out).rstrip() + "\n"


STUB = """# Source schema: the five Groww pages

Written by Phase 1 discovery. The first part is hand-written findings and decisions; the block
between the markers at the end is regenerated by `scripts/discover_source.py`.

"""


def splice(existing: str | None, auto: str) -> str:
    """Replace the auto-generated block (or append one). Text outside the markers is kept."""
    block = f"{BEGIN}\n{auto.rstrip()}\n{END}\n"
    if existing is None:
        return STUB + block
    if BEGIN in existing and END in existing:
        head, rest = existing.split(BEGIN, 1)
        tail = rest.split(END, 1)[1]
        return head + block + tail.lstrip("\n")
    return existing.rstrip() + "\n\n" + block


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source_id", nargs="?", help="one source id (see ingest/sources.py)")
    parser.add_argument("--all", action="store_true", help="analyse all five sources")
    parser.add_argument("--from-file", type=Path, help="analyse a saved HTML file (one source)")
    parser.add_argument("--offline", action="store_true", help="use data/raw snapshots, no network")
    parser.add_argument("--no-write", action="store_true", help="print only; do not edit the doc")
    args = parser.parse_args(argv)
    if bool(args.source_id) == bool(args.all):
        parser.error("give a source id or --all (not both)")
    if args.from_file and not args.source_id:
        parser.error("--from-file needs a source id")

    sources = list(SOURCES.values()) if args.all else [get_source(args.source_id)]
    analyses: list[dict] = []
    if args.from_file:
        html = args.from_file.read_text(encoding="utf-8")
        analyses.append(analyze(sources[0], html, origin=f"file {args.from_file}"))
    elif args.offline:
        for source in sources:
            snapshot = load_raw(source.id)
            origin = f"snapshot {snapshot.origin}, captured {snapshot.captured_on}"
            analyses.append(analyze(source, snapshot.html, origin=origin))
    else:
        for source, result in fetch_all(sources):
            save_raw(source, result)
            analyses.append(
                analyze(source, result.html, status=result.status, origin="fetched just now")
            )

    markdown = render_markdown(analyses)
    print(markdown)
    if not args.no_write:
        existing = DOC_PATH.read_text(encoding="utf-8") if DOC_PATH.is_file() else None
        DOC_PATH.parent.mkdir(parents=True, exist_ok=True)
        DOC_PATH.write_text(splice(existing, markdown), encoding="utf-8")
        shown = (
            DOC_PATH.relative_to(PROJECT_ROOT)
            if DOC_PATH.is_relative_to(PROJECT_ROOT)
            else DOC_PATH
        )
        print(f"updated {shown}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

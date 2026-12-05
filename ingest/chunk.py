"""Phase 2: turn processed documents into small, scheme-labelled chunks (ARCHITECTURE 5.2).

    python -m ingest.chunk            # data/processed -> data/chunks.jsonl and a report
    python -m ingest.chunk --check    # recompute in memory; exit 1 if the files are stale

Two kinds of chunk:
- ``fact``: one short sentence per fact ("<scheme> | Expense ratio: 0.73%. Also called: ...").
  They match short factual questions precisely.
- ``section``: narrative sections packed into chunks of at most ``TARGET_MAX`` tokens.

Every chunk starts with ``"<scheme name> | <label or section title>: "``. The four scheme pages use
identical field names, so this prefix is what keeps one scheme's chunks apart from another's in
vector space. Token counts include the model's two special tokens, so a count above
``MAX_TOKENS`` means the embedding model would silently cut the text.

Output is deterministic: no timestamps, sorted keys, natural-order chunk ids.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from common.errors import GateFailed
from common.models import Chunk, ChunkMeta, ProcessedDoc
from common.text import split_sentences
from config.aliases import Aliases, load_aliases
from config.settings import get_settings
from ingest.tokenizer import MAX_TOKENS, count_tokens, count_wordpieces

TARGET_MAX = 200  # section chunks stay at or under this many tokens, prefix included
OVERLAP = 30  # at most this many tokens of the previous chunk are repeated at the start of the next
MIN_TOKENS = 20  # a trailing chunk with less text than this borrows units from the previous chunk
TEMPLATE_VERSION = "1"  # bump when the text templates below change; it feeds chunk_cfg_hash
SLUG_MAX = 80
REPORT_NAME = "chunks.json"


# --- text templates -----------------------------------------------------------------------


def slugify(title: str) -> str:
    """'Understand terms: Exit load' -> 'understand-terms-exit-load' (ASCII, at most 80 chars)."""
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:SLUG_MAX].rstrip("-") or "section"


def terminate(text: str) -> str:
    """Add a full stop unless the text already ends a sentence."""
    return text if text[-1:] in ".!?" else text + "."


def fact_text(scheme_name: str, label: str, value: str, synonyms: Sequence[str]) -> str:
    text = f"{scheme_name} | {label}: {terminate(value)}"
    if synonyms:
        text += f" Also called: {', '.join(synonyms)}."
    return text


def _meta(
    doc: ProcessedDoc, *, kind: str, section: str, fact_key: str, fact_value: str, text: str
) -> ChunkMeta:
    return ChunkMeta(
        source_id=doc.source_id,
        source_url=doc.source_url,
        scheme_name=doc.scheme_name,
        page_type=doc.page_type,
        category=doc.category,
        kind=kind,  # type: ignore[arg-type]
        section=section,
        fact_key=fact_key,
        fact_value=fact_value,
        scraped_at=doc.scraped_at.isoformat(),
        token_count=count_tokens(text),  # measured on the final stored text
    )


# --- fact chunks --------------------------------------------------------------------------


def chunk_facts(
    doc: ProcessedDoc, aliases: Aliases | None = None, warnings: list[str] | None = None
) -> list[Chunk]:
    """One chunk per fact present in ``doc.facts``. Empty values are skipped."""
    aliases = aliases or load_aliases()
    chunks: list[Chunk] = []
    for key, raw_value in doc.facts.items():
        value = raw_value.strip()
        if not value:
            continue
        spec = aliases.fact_spec(key, doc.page_type)
        if spec is None:
            label, synonyms = key.replace("_", " ").capitalize(), ()
            if warnings is not None:
                warnings.append(f"{doc.source_id}: no label for fact {key!r}; used {label!r}")
        else:
            label, synonyms = spec.label, spec.synonyms
        text = fact_text(doc.scheme_name, label, value, synonyms)
        chunks.append(
            Chunk(
                chunk_id=f"{doc.source_id}:fact:{key}",
                text=text,
                metadata=_meta(
                    doc, kind="fact", section=label, fact_key=key, fact_value=value, text=text
                ),
            )
        )
    return chunks


# --- section chunks -----------------------------------------------------------------------


@dataclass(frozen=True)
class Unit:
    """An indivisible piece of a section: a whole line, a sentence, or a hard-split fragment."""

    text: str
    sep: str  # what precedes it when it follows another unit: "\n" (new line) or " " (same line)


def _assemble(prefix: str, units: Sequence[Unit]) -> str:
    out = prefix
    for index, unit in enumerate(units):
        out += (unit.sep if index else "") + unit.text
    return out


def _fits(prefix: str, units: Sequence[Unit]) -> bool:
    return count_tokens(_assemble(prefix, units)) <= TARGET_MAX


def _longest_fitting_cut(word: str, prefix: str) -> int:
    """The longest slice of ``word`` (at least 1 character) that fits after ``prefix``."""
    low, high = 1, len(word)
    while low < high:
        middle = (low + high + 1) // 2
        if count_tokens(prefix + word[:middle]) <= TARGET_MAX:
            low = middle
        else:
            high = middle - 1
    return low


def _hard_split(sentence: str, prefix: str) -> list[str]:
    """Split an over-long sentence on word boundaries (inside a word only as a last resort)."""
    if count_tokens(prefix + sentence) <= TARGET_MAX:
        return [sentence]
    pieces: list[str] = []
    current = ""
    for word in sentence.split():
        candidate = f"{current} {word}" if current else word
        if count_tokens(prefix + candidate) <= TARGET_MAX:
            current = candidate
            continue
        if current:
            pieces.append(current)
            current = ""
        while count_tokens(prefix + word) > TARGET_MAX:  # one word that cannot fit on its own
            cut = _longest_fitting_cut(word, prefix)
            pieces.append(word[:cut])
            word = word[cut:]
        current = word
    if current:
        pieces.append(current)
    return pieces


def _units_for(text: str, prefix: str) -> list[Unit]:
    """Lines are atomic ("Label: value" must not be split). A line too long to fit on its own is
    split into sentences, and a sentence still too long is split on word boundaries."""
    units: list[Unit] = []
    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if _fits(prefix, [Unit(line, "\n")]):
            units.append(Unit(line, "\n"))
            continue
        first = True
        for sentence in split_sentences(line):
            for piece in _hard_split(sentence, prefix):
                units.append(Unit(piece, "\n" if first else " "))
                first = False
    return units


def _overlap_tail(units: Sequence[Unit]) -> list[Unit]:
    """The longest run of whole units at the end, at most ``OVERLAP`` tokens (maybe none)."""
    tail: list[Unit] = []
    for unit in reversed(units):
        candidate = [unit, *tail]
        if count_wordpieces(_assemble("", candidate)) > OVERLAP:
            break
        tail = candidate
    return tail


def _pack(units: Sequence[Unit], prefix: str) -> list[list[Unit]]:
    """Greedily pack units into chunks of at most ``TARGET_MAX`` tokens, with overlap."""
    if not units:
        return []
    chunks: list[tuple[list[Unit], int]] = []  # (units, how many leading units are overlap)
    current: list[Unit] = []
    overlap = 0
    for unit in units:
        if not current or _fits(prefix, [*current, unit]):
            current.append(unit)
            continue
        chunks.append((current, overlap))
        tail = _overlap_tail(current)
        while tail and not _fits(prefix, [*tail, unit]):  # make room for the new unit
            tail = tail[1:]
        current, overlap = [*tail, unit], len(tail)
    chunks.append((current, overlap))

    # A tiny trailing chunk would be mostly prefix: its embedding would match the scheme name
    # strongly while saying almost nothing. It cannot be merged into the chunk before it (that
    # chunk was full, which is exactly why the trailing chunk exists), so pad it instead with
    # whole units borrowed from the end of the previous chunk.
    if len(chunks) >= 2:
        last, last_overlap = chunks[-1]
        previous, _ = chunks[-2]
        borrowable = previous[: len(previous) - last_overlap]  # units before the existing overlap
        head = list(last)
        for unit in reversed(borrowable):
            if count_wordpieces(_assemble("", head)) >= MIN_TOKENS:
                break
            if not _fits(prefix, [unit, *head]):
                break
            head.insert(0, unit)
        chunks[-1] = (head, last_overlap)
    return [group for group, _ in chunks]


def chunk_sections(doc: ProcessedDoc) -> list[Chunk]:
    """Pack every section into chunks. The prefix counts toward each chunk's budget."""
    chunks: list[Chunk] = []
    slug_owner: dict[str, str] = {}
    for section in doc.sections:
        title = section.title.strip()
        slug = slugify(title)
        if slug_owner.setdefault(slug, title) != title:  # a different title with the same slug
            slug = f"{slug}-{hashlib.sha1(title.encode('utf-8')).hexdigest()[:6]}"
            slug_owner[slug] = title
        prefix = f"{doc.scheme_name} | {title}: "
        if count_tokens(prefix) + MIN_TOKENS > TARGET_MAX:
            raise GateFailed(
                f"{doc.source_id}: section title leaves no room for text",
                [f"{doc.source_id}: {title[:60]!r} ({count_tokens(prefix)} prefix tokens)"],
            )
        for number, group in enumerate(_pack(_units_for(section.text, prefix), prefix)):
            text = _assemble(prefix, group)
            chunks.append(
                Chunk(
                    chunk_id=f"{doc.source_id}:section:{slug}:{number}",
                    text=text,
                    metadata=_meta(
                        doc, kind="section", section=title, fact_key="", fact_value="", text=text
                    ),
                )
            )
    return chunks


def duplicate_ids(chunks: Sequence[Chunk]) -> list[str]:
    seen: set[str] = set()
    duplicates: list[str] = []
    for chunk in chunks:
        if chunk.chunk_id in seen and chunk.chunk_id not in duplicates:
            duplicates.append(chunk.chunk_id)
        seen.add(chunk.chunk_id)
    return duplicates


def chunk_doc(
    doc: ProcessedDoc, aliases: Aliases | None = None, warnings: list[str] | None = None
) -> list[Chunk]:
    """Fact chunks plus section chunks for one document. Chunk ids must be unique."""
    chunks = [*chunk_facts(doc, aliases, warnings), *chunk_sections(doc)]
    duplicates = duplicate_ids(chunks)
    if duplicates:
        raise GateFailed(
            f"{doc.source_id}: duplicate chunk ids", [f"duplicate chunk id {i}" for i in duplicates]
        )
    return chunks


# --- the run ------------------------------------------------------------------------------


def natural_key(chunk_id: str) -> list[str | int]:
    """Sort key that orders ``...:2`` before ``...:10``."""
    parts = re.split(r"(\d+)", chunk_id)  # alternates text, number, text, ...
    return [int(part) if index % 2 else part for index, part in enumerate(parts)]


def config_hash(aliases: Aliases) -> str:
    """Fingerprint of everything that shapes chunk text: templates, sizes, labels, synonyms.

    Keywords are left out on purpose: they steer retrieval, not the text, so editing them must
    not invalidate an index built from these chunks.
    """

    def labels(block: dict) -> dict:
        return {k: {"label": s.label, "synonyms": list(s.synonyms)} for k, s in block.items()}

    payload = {
        "template_version": TEMPLATE_VERSION,
        "target_max": TARGET_MAX,
        "overlap": OVERLAP,
        "min_tokens": MIN_TOKENS,
        "max_tokens": MAX_TOKENS,
        "embed_model": get_settings().embed_model,
        "facts": labels(aliases.facts),
        "amc_facts": labels(aliases.amc_facts),
    }
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _stats(tokens: list[int]) -> dict[str, float | int]:
    if not tokens:
        return {"min": 0, "mean": 0, "max": 0}
    return {"min": min(tokens), "mean": round(statistics.fmean(tokens), 1), "max": max(tokens)}


@dataclass
class ChunkRun:
    chunks: list[Chunk]
    report: dict
    chunks_text: str
    report_text: str
    problems: list[str]


def load_docs(input_dir: Path) -> tuple[list[ProcessedDoc], list[str]]:
    """Read every ``*.json`` in ``input_dir``. Returns (documents, problems)."""
    from ingest.load import read_doc  # not at the top: the loader pulls in the scraping libraries

    docs: list[ProcessedDoc] = []
    problems: list[str] = []
    for path in sorted(input_dir.glob("*.json")):
        try:
            docs.append(read_doc(path))
        except (ValidationError, ValueError) as exc:
            problems.append(f"{path.name}: not a valid processed document ({str(exc)[:120]})")
    return docs, problems


def build(input_dir: Path | None = None, aliases: Aliases | None = None) -> ChunkRun:
    """Chunk every processed document in memory. Never writes; collects problems."""
    from ingest.load import required_facts, validate_doc

    input_dir = input_dir or get_settings().processed_dir
    aliases = aliases or load_aliases()
    docs, problems = load_docs(input_dir)
    if not docs and not problems:
        problems.append(f"no processed documents in {input_dir}; run `make load` first")

    chunks: list[Chunk] = []
    warnings: list[str] = []
    valid: list[ProcessedDoc] = []
    for doc in docs:
        doc_problems = validate_doc(doc)
        if doc_problems:
            problems += [f"{doc.source_id}: {p} (fix Phase 1 first)" for p in doc_problems]
            continue
        try:
            chunks += chunk_doc(doc, aliases, warnings)
        except GateFailed as exc:
            problems += exc.problems or [str(exc)]
            continue
        valid.append(doc)

    problems += [f"duplicate chunk id {i}" for i in duplicate_ids(chunks)]
    chunks.sort(key=lambda c: natural_key(c.chunk_id))
    ids = {c.chunk_id for c in chunks}
    for doc in valid:  # every required fact must have produced a fact chunk
        for key in required_facts(doc):
            if f"{doc.source_id}:fact:{key}" not in ids:
                problems.append(f"{doc.source_id}: no fact chunk for required fact {key!r}")
    problems += [
        f"{c.chunk_id}: {c.metadata.token_count} tokens exceeds the model limit of {MAX_TOKENS}"
        for c in chunks
        if c.metadata.token_count > MAX_TOKENS
    ]

    per_source: dict[str, dict] = {}
    for doc in sorted(docs, key=lambda d: d.source_id):
        own = [c for c in chunks if c.metadata.source_id == doc.source_id]
        per_source[doc.source_id] = {
            "fact": sum(c.metadata.kind == "fact" for c in own),
            "section": sum(c.metadata.kind == "section" for c in own),
            "tokens": _stats([c.metadata.token_count for c in own]),
        }
    report = {
        "ok": not problems,
        "chunk_cfg_hash": config_hash(aliases),
        "config": {
            "target_max": TARGET_MAX,
            "overlap": OVERLAP,
            "min_tokens": MIN_TOKENS,
            "max_tokens": MAX_TOKENS,
            "template_version": TEMPLATE_VERSION,
            "tokenizer": get_settings().embed_model_path.name,
        },
        "totals": {
            "documents": len(docs),
            "chunks": len(chunks),
            "fact": sum(c.metadata.kind == "fact" for c in chunks),
            "section": sum(c.metadata.kind == "section" for c in chunks),
        },
        "tokens": _stats([c.metadata.token_count for c in chunks]),
        "sources": per_source,
        "over_target": [
            {"chunk_id": c.chunk_id, "tokens": c.metadata.token_count}
            for c in chunks
            if c.metadata.token_count > TARGET_MAX
        ],
        "warnings": warnings,
        "problems": problems,
    }
    chunks_text = "".join(
        json.dumps(c.model_dump(mode="json"), sort_keys=True, ensure_ascii=False) + "\n"
        for c in chunks
    )
    report_text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    return ChunkRun(chunks, report, chunks_text, report_text, problems)


def _paths(output_path: Path | None, report_path: Path | None) -> tuple[Path, Path]:
    settings = get_settings()
    return (output_path or settings.chunks_path, report_path or settings.reports_dir / REPORT_NAME)


def run_chunking(
    input_dir: Path | None = None,
    output_path: Path | None = None,
    report_path: Path | None = None,
    aliases: Aliases | None = None,
) -> ChunkRun:
    """Chunk and write ``chunks.jsonl`` and the report. Raises ``GateFailed`` on any problem.

    The report is always written. ``chunks.jsonl`` is written only when the run is clean, so a
    failed run never replaces good chunks with bad ones.
    """
    chunks_path, report_file = _paths(output_path, report_path)
    run = build(input_dir, aliases)
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(run.report_text, encoding="utf-8", newline="\n")
    if run.problems:
        raise GateFailed(f"{len(run.problems)} problem(s) while chunking", run.problems)
    chunks_path.parent.mkdir(parents=True, exist_ok=True)
    chunks_path.write_text(run.chunks_text, encoding="utf-8", newline="\n")
    return run


def check_up_to_date(
    input_dir: Path | None = None,
    output_path: Path | None = None,
    report_path: Path | None = None,
    aliases: Aliases | None = None,
) -> list[str]:
    """Recompute in memory and compare with the files on disk. Returns what is stale."""
    chunks_path, report_file = _paths(output_path, report_path)
    run = build(input_dir, aliases)
    stale = list(run.problems)
    for label, path, expected in (
        ("chunks.jsonl", chunks_path, run.chunks_text),
        ("chunks report", report_file, run.report_text),
    ):
        if not path.is_file():
            stale.append(f"{label} is missing ({path}); run `make chunk`")
        elif path.read_text(encoding="utf-8") != expected:
            stale.append(f"{label} is stale: it differs from a fresh run; run `make chunk`")
    return stale


def read_chunks(path: Path | None = None) -> list[Chunk]:
    """Read ``chunks.jsonl`` back into ``Chunk`` objects (used by Phase 3)."""
    path = path or get_settings().chunks_path
    if not path.is_file():
        raise FileNotFoundError(f"{path} not found; run `make chunk`")
    return [
        Chunk.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# --- command line -------------------------------------------------------------------------


def _print_summary(run: ChunkRun) -> None:
    print(f"{'source':<16}{'fact':>6}{'section':>9}   tokens min/mean/max")
    for source_id, entry in run.report["sources"].items():
        t = entry["tokens"]
        print(
            f"{source_id:<16}{entry['fact']:>6}{entry['section']:>9}   "
            f"{t['min']}/{t['mean']}/{t['max']}"
        )
    totals, t = run.report["totals"], run.report["tokens"]
    print(
        f"{'total':<16}{totals['fact']:>6}{totals['section']:>9}   "
        f"{t['min']}/{t['mean']}/{t['max']}  ({totals['chunks']} chunks)"
    )
    print(f"chunk_cfg_hash {run.report['chunk_cfg_hash']}")
    if run.report["over_target"]:
        listed = ", ".join(f"{o['chunk_id']} ({o['tokens']})" for o in run.report["over_target"])
        print(f"warning: over {TARGET_MAX} tokens (still within {MAX_TOKENS}): {listed}")
    for warning in run.report["warnings"]:
        print(f"warning: {warning}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", type=Path, help="processed documents (default data/processed)")
    parser.add_argument("--output", type=Path, help="chunks file (default data/chunks.jsonl)")
    parser.add_argument(
        "--report", type=Path, help="report file (default data/reports/chunks.json)"
    )
    parser.add_argument("--check", action="store_true", help="exit 1 if the files are stale")
    args = parser.parse_args(argv)

    try:
        if args.check:
            stale = check_up_to_date(args.input, args.output, args.report)
            for message in stale:
                print(f"STALE: {message}", file=sys.stderr)
            if not stale:
                print("chunks are up to date")
            return 1 if stale else 0
        run = run_chunking(args.input, args.output, args.report)
    except GateFailed as exc:
        print(f"GATE FAILED: {exc}", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    _print_summary(run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

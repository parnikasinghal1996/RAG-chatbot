"""Phase 7: make ``eval/golden.jsonl`` from the loaded pages.

    python scripts/build_golden.py            # write the file
    python scripts/build_golden.py --check    # write nothing; exit 1 if the file is not current

Every expected value is read from ``data/processed`` (the output of Phase 1), so none comes from
memory. After loading the pages again, run this and review the diff of the file before trusting the
evaluation: a value that moved is a real change in the pages, not a failure of the assistant.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.models import ProcessedDoc  # noqa: E402
from config.settings import get_settings  # noqa: E402
from eval.golden import GOLDEN_PATH, MIX, build_items, dump, load_golden, stale  # noqa: E402
from ingest.sources import SOURCES  # noqa: E402


def load_docs() -> dict[str, ProcessedDoc]:
    folder = get_settings().processed_dir
    return {
        source_id: ProcessedDoc.model_validate_json(
            (folder / f"{source_id}.json").read_text(encoding="utf-8")
        )
        for source_id in SOURCES
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only check that the file is current")
    parser.add_argument("--out", type=Path, default=GOLDEN_PATH, help="where to write the file")
    args = parser.parse_args(argv)

    try:
        items = build_items(load_docs())
    except (OSError, ValueError) as exc:
        print(f"error: cannot build the golden set: {exc}", file=sys.stderr)
        return 1
    counts = Counter(item.category for item in items)
    if dict(counts) != MIX:
        print(f"error: the mix is {dict(counts)}, the brief asks for {MIX}", file=sys.stderr)
        return 1
    text = dump(items)

    if args.check:
        try:
            current = args.out.read_text(encoding="utf-8")
        except OSError:
            print(f"{args.out} does not exist: run python scripts/build_golden.py", file=sys.stderr)
            return 1
        if current != text:
            try:
                for problem in stale(load_golden(args.out), load_docs()):
                    print(f"  {problem}", file=sys.stderr)
            except ValueError as exc:
                print(f"  {exc}", file=sys.stderr)
            print(
                f"{args.out.name} is not current: run python scripts/build_golden.py",
                file=sys.stderr,
            )
            return 1
        print(f"{args.out.name} is current ({len(items)} questions)")
        return 0

    args.out.write_text(text, encoding="utf-8")
    summary = ", ".join(f"{count} {name}" for name, count in counts.items())
    print(f"wrote {args.out} ({len(items)} questions: {summary})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

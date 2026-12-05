"""Phase 4: run the golden questions through prepare + retrieve and check the exit gate.

    python scripts/check_retrieval.py              # exit 1 if any target is missed
    python scripts/check_retrieval.py --no-gate    # print the report and always exit 0
    python scripts/check_retrieval.py --golden other.jsonl --chroma /path/to/index

Needs the real index (`make embed`). The report shows how each category did, the numbers the
gate is written in, every failing question with the chunks it got, and which hard negatives
(other fund houses, advice, performance) pass the threshold and so need the Phase 5 router.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.errors import IndexMismatch  # noqa: E402
from config.settings import get_settings  # noqa: E402
from eval.retrieval_eval import (  # noqa: E402
    GOLDEN_PATH,
    evaluate,
    gate_failures,
    load_golden,
    render,
    summarize,
)
from rag.retrieve import Retriever  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--golden", type=Path, default=GOLDEN_PATH, help="golden questions file")
    parser.add_argument("--chroma", type=Path, help="index folder (default: CHROMA_PATH)")
    parser.add_argument("--no-gate", action="store_true", help="report only; never exit 1")
    args = parser.parse_args(argv)

    settings = get_settings()
    if args.chroma:
        settings = settings.model_copy(update={"chroma_path": args.chroma})
    try:
        items = load_golden(args.golden)
        retriever = Retriever(settings=settings)
        retriever.warm()
    except (ValueError, OSError, IndexMismatch) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    outcomes = evaluate(items, retriever)
    metrics = summarize(outcomes)
    print(render(outcomes, metrics))
    print(f"\nthreshold in use: MIN_SIM={settings.min_sim}, TOP_K={settings.top_k}")
    failures = gate_failures(metrics)
    if failures and not args.no_gate:
        print("\nFAIL: " + "\nFAIL: ".join(failures), file=sys.stderr)
        return 1
    print("\nOK: every target is met" if not failures else "\n(gate not applied)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Phase 4: choose MIN_SIM from data. Prints how the golden questions score and a suggestion.

    python scripts/tune_threshold.py                     # the text the pipeline embeds
    python scripts/tune_threshold.py --embed normalized  # compare: the question, nothing added
    python scripts/tune_threshold.py --embed raw         # compare: exactly as typed

Three groups are scored by the best similarity among the chunks returned (``top_score``):

- answerable: fact, amc, faq and definitional questions (the threshold must keep these);
- unrelated: nothing to do with the funds (the threshold must reject these);
- hard negatives: other fund houses, advice, performance. Shown for information only. A
  similarity threshold cannot separate these from real questions; the Phase 5 router does.

Questions with no chunk to score (clarify questions, which are never searched, and missing
facts, where nothing is returned) are left out.

Suggestion rule: if every unrelated question scores below every answerable one, the midpoint of
that gap; otherwise the threshold that keeps the most answerable questions and rejects the most
unrelated ones (the lowest of any tie). The sweep below it shows what each choice costs.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.errors import IndexMismatch  # noqa: E402
from config.settings import get_settings  # noqa: E402
from eval.retrieval_eval import GOLDEN_PATH, POSITIVE, Outcome, evaluate, load_golden  # noqa: E402
from rag.retrieve import Retriever  # noqa: E402

SWEEP = [round(0.20 + 0.025 * step, 3) for step in range(0, 17)]  # 0.20 ... 0.60


def scores_by_group(outcomes: list[Outcome]) -> dict[str, list[tuple[float, str]]]:
    groups: dict[str, list[tuple[float, str]]] = {"answerable": [], "unrelated": [], "hard": []}
    for outcome in outcomes:
        if outcome.top_score is None:
            continue
        category = outcome.item.category
        group = (
            "answerable"
            if category in POSITIVE
            else "unrelated"
            if category == "unrelated"
            else "hard"
            if category == "hard_negative"
            else None
        )
        if group:
            groups[group].append((outcome.top_score, outcome.item.query))
    return {name: sorted(rows) for name, rows in groups.items()}


def suggest(answerable: list[float], unrelated: list[float]) -> tuple[float, str]:
    """A threshold, and how it was chosen."""
    if not answerable or not unrelated:
        return get_settings().min_sim, "no data for one group; keeping the current value"
    lowest_answerable, highest_unrelated = min(answerable), max(unrelated)
    if highest_unrelated < lowest_answerable:
        midpoint = round((highest_unrelated + lowest_answerable) / 2, 2)
        gap = lowest_answerable - highest_unrelated
        return midpoint, (
            f"midpoint of the gap between the highest unrelated score ({highest_unrelated:.3f}) "
            f"and the lowest answerable score ({lowest_answerable:.3f}); gap {gap:.3f}"
        )

    def balance(threshold: float) -> int:
        return sum(s >= threshold for s in answerable) + sum(s < threshold for s in unrelated)

    candidates = sorted({*SWEEP, round(lowest_answerable, 2), round(highest_unrelated, 2)})
    best = max(candidates, key=lambda t: (balance(t), -t))
    return best, (
        "the groups overlap: the threshold that keeps the most answerable questions "
        "and rejects the most unrelated ones"
    )


def render(groups: dict[str, list[tuple[float, str]]], embed: str) -> str:
    lines = [f"embedding text: {embed}", "", "group           n     min     p10  median     max"]
    for name, label in (
        ("answerable", "answerable"),
        ("unrelated", "unrelated"),
        ("hard", "hard negatives"),
    ):
        values = [score for score, _ in groups[name]]
        if not values:
            lines.append(f"{label:<14}  0")
            continue
        p10 = statistics.quantiles(values, n=10)[0] if len(values) > 1 else values[0]
        lines.append(
            f"{label:<14} {len(values):>3}  {min(values):6.3f}  {p10:6.3f}  "
            f"{statistics.median(values):6.3f}  {max(values):6.3f}"
        )
    lines += ["", "lowest answerable:"]
    lines += [f"  {score:.3f}  {query}" for score, query in groups["answerable"][:6]]
    lines += ["", "highest unrelated:"]
    lines += [f"  {score:.3f}  {query}" for score, query in groups["unrelated"][::-1][:6]]
    lines += [
        "",
        "threshold  answerable kept  unrelated rejected  hard negatives rejected",
    ]
    answerable = [s for s, _ in groups["answerable"]]
    unrelated = [s for s, _ in groups["unrelated"]]
    hard = [s for s, _ in groups["hard"]]
    for threshold in SWEEP:
        kept = sum(s >= threshold for s in answerable)
        rejected = sum(s < threshold for s in unrelated)
        hard_rejected = sum(s < threshold for s in hard)
        lines.append(
            f"  {threshold:.3f}   {kept:>4}/{len(answerable):<4}        "
            f"{rejected:>4}/{len(unrelated):<4}          {hard_rejected:>4}/{len(hard):<4}"
        )
    value, how = suggest(answerable, unrelated)
    lines += ["", f"suggested MIN_SIM: {value:.2f}", f"  ({how})"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--golden", type=Path, default=GOLDEN_PATH)
    parser.add_argument("--chroma", type=Path, help="index folder (default: CHROMA_PATH)")
    parser.add_argument("--embed", choices=["expanded", "normalized", "raw"], default="expanded")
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
    print(render(scores_by_group(evaluate(items, retriever, embed=args.embed)), args.embed))
    print(f"\ncurrent MIN_SIM: {settings.min_sim}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

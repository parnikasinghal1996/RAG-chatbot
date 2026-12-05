"""Phase 5: five real questions through the whole pipeline with the real Groq model.

    python scripts/smoke_llm.py            # needs GROQ_API_KEY and network access to api.groq.com
    make smoke-llm

It first checks that the configured model (GROQ_MODEL) is available to the key, then asks five
questions and prints, for each, the type of reply, whether the model's own wording was used or
the stored fact stood in, and how long it took. It exits 1 if the model is not available, if any
reply is not an answer, or if the model never wrote an answer itself (which would mean its
replies are being rejected, for example by a reasoning model running out of tokens).
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.pipeline import Pipeline  # noqa: E402
from common.corpus import load_corpus_info  # noqa: E402
from common.errors import AppError  # noqa: E402
from common.models import ChatResponse  # noqa: E402
from config.settings import Settings, get_settings  # noqa: E402
from rag.llm import GroqLLM  # noqa: E402
from rag.retrieve import Retriever  # noqa: E402

QUESTIONS = (
    "Expense ratio of HDFC Mid Cap Fund?",
    "ELSS lock-in period?",
    "Minimum SIP for HDFC Flexi Cap Fund?",
    "How to redeem HDFC Mid Cap Fund?",  # no stored fact for this: only the model can answer it
    "What are the exit load and the benchmark of HDFC Large Cap Fund?",
)


@dataclass(frozen=True)
class Result:
    question: str
    reply: ChatResponse

    @property
    def llm_used(self) -> bool:
        return bool((self.reply.debug or {}).get("llm_used"))

    @property
    def latency_ms(self) -> float:
        return float((self.reply.debug or {}).get("latency_ms", 0.0))


def run(pipeline: Pipeline, questions: tuple[str, ...] = QUESTIONS) -> list[Result]:
    return [Result(question, pipeline.answer(question)) for question in questions]


def render(results: list[Result]) -> str:
    lines = [f"{'type':<10} {'wording':<9} {'ms':>7}  question"]
    for r in results:
        who = "model" if r.llm_used else "stored"
        lines.append(f"{r.reply.type:<10} {who:<9} {r.latency_ms:>7.0f}  {r.question}")
        lines.append(f"           {r.reply.message}")
    return "\n".join(lines)


def problems(results: list[Result]) -> list[str]:
    found = [
        f"not an answer: {r.question!r} ({r.reply.type})"
        for r in results
        if r.reply.type != "answer"
    ]
    if not any(r.llm_used for r in results):
        found.append(
            "the model never wrote an answer that passed the checks; see GROQ_MODEL and "
            "LLM_EXTRA_PARAMS (a reasoning model may need a larger max_completion_tokens)"
        )
    return found


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    settings = Settings(**{**get_settings().model_dump(), "debug": True})
    if settings.groq_api_key is None:
        print("error: GROQ_API_KEY is not set", file=sys.stderr)
        return 1
    llm = GroqLLM(settings)
    try:
        available = llm.check_model()
    except AppError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"model {settings.groq_model!r}: available ({len(available)} models on this key)\n")
    pipeline = Pipeline(Retriever(settings=settings), llm, settings, load_corpus_info())
    results = run(pipeline)
    print(render(results))
    issues = problems(results)
    if issues:
        print("\nFAIL: " + "\nFAIL: ".join(issues), file=sys.stderr)
        return 1
    print(
        f"\nOK: {sum(r.llm_used for r in results)} of {len(results)} answers were the model's own"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

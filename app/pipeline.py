"""Phase 5: the whole online flow for one question (ARCHITECTURE section 3 and 5.5).

    python -m app.pipeline "Expense ratio of HDFC Mid Cap Fund?"      # prints the reply as JSON
    python -m app.pipeline --no-llm "Exit load of HDFC Large Cap Fund?"   # facts only, no model

The steps, in order, and where each can end the flow:

1. Personal data in the message: blocked, nothing else runs, nothing is kept.
2. ``prepare`` reads the question.
3. The router: advice, performance and out-of-scope questions get a refusal.
4. A question that needs a clarifying answer first (which scheme?) gets one.
5. ``retrieve``; if the evidence is not confident, "not found".
6. ``generate_answer``: the model drafts, code checks, and code answers if the draft is no good.
7. ``compose`` attaches the one source link, its date and the disclaimer.

Each request logs one event with what happened and how long it took, and never the message.
``answer`` does not raise: if something unexpected fails it returns an ``error`` reply.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from common.corpus import CorpusInfo, load_corpus_info
from common.errors import AppError
from common.logging import log_event
from common.models import ChatResponse, QueryPrep, RetrievalResult
from common.offline import enforce_offline
from config.settings import Settings, get_settings
from rag.compose import Composer, make_composer
from rag.generate import generate_answer
from rag.guardrails import scan_pii
from rag.llm import LLMClient, build_llm
from rag.query_prep import prepare, target_source_id
from rag.retrieve import Retriever
from rag.router import classify


class Retrieving(Protocol):
    def retrieve(self, prep: QueryPrep) -> RetrievalResult: ...


class Pipeline:
    def __init__(
        self,
        retriever: Retrieving,
        llm: LLMClient | None,
        settings: Settings,
        corpus: Mapping[str, CorpusInfo],
        *,
        composer: Composer | None = None,
        clock: Callable[[], float] = time.perf_counter,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.retriever = retriever
        self.llm = llm  # None: answer from the stored facts only
        self.settings = settings
        self.composer = composer or make_composer(corpus)
        self._clock = clock
        self._sleep = sleep

    @classmethod
    def from_settings(cls, settings: Settings | None = None, *, use_llm: bool = True) -> Pipeline:
        """The real thing: the index, the corpus, and Groq if a key is set (and ``use_llm``)."""
        settings = settings or get_settings()
        llm = build_llm(settings) if use_llm else None
        return cls(Retriever(settings=settings), llm, settings, load_corpus_info())

    # --- one question ---------------------------------------------------------------------

    def answer(self, message: str) -> ChatResponse:
        started = self._clock()
        record: dict[str, Any] = {}
        try:
            response = self._run(message, record)
        except Exception as exc:  # noqa: BLE001 - the caller always gets a reply
            # only the class of failure is logged: a message could echo the question
            log_event("pipeline.error", error=type(exc).__name__, **self._timing(started))
            return self.composer.error()
        timing = self._timing(started)
        log_event("pipeline.request", type=response.type, **record, **timing)
        if self.settings.debug:
            debug = {
                k: record[k]
                for k in ("scheme_ids", "fact_keys", "top_score", "llm_used")
                if k in record
            }
            response = response.model_copy(
                update={"debug": {**debug, "latency_ms": timing["total_ms"]}}
            )
        return response

    def _timing(self, started: float) -> dict[str, float]:
        return {"total_ms": round((self._clock() - started) * 1000, 1)}

    def _ms(self, since: float) -> float:
        return round((self._clock() - since) * 1000, 1)

    def _run(self, message: str, record: dict[str, Any]) -> ChatResponse:
        composer = self.composer
        if not any(char.isalnum() for char in message):  # nothing but spaces, marks or controls
            record["intent"] = "empty"
            return composer.clarify("empty")

        pii = scan_pii(message)  # before anything else reads, stores or sends the message
        if pii.hit:
            record.update(intent="pii", pii_kinds=list(pii.kinds))
            return composer.pii_blocked(pii.kinds)

        text = " ".join(message.split())[: self.settings.max_query_chars]
        prep = prepare(text)
        record.update(
            scheme_ids=prep.scheme_ids,
            fact_keys=prep.fact_keys,
            definitional=prep.definitional,
            clarify=prep.clarify,
        )

        intent = classify(text, prep)
        record.update(intent=intent.kind, rule=intent.rule_id)
        if intent.kind != "factual":
            return composer.refusal(intent.kind, scheme_ids=prep.scheme_ids)
        if prep.clarify:
            return composer.clarify(prep.clarify)

        began = self._clock()
        retrieval = self.retriever.retrieve(prep)
        record.update(
            retrieve_ms=self._ms(began),
            source_id=retrieval.source_id,
            top_score=round(retrieval.top_score, 3),
            confident=retrieval.confident,
            missing_facts=retrieval.missing_facts,
        )
        looked_on = target_source_id(prep)  # the page the question is about, if it names one
        if not retrieval.confident:
            return composer.not_found(resolved=looked_on, missing_facts=retrieval.missing_facts)

        began = self._clock()
        generated = generate_answer(text, retrieval, self.llm, sleep=self._sleep)
        record.update(
            llm_ms=self._ms(began),
            llm_used=generated.llm_used,
            fallback_used=generated.fallback_used,
            llm_calls=generated.llm_calls,
            reasons=list(generated.reasons),
        )
        if not generated.found:
            # the page the question named, else the fund house: a loosely matching scheme page
            # (the ELSS tax text for a statement question) would point the wrong way
            return composer.not_found(resolved=looked_on)
        return composer.answer(
            generated.text, retrieval.source_id, missing_facts=retrieval.missing_facts
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.pipeline", description="Ask one question and print the reply as JSON."
    )
    parser.add_argument("question", nargs="+", help="the question (quote it)")
    parser.add_argument("--no-llm", action="store_true", help="answer from stored facts only")
    args = parser.parse_args(argv)

    enforce_offline()
    try:
        pipeline = Pipeline.from_settings(use_llm=not args.no_llm)
        pipeline.retriever.warm()  # type: ignore[attr-defined]
    except (AppError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    response = pipeline.answer(" ".join(args.question))
    print(response.model_dump_json(indent=2))
    return 1 if response.type == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Phase 5: turn retrieved chunks into an answer (ARCHITECTURE 5.5).

The model writes the first draft. Whatever it writes is cleaned (``sanitize_answer``) and checked
(``validate_answer``); a draft that fails is tried once more with a stricter reminder; and if that
fails too, or the model is unavailable, the answer is built by code from the stored fact
(``rag.fallback``). So a fact question that has a fact chunk always gets a correct answer, with or
without the model, and nothing the model invents reaches the user.

The model may also say the answer is not in its sources. That is believed, unless the fact asked
for is in the chunks, in which case code answers it: the data says it is there.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from common.errors import LLMRateLimited, LLMUnavailable
from common.models import RetrievalResult
from rag.fallback import fallback_answer, glossary_entry
from rag.guardrails import sanitize_answer, validate_answer
from rag.llm import LLMClient
from rag.prompts import SYSTEM, build_user_prompt, is_not_found

RATE_LIMIT_BACKOFF_S = 1.0


@dataclass(frozen=True)
class GeneratedAnswer:
    text: str  # what to show; empty when ``found`` is False
    found: bool  # False means the sources do not answer it
    llm_used: bool  # the text is the model's
    fallback_used: bool  # the text was built by code from the stored fact
    llm_calls: int = 0  # how many times the model was called (a rate-limit retry counts)
    reasons: tuple[str, ...] = ()  # codes: why a draft was rejected, why the model was not used


def generate_answer(
    question: str,
    retrieval: RetrievalResult,
    llm: LLMClient | None,
    *,
    backoff_s: float = RATE_LIMIT_BACKOFF_S,
    sleep: Callable[[float], None] = time.sleep,
) -> GeneratedAnswer:
    chunks, prep = retrieval.chunks, retrieval.prep
    # A question about what a term means is judged as a definition, not as a fact to restate.
    asked = () if prep.definitional else tuple(prep.fact_keys)
    entry = glossary_entry(chunks) if prep.definitional else None
    definition = " ".join(entry) if entry else None  # what a definition has to be about
    reasons: list[str] = []
    calls = 0

    def ask(user: str) -> str:
        """One call; if rate limited, wait once and try the same request once more."""
        nonlocal calls
        calls += 1
        try:
            return llm.complete(SYSTEM, user)  # type: ignore[union-attr]
        except LLMRateLimited:
            sleep(backoff_s)
            calls += 1
            return llm.complete(SYSTEM, user)  # type: ignore[union-attr]

    model_said_not_found = False
    if llm is not None and chunks:
        for strict in (False, True):
            try:
                draft = sanitize_answer(ask(build_user_prompt(question, chunks, strict=strict)))
            except LLMUnavailable:
                reasons.append("llm_unavailable")
                break
            if is_not_found(draft):
                reasons.append("model_not_found")
                model_said_not_found = True
                break
            verdict = validate_answer(draft, chunks, asked, definition)
            if verdict.ok:
                return GeneratedAnswer(draft, True, True, False, calls, tuple(reasons))
            reasons.extend(verdict.reasons)

    fallback = fallback_answer(prep, chunks) if chunks else None
    if fallback:
        return GeneratedAnswer(fallback, True, False, True, calls, tuple(reasons))
    return GeneratedAnswer(
        text="",
        found=False,
        llm_used=model_said_not_found,  # the model's own "not found" is what the user is told
        fallback_used=False,
        llm_calls=calls,
        reasons=tuple(reasons),
    )

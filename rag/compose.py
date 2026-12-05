"""Phase 5: build the reply (ARCHITECTURE 5.5, PRD 3.2 to 3.5).

Every reply except a transport-level error carries exactly one source: its title and URL come from
``data/processed`` through the corpus info, never from the model, and ``last_updated`` is the date
that page was loaded. The words of a refusal, a clarifying question or a "not found" come from
``config/messages.yaml`` and the choice of page from ``config/links.yaml``, so both can change
without touching code.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from common.corpus import CorpusInfo
from common.models import DISCLAIMER, ChatResponse, ClarifyReason, SourceRef
from common.text import split_sentences
from config.aliases import Aliases, load_aliases
from config.settings import PROJECT_ROOT
from ingest.sources import SOURCES
from rag.guardrails import sanitize_answer
from rag.query_prep import AMC_ID, short_name

LINKS_PATH = PROJECT_ROOT / "config" / "links.yaml"
MESSAGES_PATH = PROJECT_ROOT / "config" / "messages.yaml"
MAX_SENTENCES = 3
LINK_KINDS = ("advice", "performance", "out_of_scope", "pii", "clarify", "not_found")
STRATEGIES = ("resolved", "scheme", "factsheet", "amc")
PII_KINDS = ("pan", "aadhaar", "phone", "email", "otp", "account")
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_LINKISH = re.compile(r"https?://|www\.|\]\(", re.IGNORECASE)


# --- which page a reply cites ---------------------------------------------------------------


@dataclass(frozen=True)
class Links:
    """kind of reply -> a strategy (resolved, scheme, factsheet, amc) or a fixed source id."""

    choices: Mapping[str, str]

    def source_for(
        self,
        kind: str,
        corpus: Mapping[str, CorpusInfo],
        *,
        scheme_ids: Sequence[str] = (),
        resolved: str | None = None,
    ) -> CorpusInfo:
        amc = corpus[AMC_ID]
        choice = self.choices[kind]
        only_scheme = corpus.get(scheme_ids[0]) if len(scheme_ids) == 1 else None
        if choice == "amc":
            return amc
        if choice == "resolved":
            return corpus.get(resolved or "", amc)
        if choice == "scheme":
            return only_scheme or amc
        if choice == "factsheet":
            if only_scheme is not None and only_scheme.factsheet_url:
                return CorpusInfo(
                    source_id=only_scheme.source_id,
                    title=f"{only_scheme.title} factsheet",
                    url=only_scheme.factsheet_url,
                    scraped_at=only_scheme.scraped_at,
                    page_type=only_scheme.page_type,
                    factsheet_url=only_scheme.factsheet_url,
                )
            return only_scheme or amc
        return corpus[choice]  # a fixed page


@lru_cache(maxsize=4)
def _load_links(path: str) -> Links:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("links.yaml must be a mapping of reply kind to page")
    missing = [kind for kind in LINK_KINDS if kind not in raw]
    unknown = [kind for kind in raw if kind not in LINK_KINDS]
    if missing or unknown:
        raise ValueError(f"links.yaml: missing {missing}, unknown {unknown}; expected {LINK_KINDS}")
    for kind, choice in raw.items():
        if choice not in (*STRATEGIES, *SOURCES):
            raise ValueError(
                f"links.yaml: {kind} is {choice!r}; expected one of {[*STRATEGIES, *SOURCES]}"
            )
    return Links(choices=dict(raw))


def load_links(path: Path | None = None) -> Links:
    """Parse and validate ``config/links.yaml`` (cached per path)."""
    return _load_links(str(path or LINKS_PATH))


# --- the words ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Messages:
    refusal: Mapping[str, str]
    clarify: Mapping[str, str]
    not_found: Mapping[str, str]
    pii_blocked: str
    kinds: Mapping[str, str]
    error: str
    request_invalid: str  # Phase 6: a message the API will not take
    rate_limited: str
    maintenance: str
    welcome: str
    examples: tuple[str, ...]
    disclaimer: str
    last_updated: str
    network_error: str  # the page could not reach the server
    stale_note: str  # beside a "last updated" date more than 30 days old


# placeholders each message may use, and sample values used to check its length
_SAMPLE = {
    "schemes": "HDFC Large Cap, HDFC Flexi Cap, HDFC ELSS and HDFC Mid Cap",
    "example": "Expense ratio of HDFC Mid Cap Fund?",
    "what": "the launch date or the lock-in period of HDFC ELSS Tax Saver Fund Direct Plan Growth",
    "kinds": "a PAN, a phone number and an account number",
    "max": "300",
}
_ALLOWED = {
    "refusal.out_of_scope": {"schemes"},
    "clarify.no_scheme": {"schemes"},
    "clarify.multiple_schemes": {"schemes"},
    "clarify.empty": {"example"},
    "not_found.fact": {"what"},
    "pii_blocked": {"kinds"},
    "request_invalid": {"max"},
}


def _message(raw: Any, where: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"messages.yaml: {where} must be a non-empty string")
    used = set(_PLACEHOLDER.findall(raw))
    unexpected = used - _ALLOWED.get(where, set())
    if unexpected:
        raise ValueError(f"messages.yaml: {where} uses unknown placeholder(s) {sorted(unexpected)}")
    if _LINKISH.search(raw):
        raise ValueError(
            f"messages.yaml: {where} must not contain a link (a reply's one link is its source)"
        )
    filled = raw.format(**{name: _SAMPLE[name] for name in used})
    if len(split_sentences(filled)) > MAX_SENTENCES:
        raise ValueError(f"messages.yaml: {where} is longer than {MAX_SENTENCES} sentences")
    return raw


def _section(raw: Any, name: str, keys: Sequence[str]) -> dict[str, str]:
    if not isinstance(raw, dict) or set(raw) != set(keys):
        raise ValueError(f"messages.yaml: {name} must have exactly the keys {list(keys)}")
    return {key: _message(raw[key], f"{name}.{key}") for key in keys}


@lru_cache(maxsize=4)
def _load_messages(path: str) -> Messages:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("messages.yaml must be a mapping")
    kinds = raw.get("kinds")
    if not isinstance(kinds, dict) or set(kinds) != set(PII_KINDS):
        raise ValueError(f"messages.yaml: kinds must have exactly the keys {list(PII_KINDS)}")
    ui = raw.get("ui")
    if not isinstance(ui, dict):
        raise ValueError("messages.yaml: ui must be a mapping")
    examples = ui.get("examples")
    if (
        not isinstance(examples, list)
        or len(examples) != 3
        or not all(isinstance(e, str) and e.strip() for e in examples)
    ):
        raise ValueError("messages.yaml: ui.examples must be a list of exactly 3 questions")
    disclaimer = ui.get("disclaimer")
    if disclaimer != DISCLAIMER:
        raise ValueError(f"messages.yaml: ui.disclaimer must be exactly {DISCLAIMER!r}")
    return Messages(
        refusal=_section(raw.get("refusal"), "refusal", ("advice", "performance", "out_of_scope")),
        clarify=_section(raw.get("clarify"), "clarify", ("no_scheme", "multiple_schemes", "empty")),
        not_found=_section(raw.get("not_found"), "not_found", ("generic", "fact")),
        pii_blocked=_message(raw.get("pii_blocked"), "pii_blocked"),
        kinds={key: _message(value, f"kinds.{key}") for key, value in kinds.items()},
        error=_message(raw.get("error"), "error"),
        request_invalid=_message(raw.get("request_invalid"), "request_invalid"),
        rate_limited=_message(raw.get("rate_limited"), "rate_limited"),
        maintenance=_message(raw.get("maintenance"), "maintenance"),
        welcome=_message(ui.get("welcome"), "ui.welcome"),
        examples=tuple(examples),
        disclaimer=disclaimer,
        last_updated=_message(ui.get("last_updated"), "ui.last_updated"),
        network_error=_message(ui.get("network_error"), "ui.network_error"),
        stale_note=_message(ui.get("stale_note"), "ui.stale_note"),
    )


def load_messages(path: Path | None = None) -> Messages:
    """Parse and validate ``config/messages.yaml`` (cached per path)."""
    return _load_messages(str(path or MESSAGES_PATH))


# --- the replies ----------------------------------------------------------------------------


def _join_words(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


@dataclass(frozen=True)
class Composer:
    """Builds each kind of ``ChatResponse``. All of them cite one page and carry its date."""

    corpus: Mapping[str, CorpusInfo]
    links: Links
    messages: Messages
    aliases: Aliases

    def _scheme_names(self) -> str:
        scheme_ids = [s.id for s in SOURCES.values() if s.page_type == "scheme"]
        return _join_words([short_name(source_id) for source_id in scheme_ids])

    def _what(self, missing_facts: Sequence[str], info: CorpusInfo) -> str:
        labels = []
        for key in missing_facts:
            spec = self.aliases.fact_spec(key, info.page_type)
            labels.append(f"the {spec.label.lower()}" if spec else f"the {key.replace('_', ' ')}")
        return f"{_join_words(labels)} of {info.title}"

    def _reply(
        self, kind: str, message: str, info: CorpusInfo | None, debug: dict[str, Any] | None
    ) -> ChatResponse:
        return ChatResponse(
            type=kind,  # type: ignore[arg-type]
            message=message,
            source=SourceRef(title=info.title, url=info.url) if info else None,
            last_updated=info.scraped_at if info else None,
            disclaimer=self.messages.disclaimer,
            debug=debug,
        )

    def answer(
        self,
        text: str,
        source_id: str,
        *,
        missing_facts: Sequence[str] = (),
        debug: dict[str, Any] | None = None,
    ) -> ChatResponse:
        """A grounded answer citing the page its chunks came from. Links and anything past three
        sentences are removed again here, so nothing a model wrote can add a second link."""
        info = self.corpus[source_id]
        message = sanitize_answer(text)
        if not message:
            raise ValueError("an answer needs text")
        if missing_facts:  # some of what was asked is not on the page: say so, in the three
            note = self.messages.not_found["fact"].format(what=self._what(missing_facts, info))
            message = " ".join([*split_sentences(message)[: MAX_SENTENCES - 1], note])
        return self._reply("answer", message, info, debug)

    def refusal(
        self,
        kind: str,
        *,
        scheme_ids: Sequence[str] = (),
        debug: dict[str, Any] | None = None,
    ) -> ChatResponse:
        """A polite refusal. ``kind`` is advice, performance or out_of_scope."""
        text = self.messages.refusal[kind]
        message = text.format(schemes=self._scheme_names()) if "{schemes}" in text else text
        info = self.links.source_for(kind, self.corpus, scheme_ids=scheme_ids)
        return self._reply("refusal", message, info, debug)

    def clarify(
        self, reason: ClarifyReason | str, *, debug: dict[str, Any] | None = None
    ) -> ChatResponse:
        """Ask which scheme (``no_scheme``, ``multiple_schemes``) or for a question (``empty``)."""
        text = self.messages.clarify[reason]
        message = text.format(schemes=self._scheme_names(), example=self.messages.examples[0])
        return self._reply("clarify", message, self.links.source_for("clarify", self.corpus), debug)

    def not_found(
        self,
        *,
        resolved: str | None = None,
        missing_facts: Sequence[str] = (),
        debug: dict[str, Any] | None = None,
    ) -> ChatResponse:
        """The sources do not answer it. Says what was not found when that is known."""
        info = self.links.source_for("not_found", self.corpus, resolved=resolved)
        if missing_facts:
            what = self._what(missing_facts, info)
            message = self.messages.not_found["fact"].format(what=what)
        else:
            message = self.messages.not_found["generic"]
        return self._reply("not_found", message, info, debug)

    def pii_blocked(
        self, kinds: Sequence[str], *, debug: dict[str, Any] | None = None
    ) -> ChatResponse:
        """Refuse a message with personal data, naming the kinds seen and never the values."""
        named = [self.messages.kinds[kind] for kind in kinds if kind in self.messages.kinds]
        message = self.messages.pii_blocked.format(kinds=_join_words(named or ["personal data"]))
        return self._reply("pii_blocked", message, self.links.source_for("pii", self.corpus), debug)

    def error(self, *, debug: dict[str, Any] | None = None) -> ChatResponse:
        """A transport-level failure: the one reply that carries no source."""
        return self._reply("error", self.messages.error, None, debug)

    def failure(self, reason: str, *, max_chars: int = 300) -> ChatResponse:
        """An error the web app gives itself, before or instead of running the pipeline.

        ``reason`` is ``invalid`` (empty or too long a message), ``rate_limited`` or
        ``maintenance`` (no usable index). Like ``error`` it carries no source, and it never
        repeats anything the user sent.
        """
        texts = {
            "invalid": self.messages.request_invalid.format(max=max_chars),
            "rate_limited": self.messages.rate_limited,
            "maintenance": self.messages.maintenance,
        }
        return self._reply("error", texts[reason], None, None)


def make_composer(
    corpus: Mapping[str, CorpusInfo],
    links: Links | None = None,
    messages: Messages | None = None,
    aliases: Aliases | None = None,
) -> Composer:
    """A ``Composer`` over ``corpus`` with the configured links and messages unless given."""
    return Composer(
        corpus=corpus,
        links=links or load_links(),
        messages=messages or load_messages(),
        aliases=aliases or load_aliases(),
    )

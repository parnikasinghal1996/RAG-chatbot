"""Phase 1: polite, allowlisted fetching of the five Groww pages, plus the raw snapshot store.

Rules enforced here (ARCHITECTURE 5.1):
- Only URLs that pass ``assert_allowed`` are requested, including every redirect hop.
- robots.txt is read first: 4xx means allowed, 5xx or a network error aborts, a disallow aborts.
  Matching is RFC 9309 (``*`` and ``$`` wildcards, longest match wins), not ``urllib.robotparser``.
- One request per page. No code path reads ``<a href>`` to navigate.
- Identifiable User-Agent, 20s timeout, up to 2 retries, a pause between sources.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from common.errors import FetchError, RobotsDisallowed, SourceNotAllowed
from config.settings import get_settings
from ingest.sources import ROBOTS_URL, Source, assert_allowed

AGENT_TOKEN = "mf-faq-demo"  # the product token robots.txt groups are matched against
USER_AGENT = f"{AGENT_TOKEN}/0.1 (educational demo; five allowlisted pages only)"
TIMEOUT_S = 20.0
MAX_RETRIES = 2
MAX_REDIRECTS = 3
BACKOFF_S = 1.0
DELAY_S = 2.5  # pause between sources

Sleep = Callable[[float], None]


@dataclass(frozen=True)
class FetchResult:
    status: int
    final_url: str
    html: str
    fetched_at: datetime

    @property
    def ok(self) -> bool:
        return self.status == 200


def make_client() -> httpx.Client:
    return httpx.Client(
        timeout=TIMEOUT_S,
        follow_redirects=False,  # redirects are followed by hand so each hop is checked
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
    )


# --- robots.txt -------------------------------------------------------------------------


@dataclass(frozen=True)
class RobotRule:
    allow: bool
    pattern: str
    regex: re.Pattern[str]


def _compile_pattern(pattern: str) -> re.Pattern[str]:
    """A robots path pattern as a regex: ``*`` matches anything, a trailing ``$`` anchors."""
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(part) for part in body.split("*"))
    return re.compile(regex + ("$" if anchored else ""))


def parse_robots(text: str, agent_token: str = AGENT_TOKEN) -> tuple[RobotRule, ...]:
    """The rules that apply to ``agent_token``: its own group if there is one, else ``*``.

    Implements the wildcard syntax of RFC 9309 that the standard library's
    ``urllib.robotparser`` ignores (groww.in's file uses both ``*`` and ``$``).
    """
    groups: list[tuple[list[str], list[RobotRule]]] = []
    agents: list[str] = []
    rules: list[RobotRule] = []
    in_rules = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        field, value = (part.strip() for part in line.split(":", 1))
        field = field.lower()
        if field == "user-agent":
            if in_rules:  # a user-agent line after rules starts a new group
                groups.append((agents, rules))
                agents, rules, in_rules = [], [], False
            agents.append(value.lower())
        elif field in ("allow", "disallow"):
            in_rules = True
            if value:  # an empty Disallow means "allow everything": no rule to add
                rules.append(RobotRule(field == "allow", value, _compile_pattern(value)))
    if agents or rules:
        groups.append((agents, rules))

    token = agent_token.lower()
    if any(token in group_agents for group_agents, _ in groups):
        wanted = token
    else:
        wanted = "*"
    return tuple(rule for group_agents, group in groups if wanted in group_agents for rule in group)


@dataclass(frozen=True)
class RobotsPolicy:
    rules: tuple[RobotRule, ...] = ()  # no rules (also: robots.txt 4xx) means no restrictions

    def can_fetch(self, url: str) -> bool:
        """The longest matching pattern wins; on a tie, Allow wins; no match means allowed."""
        parts = urlsplit(url)
        target = parts.path or "/"
        if parts.query:
            target += "?" + parts.query
        matching = [rule for rule in self.rules if rule.regex.match(target)]
        if not matching:
            return True
        return max(matching, key=lambda rule: (len(rule.pattern), rule.allow)).allow


def load_robots(client: httpx.Client) -> RobotsPolicy:
    """Read robots.txt. 4xx: allowed. 5xx, other statuses or a network error: abort."""
    try:
        response = client.get(ROBOTS_URL)
    except httpx.HTTPError as exc:
        raise FetchError(
            f"could not read robots.txt ({type(exc).__name__}: {str(exc)[:100]}); "
            "not fetching any page"
        ) from exc
    if 400 <= response.status_code < 500:
        return RobotsPolicy()
    if response.status_code != 200:
        raise FetchError(f"robots.txt returned HTTP {response.status_code}; not fetching any page")
    return RobotsPolicy(parse_robots(response.text))


# --- fetching ---------------------------------------------------------------------------


def _get_following_allowlisted_redirects(
    client: httpx.Client, source: Source
) -> tuple[httpx.Response, str]:
    """GET the source's URL; follow redirects by hand, vetting each target before requesting it.

    A redirect must stay on the same page (a trailing-slash redirect is fine). Landing on a
    different allowlisted page would save the wrong content under this source's id.
    """
    current = source.url
    for _ in range(MAX_REDIRECTS + 1):
        response = client.get(current)
        if not response.is_redirect:
            return response, current
        target = urljoin(current, response.headers["location"])
        landed = assert_allowed(target)  # raises SourceNotAllowed before anything is requested
        if landed.id != source.id:
            raise SourceNotAllowed(
                f"{source.id} redirected to a different page ({landed.id}); not following it"
            )
        current = target
    raise FetchError(f"too many redirects starting from {source.url}")


def fetch_html(
    source: Source,
    client: httpx.Client | None = None,
    *,
    robots: RobotsPolicy | None = None,
    retries: int = MAX_RETRIES,
    sleep: Sleep = time.sleep,
) -> FetchResult:
    """Fetch one allowlisted page.

    Returns the final response whatever its status (callers inspect ``ok``), so a bot-block
    page can be diagnosed. Raises ``SourceNotAllowed`` for a redirect off the allowlist,
    ``RobotsDisallowed`` if robots.txt forbids the page, and ``FetchError`` if the network
    keeps failing.
    """
    assert_allowed(source.url)
    owns_client = client is None
    client = client or make_client()
    try:
        policy = robots or load_robots(client)
        if not policy.can_fetch(source.url):
            raise RobotsDisallowed(f"robots.txt disallows {source.url}; not fetching it")

        last_error: httpx.HTTPError | None = None
        for attempt in range(retries + 1):
            if attempt:
                sleep(BACKOFF_S * attempt)
            try:
                response, final_url = _get_following_allowlisted_redirects(client, source)
            except httpx.HTTPError as exc:
                last_error = exc
                continue
            if response.status_code >= 500 and attempt < retries:
                continue
            return FetchResult(
                status=response.status_code,
                final_url=final_url,
                html=response.text,
                fetched_at=datetime.now(UTC),
            )
        raise FetchError(
            f"{source.url}: {type(last_error).__name__}: {str(last_error)[:100]}"
        ) from last_error
    finally:
        if owns_client:
            client.close()


def fetch_all(
    sources: Iterable[Source],
    client: httpx.Client | None = None,
    *,
    delay_s: float = DELAY_S,
    sleep: Sleep = time.sleep,
) -> Iterator[tuple[Source, FetchResult]]:
    """Fetch sources one at a time, pausing between them; robots.txt is read once."""
    owns_client = client is None
    client = client or make_client()
    try:
        robots = load_robots(client)
        for index, source in enumerate(sources):
            if index:
                sleep(delay_s)
            yield source, fetch_html(source, client, robots=robots, sleep=sleep)
    finally:
        if owns_client:
            client.close()


# --- raw snapshot store -----------------------------------------------------------------


@dataclass(frozen=True)
class RawSnapshot:
    html: str
    captured_on: date
    origin: str  # "fetched" (sidecar present) or "supplied" (HTML saved by hand)
    meta: dict


def raw_path(source_id: str, raw_dir: Path | None = None) -> Path:
    return (raw_dir or get_settings().raw_dir) / f"{source_id}.html"


def _meta_path(source_id: str, raw_dir: Path | None = None) -> Path:
    return (raw_dir or get_settings().raw_dir) / f"{source_id}.meta.json"


def save_raw(source: Source, result: FetchResult, raw_dir: Path | None = None) -> Path:
    """Write the HTML snapshot and a small sidecar recording when and from where it came."""
    path = raw_path(source.id, raw_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.html, encoding="utf-8")
    meta = {
        "source_id": source.id,
        "url": source.url,
        "final_url": result.final_url,
        "status": result.status,
        "fetched_at": result.fetched_at.isoformat(timespec="seconds"),
    }
    _meta_path(source.id, raw_dir).write_text(
        json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return path


def load_raw(source_id: str, raw_dir: Path | None = None) -> RawSnapshot:
    """Read a snapshot. Without a sidecar (HTML saved by hand) the file's mtime is the date."""
    path = raw_path(source_id, raw_dir)
    if not path.is_file():
        raise FileNotFoundError(
            f"no raw snapshot for {source_id!r} at {path}. Run `make load`, or save the page's "
            f"HTML there (view-source, save as 'HTML only') and run `make load OFFLINE=1`."
        )
    html = path.read_text(encoding="utf-8")
    meta_file = _meta_path(source_id, raw_dir)
    if meta_file.is_file():
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        captured = datetime.fromisoformat(meta["fetched_at"]).date()
        return RawSnapshot(html, captured, "fetched", meta)
    captured = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).date()
    return RawSnapshot(html, captured, "supplied", {})

"""Phase 6: fixtures for the browser tests.

    pytest tests/e2e -q -m e2e

A real server (``python -m app.main --no-llm``) on the real index and the real pages, driven by a
real Chromium. The server never has a model, so these tests need no key and no network. They need
the index (``make ingest``) and Playwright (``pip install -r requirements-playwright.txt``; the
cloud sandbox already has the browser). The server's log goes to a file, so the tests can check
what was written to it.

Every page a test opens is watched: a console error, an uncaught exception or a Content-Security-
Policy violation fails the test at the end, unless the test said it expected one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from typing import Any

import pytest

from common.corpus import load_corpus_info
from config.settings import PROJECT_ROOT
from tests.serving import Server, run_server

SCREENS = PROJECT_ROOT / "docs" / "screens"

# Records every Content-Security-Policy violation the page suffers.
CSP_SNIFFER = """
window.__csp = [];
document.addEventListener("securitypolicyviolation", (event) => {
  window.__csp.push(event.violatedDirective + " " + event.blockedURI);
});
"""


@pytest.fixture(scope="session")
def server(tmp_path_factory) -> Iterator[Server]:
    log_path = tmp_path_factory.mktemp("e2e") / "server.log"
    with run_server(
        log_path, hint="The browser tests need the real index: run `make ingest`."
    ) as running:
        yield running


@pytest.fixture(scope="session")
def browser() -> Iterator[Any]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.fail("Playwright is not installed: pip install -r requirements-playwright.txt")
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        try:
            yield chromium
        finally:
            chromium.close()


@pytest.fixture(scope="session")
def corpus_day() -> date:
    """The date of the newest loaded page: the browser's clock is set relative to it, so the
    "may be out of date" note does not depend on when the tests are run."""
    return max(info.scraped_at for info in load_corpus_info().values())


@dataclass
class Watch:
    """What a page did that it should not have, and every request it made."""

    problems: list[str] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)
    allowed: list[str] = field(default_factory=list)

    def expect(self, *fragments: str) -> None:
        """Console messages containing one of these are expected in this test (also those that
        came before this call, while the page was loading)."""
        self.allowed.extend(fragments)

    def record(self, problem: str) -> None:
        self.problems.append(problem)

    def unexpected(self) -> list[str]:
        return [p for p in self.problems if not any(fragment in p for fragment in self.allowed)]

    def made(self, path: str) -> list[str]:
        """The requests to this path (not the whole URL), in order."""
        return [url for url in self.requests if url.split("?")[0].endswith(path)]


@pytest.fixture
def open_page(browser, server, corpus_day) -> Iterator[Callable[..., tuple[Any, Watch]]]:
    """``open_page(width=..., mobile=..., today=..., route=..., url=...)`` -> (page, watch), at the
    page with its welcome rendered. ``route`` is called with the page before it loads, to mock
    replies; ``url`` opens another server's page (the default is the ``server`` fixture's)."""
    contexts: list[Any] = []
    pages: list[tuple[Any, Watch]] = []

    def open_one(
        *,
        width: int = 1440,
        height: int = 900,
        mobile: bool = False,
        scale: float = 1,
        today: date | None = None,
        route: Callable[[Any], None] | None = None,
        ready: bool = True,
        url: str | None = None,
        **context_options: Any,
    ) -> tuple[Any, Watch]:
        context = browser.new_context(
            viewport={"width": width, "height": height},
            device_scale_factor=scale,
            is_mobile=mobile,
            has_touch=mobile,
            locale="en-GB",
            timezone_id="UTC",
            **context_options,
        )
        contexts.append(context)
        page = context.new_page()
        watch = Watch()
        page.on("request", lambda request: watch.requests.append(request.url))
        page.on(
            "console",
            lambda message: (
                message.type in ("error", "warning")
                and watch.record(f"console {message.type}: {message.text}")
            ),
        )
        page.on("pageerror", lambda error: watch.record(f"uncaught: {error}"))
        page.add_init_script(CSP_SNIFFER)
        day = today or corpus_day + timedelta(days=1)
        page.clock.set_fixed_time(datetime.combine(day, clock_time(12, 0), tzinfo=UTC))
        if route is not None:
            route(page)
        page.goto(url or server.url)
        if ready:
            page.wait_for_selector(".chip")
        pages.append((page, watch))
        return page, watch

    yield open_one

    for page, watch in pages:
        try:
            for violation in page.evaluate("window.__csp || []"):
                watch.record(f"Content-Security-Policy violation: {violation}")
        except Exception:  # noqa: BLE001 - the page may have been closed by the test
            pass
    for context in contexts:
        context.close()
    problems = [problem for _, watch in pages for problem in watch.unexpected()]
    assert not problems, "the page misbehaved:\n" + "\n".join(problems)


# What the tests typed, so the last test can check none of it reached the server's log.
TYPED: list[str] = []


def ask(page: Any, text: str) -> None:
    """Type a question and press Enter, the way a person does."""
    TYPED.append(text)
    page.fill("#question", text)
    page.press("#question", "Enter")

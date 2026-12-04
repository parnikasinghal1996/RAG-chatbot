"""Phase 1: polite, allowlisted fetching, robots.txt handling, and the raw snapshot store."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from common.errors import FetchError, RobotsDisallowed, SourceNotAllowed
from ingest import fetch
from ingest.fetch import FetchResult, fetch_all, fetch_html, load_raw, load_robots, save_raw
from ingest.sources import SOURCES, Source

MID = SOURCES["hdfc-mid-cap"]
MID_PATH = "/mutual-funds/hdfc-mid-cap-fund-direct-growth"
ALLOW_ALL = "User-agent: *\nAllow: /\n"
# The rules groww.in served on 2026-12-04 (only the Disallow lines matter here).
REAL_ROBOTS = """User-agent: *
Disallow: /dashboard/
Disallow: /onboarding/
Disallow: /pages/*
Disallow: /v1/api/*
Disallow: /.well-known/
Disallow: /cdn-cgi/
Disallow: /mutual-funds/filter?*
Disallow: /stocks/filter?*
Disallow: /mutual-funds/compare/*
Disallow: /user/
Disallow: /mutual-funds/user/
Disallow: /stocks/positions/
Disallow: /stocks/user/
Disallow: /report/
Disallow: /api/time/server
Allow: /mutual-funds/compare$
"""
# A page body big enough to look real, full of links the fetcher must never follow.
PAGE_HTML = (
    "<html><body>"
    + "".join(f'<a href="https://groww.in/mutual-funds/other-{i}">x</a>' for i in range(20))
    + "</body></html>"
)


def make_site(
    routes: dict[str, object] | None = None,
    robots: httpx.Response | Exception | None = None,
) -> tuple[httpx.Client, list[str]]:
    """A fake groww.in. Routes map a path to a Response/Exception or a list consumed in order."""
    log: list[str] = []
    queues = {
        path: list(item) if isinstance(item, list) else [item]
        for path, item in (routes or {}).items()
    }
    robots = robots if robots is not None else httpx.Response(200, text=ALLOW_ALL)

    def handler(request: httpx.Request) -> httpx.Response:
        log.append(str(request.url))
        assert request.url.host == "groww.in", f"request to a foreign host: {request.url}"
        assert request.headers["user-agent"].startswith("mf-faq-demo/"), "unidentifiable User-Agent"
        item: object
        if request.url.path == "/robots.txt":
            item = robots
        else:
            queue = queues.get(request.url.path)
            if not queue:
                return httpx.Response(404)
            item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item  # type: ignore[return-value]

    client = httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
        headers={"User-Agent": fetch.USER_AGENT},
    )
    return client, log


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def ok_page() -> httpx.Response:
    return httpx.Response(200, text=PAGE_HTML)


# --- robots.txt -------------------------------------------------------------------------


def test_robots_disallow_aborts_and_the_page_is_never_requested():
    client, log = make_site(
        {MID_PATH: ok_page()},
        robots=httpx.Response(200, text="User-agent: *\nDisallow: /mutual-funds/hdfc-mid-cap\n"),
    )
    with pytest.raises(RobotsDisallowed):
        fetch_html(MID, client)
    assert log == ["https://groww.in/robots.txt"]


@pytest.mark.parametrize("status", [403, 404, 410])
def test_robots_4xx_means_allowed(status: int):
    client, log = make_site({MID_PATH: ok_page()}, robots=httpx.Response(status))
    assert fetch_html(MID, client).ok
    assert len(log) == 2


@pytest.mark.parametrize("status", [500, 503, 301, 302])
def test_robots_5xx_or_redirect_aborts_before_any_page(status: int):
    client, log = make_site({MID_PATH: ok_page()}, robots=httpx.Response(status))
    with pytest.raises(FetchError, match="robots.txt"):
        fetch_html(MID, client)
    assert log == ["https://groww.in/robots.txt"]


def test_robots_network_error_aborts():
    client, log = make_site({MID_PATH: ok_page()}, robots=httpx.ConnectError("no route"))
    with pytest.raises(FetchError, match="could not read robots.txt"):
        fetch_html(MID, client)
    assert log == ["https://groww.in/robots.txt"]


def test_the_real_robots_rules_allow_all_five_pages_and_block_compare():
    client, _ = make_site(robots=httpx.Response(200, text=REAL_ROBOTS))
    policy = load_robots(client)
    for source in SOURCES.values():
        assert policy.can_fetch(source.url), source.url
    assert not policy.can_fetch("https://groww.in/mutual-funds/compare/x")
    assert not policy.can_fetch("https://groww.in/user/profile")


# --- redirects and the allowlist --------------------------------------------------------


def test_redirect_off_the_allowlist_is_refused_and_never_requested():
    client, log = make_site(
        {MID_PATH: httpx.Response(301, headers={"location": "https://evil.test/x"})}
    )
    with pytest.raises(SourceNotAllowed):
        fetch_html(MID, client)
    assert log == ["https://groww.in/robots.txt", f"https://groww.in{MID_PATH}"]


def test_redirect_to_a_different_allowlisted_page_is_refused():
    other = "/mutual-funds/hdfc-large-cap-fund-direct-growth"
    client, log = make_site(
        {MID_PATH: httpx.Response(302, headers={"location": other}), other: ok_page()}
    )
    with pytest.raises(SourceNotAllowed, match="different page"):
        fetch_html(MID, client)
    assert not any(url.endswith(other) for url in log)  # the wrong page was never fetched


def test_redirect_to_the_same_page_with_a_trailing_slash_is_followed():
    client, log = make_site(
        {
            MID_PATH: httpx.Response(308, headers={"location": MID_PATH + "/"}),
            MID_PATH + "/": ok_page(),
        }
    )
    result = fetch_html(MID, client)
    assert result.ok and result.final_url == f"https://groww.in{MID_PATH}/"
    assert len(log) == 3


def test_redirect_loop_gives_up():
    client, log = make_site(
        {
            MID_PATH: httpx.Response(302, headers={"location": MID_PATH + "/"}),
            MID_PATH + "/": httpx.Response(302, headers={"location": MID_PATH}),
        }
    )
    with pytest.raises(FetchError, match="too many redirects"):
        fetch_html(MID, client)
    assert len(log) == 1 + fetch.MAX_REDIRECTS + 1


def test_a_source_outside_the_allowlist_is_refused_before_any_request():
    rogue = Source("rogue", "https://groww.in/mutual-funds/some-other-fund", "scheme", "x", "x")
    client, log = make_site()
    with pytest.raises(SourceNotAllowed):
        fetch_html(rogue, client)
    assert log == []


# --- retries ----------------------------------------------------------------------------


def test_503_then_200_retries_once_with_backoff():
    sleeps = Sleeps()
    client, log = make_site({MID_PATH: [httpx.Response(503), ok_page()]})
    result = fetch_html(MID, client, sleep=sleeps)
    assert result.ok
    assert sleeps.calls == [fetch.BACKOFF_S]
    assert sum(url.endswith(MID_PATH) for url in log) == 2


def test_persistent_503_returns_the_last_response_after_three_attempts():
    sleeps = Sleeps()
    client, log = make_site({MID_PATH: httpx.Response(503, text="down")})
    result = fetch_html(MID, client, sleep=sleeps)
    assert result.status == 503 and not result.ok
    assert sleeps.calls == [fetch.BACKOFF_S, fetch.BACKOFF_S * 2]
    assert sum(url.endswith(MID_PATH) for url in log) == 3


def test_a_403_is_returned_without_retrying():
    client, log = make_site({MID_PATH: httpx.Response(403, text="blocked")})
    result = fetch_html(MID, client, sleep=Sleeps())
    assert result.status == 403 and not result.ok
    assert sum(url.endswith(MID_PATH) for url in log) == 1


def test_network_errors_raise_after_retries():
    sleeps = Sleeps()
    client, log = make_site({MID_PATH: httpx.ConnectError("boom")})
    with pytest.raises(FetchError, match="ConnectError"):
        fetch_html(MID, client, sleep=sleeps)
    assert sum(url.endswith(MID_PATH) for url in log) == 1 + fetch.MAX_RETRIES
    assert len(sleeps.calls) == fetch.MAX_RETRIES


# --- fetch_all: one request per page, no crawling ---------------------------------------


def test_fetch_all_makes_exactly_robots_plus_five_requests_and_pauses_between():
    routes = {
        "/mutual-funds/amc/hdfc-mutual-funds": ok_page(),
        "/mutual-funds/hdfc-large-cap-fund-direct-growth": ok_page(),
        "/mutual-funds/hdfc-equity-fund-direct-growth": ok_page(),
        "/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth": ok_page(),
        MID_PATH: ok_page(),
    }
    sleeps = Sleeps()
    client, log = make_site(routes)
    results = list(fetch_all(SOURCES.values(), client, sleep=sleeps))

    assert [source.id for source, _ in results] == list(SOURCES)
    assert all(result.ok for _, result in results)
    assert log == ["https://groww.in/robots.txt"] + [s.url for s in SOURCES.values()]
    assert sleeps.calls == [fetch.DELAY_S] * 4  # between sources, not before the first


def test_fetch_all_reads_robots_once_and_stops_on_disallow():
    client, log = make_site(
        {MID_PATH: ok_page()},
        robots=httpx.Response(200, text="User-agent: *\nDisallow: /mutual-funds/\n"),
    )
    with pytest.raises(RobotsDisallowed):
        list(fetch_all([MID], client, sleep=Sleeps()))
    assert log == ["https://groww.in/robots.txt"]


# --- raw snapshot store -----------------------------------------------------------------


def result_for(html: str = "<html>x</html>") -> FetchResult:
    return FetchResult(
        status=200,
        final_url=MID.url,
        html=html,
        fetched_at=datetime(2026, 12, 4, 10, 30, tzinfo=UTC),
    )


def test_save_and_load_raw_round_trip_with_sidecar(tmp_path: Path):
    path = save_raw(MID, result_for("<html>é₹</html>"), raw_dir=tmp_path)
    assert path == tmp_path / "hdfc-mid-cap.html"
    snapshot = load_raw("hdfc-mid-cap", raw_dir=tmp_path)
    assert snapshot.html == "<html>é₹</html>"
    assert snapshot.captured_on == date(2026, 12, 4)
    assert snapshot.origin == "fetched"
    assert snapshot.meta["final_url"] == MID.url and snapshot.meta["status"] == 200


def test_a_hand_saved_file_without_sidecar_uses_its_modified_date(tmp_path: Path):
    path = tmp_path / "hdfc-elss.html"
    path.write_text("<html>saved by hand</html>", encoding="utf-8")
    stamp = datetime(2026, 11, 20, 12, 0, tzinfo=UTC).timestamp()
    os.utime(path, (stamp, stamp))
    snapshot = load_raw("hdfc-elss", raw_dir=tmp_path)
    assert snapshot.origin == "supplied"
    assert snapshot.captured_on == date(2026, 11, 20)


def test_missing_snapshot_explains_how_to_fix_it(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="make load"):
        load_raw("hdfc-amc", raw_dir=tmp_path)


def test_fetch_result_ok_only_for_200():
    assert result_for().ok
    assert not FetchResult(403, MID.url, "", datetime.now(UTC)).ok


# --- robots.txt matching (RFC 9309; urllib.robotparser ignores the wildcards) -------------


def policy(text: str) -> fetch.RobotsPolicy:
    return fetch.RobotsPolicy(fetch.parse_robots(text))


def can(text: str, path: str) -> bool:
    return policy(text).can_fetch(f"https://groww.in{path}")


def test_star_wildcard_matches_any_suffix():
    rules = "User-agent: *\nDisallow: /mutual-funds/compare/*\n"
    assert not can(rules, "/mutual-funds/compare/x")
    assert not can(rules, "/mutual-funds/compare/a/b")
    assert can(rules, "/mutual-funds/compare")
    assert can(rules, "/mutual-funds/other")


def test_star_in_the_middle_and_query_strings():
    rules = "User-agent: *\nDisallow: /mutual-funds/filter?*\nDisallow: /*-secret\n"
    assert not can(rules, "/mutual-funds/filter?sort=1")
    assert can(rules, "/mutual-funds/filter")  # no query, so the pattern does not match
    assert not can(rules, "/a/b-secret")
    assert not can(rules, "/a/b-secret/more")  # no trailing $, so it matches as a prefix
    assert can(rules, "/a/b-public")


def test_dollar_anchors_the_end_of_the_path():
    rules = "User-agent: *\nDisallow: /private$\n"
    assert not can(rules, "/private")
    assert can(rules, "/private/page")
    assert can(rules, "/privateer")


def test_plain_patterns_are_prefixes():
    rules = "User-agent: *\nDisallow: /user/\n"
    assert not can(rules, "/user/profile")
    assert can(rules, "/users")


def test_longest_match_wins_and_allow_wins_a_tie():
    rules = "User-agent: *\nDisallow: /a/\nAllow: /a/b\n"
    assert can(rules, "/a/b")
    assert can(rules, "/a/b/c")
    assert not can(rules, "/a/c")
    tie = "User-agent: *\nAllow: /page\nDisallow: /page\n"
    assert can(tie, "/page")


def test_a_specific_group_replaces_the_star_group():
    text = "User-agent: *\nDisallow: /\n\nUser-agent: mf-faq-demo\nDisallow: /private/\n"
    assert can(text, "/mutual-funds/x")
    assert not can(text, "/private/y")


def test_consecutive_user_agents_share_one_group_and_other_agents_are_ignored():
    text = (
        "User-agent: otherbot\nUser-agent: mf-faq-demo\nDisallow: /shared/\n\n"
        "User-agent: *\nDisallow: /\n"
    )
    assert not can(text, "/shared/x")
    assert can(text, "/elsewhere")
    only_other = "User-agent: otherbot\nDisallow: /\n"
    assert can(only_other, "/anything")  # no group for us and no star group


def test_empty_disallow_comments_blank_lines_and_field_case():
    text = "# a comment\n\nUSER-AGENT: *  # trailing\nDISALLOW:\nDisallow: /x # why\n"
    assert not can(text, "/x/y")
    assert can(text, "/y")
    assert can("User-agent: *\nDisallow:\n", "/anything")


def test_no_rules_means_allowed_and_garbage_is_ignored():
    assert can("", "/anything")
    assert can("this is not a robots file\n:::\n", "/anything")


def test_real_file_wildcard_rules_are_honoured():
    assert not can(REAL_ROBOTS, "/mutual-funds/compare/x")
    assert can(REAL_ROBOTS, "/mutual-funds/compare")
    assert not can(REAL_ROBOTS, "/mutual-funds/filter?cat=1")
    assert not can(REAL_ROBOTS, "/pages/anything")
    assert not can(REAL_ROBOTS, "/v1/api/x")

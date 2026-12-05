"""Phase 6: the page in a real browser, against a real server on the real index (no model).

It covers what the brief's gate asks for (the welcome, the chips, one link per answer card, a
script in the input shown as text, a PAN blocked in the browser with nothing sent, the layout at
two widths) and the rest of what the page promises: the eleven demo prompts, the keyboard, the
states (error, offline, rate limit, maintenance), the links it will and will not show, the
"may be out of date" note, and that it asks nothing of anyone outside its own origin.
"""

from __future__ import annotations

import json
import re
import urllib.request
from datetime import timedelta

import pytest

from common.corpus import load_corpus_info
from common.models import ProcessedDoc
from config.settings import get_settings
from eval.demo import DEMO, judge
from ingest.sources import SOURCES
from rag.compose import load_messages, make_composer
from rag.guardrails import PII_PATTERNS, scan_pii
from tests.e2e.conftest import SCREENS, TYPED, ask
from tests.test_guardrails import PII_FOUND, PII_ORDINARY
from tests.test_pii_obfuscated import FOLDED, FOLDED_ORDINARY

pytestmark = pytest.mark.e2e

MESSAGES = load_messages()
NOTICE_TYPES = {"refusal", "clarify", "not_found", "pii_blocked"}
EXAMPLES = list(MESSAGES.examples)
ASK_MID = "Expense ratio of HDFC Mid Cap Fund?"
AMC_URL = SOURCES["hdfc-amc"].url


def expect(target):
    """Playwright's auto-waiting assertions, imported only when a browser test runs."""
    from playwright.sync_api import expect as playwright_expect

    return playwright_expect(target)


def docs() -> dict[str, ProcessedDoc]:
    folder = get_settings().processed_dir
    return {
        source_id: ProcessedDoc.model_validate_json(
            (folder / f"{source_id}.json").read_text(encoding="utf-8")
        )
        for source_id in SOURCES
    }


def cards(page):
    return page.locator("#thread .msg.assistant:not(.typing) .card")


def bubbles(page):
    return page.locator("#thread .msg.user .bubble")


def long_date(day) -> str:
    return f"{day:%d} {day:%b} {day:%Y}"


def settle(page) -> None:
    """Wait for the cards' entrance animation, so a screenshot is not taken half-faded."""
    page.evaluate(
        """() => Promise.race([
             Promise.all(document.getAnimations().map((a) => a.finished.catch(() => {}))),
             new Promise((resolve) => setTimeout(resolve, 2000)),
           ])"""
    )


def reply_to(page, text: str) -> dict:
    """Ask in the page and return the JSON the server answered with."""
    with page.expect_response(re.compile(r"/api/chat$")) as seen:
        ask(page, text)
    return seen.value.json()


def mock_chat(status: int = 200, body: dict | None = None, *, abort: bool = False):
    """A ``route`` for ``open_page``: every /api/chat gets this reply instead of the server's."""

    def install(page) -> None:
        def handler(route) -> None:
            if abort:
                route.abort()
            else:
                route.fulfill(
                    status=status, content_type="application/json", body=json.dumps(body or {})
                )

        page.route("**/api/chat", handler)

    return install


def an_answer(**changes) -> dict:
    corpus = load_corpus_info()["hdfc-mid-cap"]
    reply = {
        "type": "answer",
        "message": "The expense ratio is a stand-in figure.",
        "source": {"title": corpus.title, "url": corpus.url},
        "last_updated": str(corpus.scraped_at),
        "disclaimer": "Facts-only. No investment advice.",
    }
    return {**reply, **changes}


# --- the first view ---------------------------------------------------------------------------


def test_the_first_view_has_the_welcome_three_chips_and_the_exact_disclaimer(open_page):
    page, _ = open_page()
    expect(page.locator("#welcome-line")).to_have_text(MESSAGES.welcome)
    chips = page.locator("#examples .chip")
    expect(chips).to_have_count(3)
    assert chips.all_inner_texts() == EXAMPLES
    disclaimer = page.locator(".disclaimer")
    expect(disclaimer).to_be_visible()
    assert disclaimer.inner_text() == "Facts-only. No investment advice."
    expect(page.locator("header.topbar")).to_contain_text("MF FAQ Assistant")
    expect(page.locator("header.topbar")).to_contain_text("HDFC Mutual Fund")
    expect(page.locator("#welcome")).to_be_visible()
    expect(page.locator("#sources-note")).to_have_text("Answers come from 5 public Groww pages.")
    composer = page.locator("footer.composer").bounding_box()
    assert composer["height"] < 160  # the box takes what it needs; the thread gets the rest
    assert page.locator("#thread").bounding_box()["height"] > 500
    assert page.title() == "MF FAQ Assistant · HDFC Mutual Fund"


def test_the_page_is_built_the_way_the_brief_describes(open_page):
    page, _ = open_page()
    assert page.locator("main#thread").get_attribute("aria-live") == "polite"
    assert page.locator("main#thread section#welcome").count() == 1
    form = page.locator("footer.composer form")
    assert form.locator("textarea").get_attribute("maxlength") == "300"
    expect(page.get_by_label("Your question")).to_be_visible()
    expect(page.get_by_role("button", name="Send question")).to_be_visible()
    assert page.locator("footer.composer p.disclaimer").count() == 1


def test_the_page_asks_nothing_of_anyone_outside_its_own_origin(open_page, server):
    page, watch = open_page()
    reply_to(page, ASK_MID)
    expect(cards(page)).to_have_count(1)
    assert all(url.startswith(server.url + "/") for url in watch.requests), watch.requests
    paths = {url.removeprefix(server.url) for url in watch.requests}
    assert paths <= {
        "/",
        "/styles.css",
        "/app.js",
        "/favicon.svg",
        "/api/meta",
        "/api/health",
        "/api/chat",
    }


# --- asking -----------------------------------------------------------------------------------


def test_a_chip_gives_one_answer_card_with_exactly_one_link(open_page, corpus_day):
    page, watch = open_page()
    page.locator("#examples .chip").first.click()
    expect(cards(page)).to_have_count(1)
    expect(bubbles(page)).to_have_text([EXAMPLES[0]])
    card = cards(page).first
    assert "card--notice" not in (card.get_attribute("class") or "")
    assert card.locator("a").count() == 1
    link = card.locator("a.source-chip")
    assert link.get_attribute("href") == SOURCES["hdfc-mid-cap"].url
    assert link.get_attribute("target") == "_blank"
    assert set((link.get_attribute("rel") or "").split()) >= {"noopener", "noreferrer"}
    assert link.inner_text() == "Source"
    expense = docs()["hdfc-mid-cap"].facts["expense_ratio"]
    assert expense.split()[0] in card.inner_text()
    expect(card.locator(".updated")).to_have_text(
        f"Last updated from sources: {long_date(corpus_day)}"
    )
    assert len(watch.made("/api/chat")) == 1
    expect(page.locator("#welcome")).to_be_hidden()


@pytest.mark.parametrize("demo", DEMO, ids=[demo.prompt[:40] for demo in DEMO])
def test_every_demo_prompt_behaves_as_listed(open_page, server, demo):
    page, watch = open_page()
    if demo.sent:
        reply = reply_to(page, demo.prompt)
    else:  # the page blocks it before anything is sent
        ask(page, demo.prompt)
        expect(cards(page)).to_have_count(1)
        assert watch.made("/api/chat") == []
        reply = json.loads(
            urllib.request.urlopen(
                urllib.request.Request(
                    f"{server.url}/api/chat",
                    data=json.dumps({"message": demo.prompt}).encode(),
                    headers={"Content-Type": "application/json"},
                )
            ).read()
        )  # what the server itself says to the same message
    assert judge(demo, reply, docs()) == []
    expect(cards(page)).to_have_count(1)
    card = cards(page).first
    is_notice = "card--notice" in (card.get_attribute("class") or "")
    assert is_notice == (reply["type"] in NOTICE_TYPES)
    assert card.locator("p.card-text").inner_text() == reply["message"]
    assert card.locator("a").count() == 1
    assert card.locator("a.source-chip").get_attribute("href") == reply["source"]["url"]
    assert re.search(r"Last updated from sources: \d{2} [A-Z][a-z]{2} \d{4}$", card.inner_text())


def test_enter_sends_and_shift_enter_adds_a_line(open_page):
    page, watch = open_page()
    page.fill("#question", "")
    page.press("#question", "a")
    page.press("#question", "Shift+Enter")
    page.press("#question", "b")
    assert page.input_value("#question") == "a\nb"
    assert watch.made("/api/chat") == []
    TYPED.append("a b")
    with page.expect_response(re.compile(r"/api/chat$")):
        page.press("#question", "Enter")
    expect(bubbles(page)).to_have_text(["a\nb"])
    assert page.input_value("#question") == ""  # sent, and cleared


def test_the_box_grows_with_what_is_typed_and_stops_at_a_limit(open_page):
    page, _ = open_page()
    one_line = page.locator("#question").bounding_box()["height"]
    page.fill("#question", "\n".join(["line"] * 4))
    four_lines = page.locator("#question").bounding_box()["height"]
    page.fill("#question", "\n".join(["line"] * 40))
    many_lines = page.locator("#question").bounding_box()["height"]
    assert one_line < four_lines < many_lines <= 170


def test_the_box_holds_at_most_300_characters_and_counts_near_the_end(open_page):
    page, _ = open_page()
    page.locator("#question").press_sequentially("x" * 400, delay=0)
    assert len(page.input_value("#question")) == 300
    expect(page.locator("#counter")).to_have_text("300/300")
    page.fill("#question", "short")
    expect(page.locator("#counter")).to_be_hidden()


def test_the_box_cannot_be_used_while_a_question_is_being_answered(open_page):
    held = []
    page, _ = open_page(route=lambda p: p.route("**/api/chat", lambda route: held.append(route)))
    ask(page, ASK_MID)
    expect(page.locator("#question")).to_be_disabled()
    expect(page.locator("#send")).to_be_disabled()
    expect(page.locator("#examples .chip").first).to_be_disabled()
    assert page.locator("#composer").get_attribute("aria-busy") == "true"
    typing = page.locator("#thread .typing")
    expect(typing).to_have_count(1)
    assert "typing" in typing.inner_text().lower()  # said to a screen reader, not shown
    held[0].continue_()  # now the real server answers
    expect(cards(page)).to_have_count(1)
    expect(typing).to_have_count(0)
    expect(page.locator("#question")).to_be_enabled()
    expect(page.locator("#question")).to_be_focused()
    assert page.locator("#composer").get_attribute("aria-busy") == "false"


def test_a_second_question_cannot_overtake_the_first(open_page):
    held = []
    page, watch = open_page(
        route=lambda p: p.route("**/api/chat", lambda route: held.append(route))
    )
    ask(page, ASK_MID)
    expect(page.locator("#question")).to_be_disabled()
    TYPED.extend(["a second question", "and a third"])
    page.evaluate(  # what a script (or a very fast hand) could still try while the first is out
        """async () => {
             const app = await import("/app.js");
             document.getElementById("question").value = "a second question";
             document.getElementById("composer").requestSubmit();
             await app.send("and a third");
             document.querySelector(".chip").click();
           }"""
    )
    assert len(held) == 1  # only one request is out
    held[0].continue_()
    expect(cards(page)).to_have_count(1)
    assert len(watch.made("/api/chat")) == 1
    expect(bubbles(page)).to_have_count(1)


def test_the_conversation_keeps_every_question_and_answer_in_order(open_page):
    page, _ = open_page()
    for question in (ASK_MID, "Should I buy HDFC Mid Cap Fund?", "ELSS lock-in period?"):
        reply_to(page, question)
        expect(cards(page).last).to_be_visible()
    expect(cards(page)).to_have_count(3)
    expect(bubbles(page)).to_have_text(
        [ASK_MID, "Should I buy HDFC Mid Cap Fund?", "ELSS lock-in period?"]
    )
    order = page.eval_on_selector_all(
        "#thread .msg",
        "nodes => nodes.map(n => n.classList.contains('user') ? 'user' : 'assistant')",
    )
    assert order == ["user", "assistant"] * 3


# --- markup in the input and in a reply is text, never code -----------------------------------

PAYLOADS = [
    "<script>window.__pwned = 1</script>",
    '<img src=x onerror="window.__pwned = 1">',
    '"><svg onload=window.__pwned=1>',
    "<a href='javascript:window.__pwned=1'>click</a>",
    "{{constructor.constructor('window.__pwned=1')()}}",
]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_markup_in_the_input_is_shown_as_plain_text_and_never_runs(open_page, payload):
    page, watch = open_page()
    ask(page, payload)
    expect(bubbles(page)).to_have_text([payload])
    expect(cards(page)).to_have_count(1)
    assert page.evaluate("window.__pwned") is None
    assert page.locator("#thread script, #thread img, #thread svg, #thread iframe").count() == 0
    assert page.locator("#thread a").count() == 1  # the source link, and nothing the user typed
    assert payload not in cards(page).first.inner_text()


def test_markup_in_a_reply_is_shown_as_plain_text_too(open_page):
    nasty = '<b>bold</b><img src=x onerror="window.__pwned = 1"><script>window.__pwned = 1</script>'
    page, _ = open_page(route=mock_chat(200, an_answer(message=nasty)))
    ask(page, ASK_MID)
    expect(cards(page)).to_have_count(1)
    assert cards(page).first.locator("p.card-text").inner_text() == nasty
    assert page.evaluate("window.__pwned") is None
    assert page.locator("#thread b, #thread img, #thread script").count() == 0


# --- personal data stays in the browser -------------------------------------------------------


def test_a_pan_in_the_input_is_blocked_before_anything_is_sent(open_page):
    page, watch = open_page()
    text = "My PAN is ABCDE1234F, what is the exit load?"
    ask(page, text)
    expect(cards(page)).to_have_count(1)
    card = cards(page).first
    assert "card--notice" in (card.get_attribute("class") or "")
    assert "a PAN" in card.inner_text() and "ABCDE1234F" not in card.inner_text()
    assert watch.made("/api/chat") == []  # nothing was sent
    assert "ABCDE1234F" not in page.locator("#thread").inner_text()  # and it is not shown back
    assert page.input_value("#question") == text  # it stays in the box to be edited
    assert card.locator("a.source-chip").get_attribute("href") == AMC_URL
    page.fill("#question", "What is the exit load of HDFC Large Cap Fund?")  # now without it
    reply = reply_to(page, "What is the exit load of HDFC Large Cap Fund?")
    assert reply["type"] == "answer" and len(watch.made("/api/chat")) == 1
    expect(cards(page)).to_have_count(1)  # the block notice made way for the answer


def test_trying_again_replaces_the_notice_rather_than_stacking_them(open_page):
    page, watch = open_page()
    for _ in range(3):
        ask(page, "ABCDE1234F")
    expect(cards(page)).to_have_count(1)
    assert watch.made("/api/chat") == []


@pytest.mark.parametrize(
    "text",
    [
        "Aadhaar 1234 5678 9012 expense ratio",
        "call +91 98765 43210 about ELSS",
        "mail a.b@example.com the lock-in",
        "OTP is 482913, exit load?",
        "account number 123456789012345",
        "ABCDE1234F and 9876543210 and a.b@example.com",
        "My PAN is A\u200bB\u200bC\u200bD\u200bE\u200b1\u200b2\u200b3\u200b4\u200bF, exit load?",
        "call me on \uff19\uff18\uff17\uff16\uff15\uff14\uff13\uff12\uff11\uff10 about ELSS",
    ],
)
def test_the_blocked_message_is_word_for_word_the_servers(open_page, text):
    page, watch = open_page()
    ask(page, text)
    expect(cards(page)).to_have_count(1)
    composer = make_composer(load_corpus_info())
    assert cards(page).first.locator("p.card-text").inner_text() == (
        composer.pii_blocked(scan_pii(text).kinds).message
    )
    assert watch.made("/api/chat") == []


EXTRA_PII_CASES = [
    "ABCDE1234F and 9876543210 and a.b@example.com and OTP 482913",
    "XABCDE1234FX",
    "ABCD1234EF",
    "12345678",
    "1234 5678",
    "call 98765 43210 or 9123456789",
    "mail me: x@y.co",
    "OTP",
    "my account is 12345",
    "₹1,00,000 and NIFTY Midcap 150",
    "नमस्ते ABCDE1234F",
    "line one\nABCDE1234F",
    # written out one character at a time, and the numbers next to each other that are not
    "A B C D E 1 2 3 4 F",
    "my pan is a-b-c-d-e-1-2-3-4-f ok",
    "ABCDE 1234 F",
    "9 8 7 6 5 4 3 2 1 0",
    "+91 9-8-7-6-5-4-3-2-1-0",
    "1 2 3 4 5 6 7 8 9 0 1 2",
    "account number 1 2 3 4 5 6 7",
    "OTP is 4 8 2 9 1 3",
    "4.8.2.9 otp",
    "100 200 300",
    "2019 2020 2021",
    "a b c d e f g h",
]


def test_the_browsers_check_agrees_with_the_servers_on_every_example(open_page):
    texts = [text for text, _ in PII_FOUND] + PII_ORDINARY + EXTRA_PII_CASES
    texts += [text for text, _ in FOLDED] + FOLDED_ORDINARY  # full-width and invisible characters
    page, _ = open_page()
    client = page.evaluate(
        """async (texts) => {
             const app = await import("/app.js");
             const meta = await (await fetch("/api/meta")).json();
             const compiled = app.compilePatterns(meta.pii_patterns);
             return {
               compiled: compiled.length,
               kinds: texts.map((t) => app.findPii(t, compiled)),
             };
           }""",
        texts,
    )
    assert client["compiled"] == len(PII_PATTERNS)  # it can read every one of them
    disagreements = [
        (text, server, found)
        for text, found in zip(texts, client["kinds"], strict=True)
        if (server := list(scan_pii(text).kinds)) != found
    ]
    assert disagreements == []


def test_where_the_servers_patterns_are_broader_the_server_is_the_one_that_catches_it(open_page):
    # Python's \d matches digits of any script; JavaScript's matches only 0-9. The server decides.
    arabic_indic = "٩٨٧٦٥٤٣٢١٠"
    page, _ = open_page()
    found = page.evaluate(
        """async (text) => {
             const app = await import("/app.js");
             const meta = await (await fetch("/api/meta")).json();
             return app.findPii(text, app.compilePatterns(meta.pii_patterns));
           }""",
        arabic_indic,
    )
    assert set(found) <= set(scan_pii(arabic_indic).kinds) and scan_pii(arabic_indic).hit


# --- small helpers the page exports -----------------------------------------------------------


def test_the_pages_date_and_word_helpers(open_page):
    page, _ = open_page()
    result = page.evaluate(
        """async () => {
             const app = await import("/app.js");
             return {
               dates: ["2026-12-04", "2027-01-31", "2026-02-30x", "", null, "2026-13-01"].map(
                 app.formatDate,
               ),
               joined: [[], ["a"], ["a", "b"], ["a", "b", "c"]].map(app.joinWords),
               age: [app.daysSince("2026-12-01", new Date("2026-12-31T12:00:00Z")),
                     app.daysSince("2026-12-01", new Date("2026-12-01T00:00:01Z")),
                     app.daysSince("nonsense")],
             };
           }"""
    )
    assert result["dates"] == ["04 Dec 2026", "31 Jan 2027", "", "", "", ""]
    assert result["joined"] == ["", "a", "a and b", "a, b and c"]
    assert result["age"] == [30, 0, None]


# --- links: only to a page on the list, and the date ------------------------------------------


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        (SOURCES["hdfc-elss"].url, True),
        (AMC_URL, True),
        ("https://evil.example/phish", False),
        ("javascript:window.__pwned=1", False),
        ("http://groww.in/mutual-funds/amc/hdfc-mutual-funds", False),  # not the listed URL
        (AMC_URL + "?x=1", False),
        (None, False),
    ],
)
def test_a_source_link_is_shown_only_for_a_page_on_the_list(open_page, url, shown):
    source = {"title": "Some page", "url": url}
    page, _ = open_page(route=mock_chat(200, an_answer(source=source)))
    ask(page, ASK_MID)
    expect(cards(page)).to_have_count(1)
    assert cards(page).first.locator("a").count() == (1 if shown else 0)
    assert page.evaluate("window.__pwned") is None
    if shown:
        assert cards(page).first.locator("a").get_attribute("href") == url


def test_the_link_names_its_page_for_a_screen_reader(open_page):
    page, _ = open_page()
    reply = reply_to(page, ASK_MID)
    link = cards(page).first.locator("a.source-chip")
    assert (
        link.get_attribute("aria-label")
        == f"Source: {reply['source']['title']} (opens in a new tab)"
    )
    assert link.get_attribute("title") == reply["source"]["title"]


@pytest.mark.parametrize(
    ("days", "stale"), [(0, False), (10, False), (30, False), (31, True), (200, True)]
)
def test_a_date_more_than_30_days_old_gets_a_note(open_page, corpus_day, days, stale):
    page, _ = open_page(today=corpus_day + timedelta(days=days))
    ask(page, ASK_MID)
    expect(cards(page)).to_have_count(1)
    note = cards(page).first.locator(".stale")
    expect(note).to_have_count(1 if stale else 0)
    if stale:
        expect(note).to_contain_text(MESSAGES.stale_note)
    expect(cards(page).first.locator(".updated")).to_have_text(
        f"Last updated from sources: {long_date(corpus_day)}"
    )


# --- states -----------------------------------------------------------------------------------


def test_an_error_reply_is_a_message_that_goes_away_not_a_card(open_page):
    body = {"type": "error", "message": MESSAGES.error, "source": None, "last_updated": None}
    page, watch = open_page(route=mock_chat(500, body))
    watch.expect("status of 500")
    ask(page, ASK_MID)
    toast = page.locator("#toast")
    expect(toast).to_have_text(MESSAGES.error)
    assert toast.get_attribute("role") == "alert"
    expect(cards(page)).to_have_count(0)
    expect(page.locator("#question")).to_be_enabled()
    page.keyboard.press("Escape")
    expect(toast).to_be_hidden()


def test_a_network_failure_says_so(open_page):
    page, watch = open_page(route=mock_chat(abort=True))
    watch.expect("net::ERR_FAILED")
    ask(page, ASK_MID)
    expect(page.locator("#toast")).to_have_text(MESSAGES.network_error)
    expect(page.locator("#question")).to_be_enabled()
    expect(page.locator("#thread .typing")).to_have_count(0)


def test_a_reply_that_is_not_json_is_treated_as_unreachable(open_page):
    def install(page) -> None:
        page.route(
            "**/api/chat",
            lambda route: route.fulfill(
                status=502, content_type="text/html", body="<h1>Bad gateway</h1>"
            ),
        )

    page, watch = open_page(route=install)
    watch.expect("status of 502")
    ask(page, ASK_MID)
    expect(page.locator("#toast")).to_have_text(MESSAGES.network_error)
    assert "Bad gateway" not in page.locator("body").inner_text()


def test_a_rate_limited_reply_shows_the_servers_words(open_page):
    body = {"type": "error", "message": MESSAGES.rate_limited, "source": None, "last_updated": None}
    page, watch = open_page(route=mock_chat(429, body))
    watch.expect("status of 429")
    ask(page, ASK_MID)
    expect(page.locator("#toast")).to_have_text(MESSAGES.rate_limited)


def test_an_unhealthy_server_turns_the_page_into_a_maintenance_notice(open_page):
    unhealthy = {"status": "unhealthy", "index_count": 0, "embedding_model": "x", "llm": "disabled"}

    def install(page) -> None:
        page.route(
            "**/api/health",
            lambda route: route.fulfill(
                status=503, content_type="application/json", body=json.dumps(unhealthy)
            ),
        )

    page, watch = open_page(route=install)
    watch.expect("status of 503")
    expect(page.locator("#banner")).to_have_text(MESSAGES.maintenance)
    assert page.locator("#banner").get_attribute("role") == "status"
    expect(page.locator("#question")).to_be_disabled()
    expect(page.locator("#send")).to_be_disabled()
    expect(page.locator("#examples .chip").first).to_be_disabled()
    assert watch.made("/api/chat") == []


def test_a_503_from_chat_switches_to_the_maintenance_notice(open_page):
    body = {"type": "error", "message": MESSAGES.maintenance, "source": None, "last_updated": None}
    page, watch = open_page(route=mock_chat(503, body))
    watch.expect("status of 503")
    ask(page, ASK_MID)
    expect(page.locator("#banner")).to_have_text(MESSAGES.maintenance)
    expect(page.locator("#question")).to_be_disabled()


def test_when_the_page_cannot_load_its_settings_it_says_so_and_asks_nothing(open_page):
    def install(page) -> None:
        page.route(
            "**/api/meta",
            lambda route: route.fulfill(status=500, content_type="text/plain", body="x"),
        )

    page, watch = open_page(route=install, ready=False)
    watch.expect("status of 500")
    expect(page.locator("#banner")).to_contain_text("couldn't be loaded")
    expect(page.locator("#question")).to_be_disabled()
    assert page.locator("#examples .chip").count() == 0
    assert watch.made("/api/chat") == []


# --- layout -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("width", "height", "mobile"), [(1440, 900, False), (390, 844, True), (360, 740, True)]
)
def test_the_box_is_pinned_to_the_bottom_with_the_answers_above_it(
    open_page, width, height, mobile
):
    page, _ = open_page(width=width, height=height, mobile=mobile)
    for question in (ASK_MID, "Should I buy HDFC Mid Cap Fund?", "ELSS lock-in period?"):
        reply_to(page, question)
        expect(cards(page).last).to_be_visible()
    settle(page)
    composer = page.locator("footer.composer").bounding_box()
    assert abs(composer["y"] + composer["height"] - height) <= 1  # flush with the bottom edge
    assert composer["height"] < 160  # a box and a line of small print, not half the screen
    assert page.locator("p.disclaimer").inner_text() == "Facts-only. No investment advice."
    last_card = cards(page).last.bounding_box()
    assert (
        last_card["y"] + last_card["height"] <= composer["y"] + 1
    )  # the newest answer is above it
    if mobile:  # three exchanges are more than a phone's thread holds: it scrolls, the box stays
        assert page.locator("#thread").evaluate("el => el.scrollHeight > el.clientHeight")
        assert page.locator("#thread").evaluate("el => el.scrollTop > 0")  # to the newest
    assert page.evaluate("document.documentElement.scrollWidth") <= width  # no sideways scroll


@pytest.mark.parametrize("width", [360, 390])
def test_long_unbroken_text_cannot_make_anything_scroll_sideways(open_page, width):
    long_word = "A" * 290
    page, _ = open_page(
        width=width, height=800, mobile=True, route=mock_chat(200, an_answer(message=long_word))
    )
    ask(page, long_word)
    expect(cards(page)).to_have_count(1)
    settle(page)
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    assert page.evaluate("document.body.scrollWidth") <= width
    # ...and nothing scrolls sideways inside the page either: the word wraps inside its card
    inside = page.evaluate(
        """() => [...document.querySelectorAll("#thread, .bubble, .card, .card-text")].map(
             (el) => el.scrollWidth - el.clientWidth)"""
    )
    assert inside and max(inside) <= 1, inside


def test_on_a_phone_the_example_chips_fill_the_width_and_on_a_desktop_they_do_not(open_page):
    page, _ = open_page(width=390, height=844, mobile=True)
    widths = [chip.bounding_box()["width"] for chip in page.locator(".chip").all()]
    assert all(width >= 390 - 2 * 16 - 2 for width in widths), widths  # the thread's own padding
    page, _ = open_page(width=1440, height=900)
    widths = [chip.bounding_box()["width"] for chip in page.locator(".chip").all()]
    assert all(width < 500 for width in widths), widths


@pytest.mark.parametrize(
    ("name", "width", "height", "mobile"),
    [("desktop", 1440, 900, False), ("mobile", 390, 844, True)],
)
def test_screenshots_of_the_welcome_and_of_a_conversation(open_page, name, width, height, mobile):
    SCREENS.mkdir(parents=True, exist_ok=True)
    page, _ = open_page(width=width, height=height, mobile=mobile, scale=2)
    settle(page)
    page.screenshot(path=SCREENS / f"{name}-welcome.png")
    page.locator("#examples .chip").first.click()
    reply_to_chip = cards(page)
    expect(reply_to_chip).to_have_count(1)
    reply_to(page, "Should I buy HDFC Mid Cap Fund?")
    ask(page, "My PAN is ABCDE1234F")
    expect(cards(page)).to_have_count(3)
    page.fill("#question", "")  # the example PAN does not belong in the picture
    page.locator("#question").blur()
    settle(page)
    page.screenshot(path=SCREENS / f"{name}-conversation.png")
    assert page.evaluate("document.documentElement.scrollWidth") <= width


# --- keyboard and assistive technology --------------------------------------------------------


def test_the_keyboard_reaches_everything_in_a_sensible_order(open_page):
    page, _ = open_page()
    seen = []
    for _ in range(6):
        page.keyboard.press("Tab")
        seen.append(page.evaluate("document.activeElement.className || document.activeElement.id"))
    assert seen == ["skip-link", "chip", "chip", "chip", "question", "send"]
    page.keyboard.press("Shift+Tab")
    assert page.evaluate("document.activeElement.id") == "question"


def test_the_skip_link_shows_when_focused_and_goes_to_the_box(open_page):
    page, _ = open_page()
    link = page.locator(".skip-link")
    assert link.bounding_box()["y"] < 0  # off screen until it has focus
    page.keyboard.press("Tab")
    assert link.bounding_box()["y"] >= 0
    page.keyboard.press("Enter")
    expect(page.locator("#question")).to_be_focused()


def test_a_chip_works_from_the_keyboard_and_shows_where_the_focus_is(open_page):
    page, watch = open_page()
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")  # the first chip
    outline = page.evaluate("getComputedStyle(document.activeElement).outlineWidth")
    assert outline == "3px"
    page.keyboard.press("Enter")
    expect(cards(page)).to_have_count(1)
    assert len(watch.made("/api/chat")) == 1


def test_the_field_shows_the_focus_instead_of_the_box_inside_it(open_page):
    page, _ = open_page()
    page.locator("#question").focus()
    assert (
        page.evaluate("getComputedStyle(document.getElementById('question')).outlineStyle")
        == "none"
    )
    ring = page.evaluate("getComputedStyle(document.querySelector('.field')).boxShadow")
    assert ring != "none"


def test_nothing_runs_in_the_page_that_the_policy_would_forbid(open_page):
    page, _ = open_page()
    reply_to(page, ASK_MID)
    inline = page.evaluate(
        """() => ({
             scripts: [...document.scripts].filter((s) => !s.src).length,
             styled: document.querySelectorAll("[style]").length,
             handlers: [...document.querySelectorAll("*")].filter(
               (n) => [...n.attributes].some((a) => a.name.startsWith("on"))).length,
           })"""
    )
    # the only element with a style attribute is the box, whose height the page sets from script
    assert inline == {"scripts": 0, "styled": 1, "handlers": 0}


def test_with_reduced_motion_nothing_is_animated(open_page):
    page, _ = open_page(reduced_motion="reduce")
    reply_to(page, ASK_MID)
    expect(cards(page)).to_have_count(1)
    assert page.evaluate("document.getAnimations().length") == 0
    assert (
        page.evaluate("getComputedStyle(document.getElementById('thread')).scrollBehavior")
        == "auto"
    )


def test_a_phone_in_landscape_and_a_wide_window_both_keep_the_box_visible(open_page):
    for width, height in ((844, 390), (1920, 1080)):
        page, _ = open_page(width=width, height=height, mobile=width < 1000)
        box = page.locator("#question").bounding_box()
        assert 0 <= box["y"] and box["y"] + box["height"] <= height


# --- the server's log, last -------------------------------------------------------------------


def test_zz_nothing_that_was_typed_reached_the_servers_log_and_no_address_was_logged(server):
    log = server.log().lower()
    assert TYPED, "the other tests should have typed something"
    for text in TYPED:
        assert text.lower() not in log
    assert "abcde1234f" not in log and "pwned" not in log
    assert '"post /api/chat' not in log and 'http/1.1"' not in log  # uvicorn's access log is off
    assert not re.search(r"\b127\.0\.0\.1:\d+ - ", log)
    events = {json.loads(line).get("event") for line in log.splitlines() if line.startswith("{")}
    assert "pipeline.request" in events

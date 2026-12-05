"""Phase 7: two of the failure drills in a real browser (the others: tests/test_failure_drills.py).

* No Groq key: the server every browser test uses has none. The page answers from the stored facts,
  and the server says it is running without a model.
* No index: a second real server whose index folder is not there, as while ``make embed`` rebuilds
  it. The page turns into a maintenance notice and asks nothing of the chat endpoint.
"""

from __future__ import annotations

import http.client
import json
from collections.abc import Iterator

import pytest

from rag.compose import load_messages
from tests.serving import Server, run_server

pytestmark = pytest.mark.e2e

MESSAGES = load_messages()
ASK_MID = "Expense ratio of HDFC Mid Cap Fund?"


def expect(target):
    """Playwright's auto-waiting assertions, imported only when a browser test runs."""
    from playwright.sync_api import expect as playwright_expect

    return playwright_expect(target)


@pytest.fixture(scope="module")
def rebuilding(tmp_path_factory) -> Iterator[Server]:
    """A real server with no index: its folder does not exist."""
    folder = tmp_path_factory.mktemp("rebuilding")
    # no Chroma index, and no serving index either: whichever backend the run uses finds nothing
    nowhere = {"CHROMA_PATH": str(folder / "chroma"), "SERVING_DIR": str(folder / "serving")}
    with run_server(folder / "server.log", env=nowhere, expect='"unhealthy"') as running:
        yield running


# --- no key ------------------------------------------------------------------------------------


def test_without_a_groq_key_the_page_answers_from_the_stored_facts(open_page, server):
    health = server.get("/api/health")
    assert health[0] == 200 and health[1]["status"] == "degraded" and health[1]["llm"] == "disabled"
    page, _ = open_page()
    expect(page.locator("#banner")).to_be_hidden()  # a missing model is not the page's concern
    with page.expect_response(lambda r: r.url.endswith("/api/chat")) as seen:
        page.locator("#examples .chip").first.click()
    reply = seen.value.json()
    assert reply["type"] == "answer" and reply["source"]["url"].startswith("https://groww.in/")
    card = page.locator("#thread .msg.assistant:not(.typing) .card").first
    expect(card).to_contain_text(reply["message"])
    expect(card.locator(".updated")).to_contain_text("Last updated from sources:")


# --- no index ----------------------------------------------------------------------------------


def test_with_no_index_the_page_is_a_maintenance_notice_and_asks_nothing(open_page, rebuilding):
    page, watch = open_page(url=rebuilding.url)
    watch.expect("status of 503")  # the browser's own note about /api/health answering 503
    expect(page.locator("#banner")).to_have_text(MESSAGES.maintenance)
    assert page.locator("#banner").get_attribute("role") == "status"
    expect(page.locator("#question")).to_be_disabled()
    expect(page.locator("#send")).to_be_disabled()
    expect(page.locator("#examples .chip").first).to_be_disabled()
    assert watch.made("/api/chat") == []
    assert watch.made("/api/health") != []  # it was the real server's health that said so


def test_with_no_index_the_chat_endpoint_gives_the_same_notice_and_the_log_says_why(rebuilding):
    status, chat = rebuilding.post("/api/chat", {"message": ASK_MID})
    assert status == 503 and chat["type"] == "error" and chat["message"] == MESSAGES.maintenance
    assert chat["source"] is None and chat["last_updated"] is None
    log = rebuilding.log()
    assert '"event": "app.no_index"' in log
    assert ASK_MID not in log  # what was asked is never written down
    status, meta = rebuilding.get("/api/meta")  # the page still gets its words and its sources
    assert status == 200 and len(meta["examples"]) == 3 and len(meta["corpus"]) == 5


# --- a request far bigger than a question --------------------------------------------------------


def test_a_huge_request_is_refused_by_the_real_server_which_carries_on(server):
    host, port = server.url.removeprefix("http://").split(":")
    connection = http.client.HTTPConnection(host, int(port), timeout=20)
    body = b'{"message": "' + b"a" * 200_000 + b'"}'  # about 35 times what a message could need
    try:
        connection.request(
            "POST", "/api/chat", body=body, headers={"Content-Type": "application/json"}
        )
    except (BrokenPipeError, ConnectionResetError):
        pass  # the server answered and hung up before all of it was sent: the answer is waiting
    response = connection.getresponse()
    status, reply = response.status, json.loads(response.read())
    connection.close()
    assert status == 413 and reply["type"] == "error"
    assert reply["message"] == MESSAGES.request_invalid.format(max=300)
    assert server.get("/api/health")[0] == 200  # still up
    assert server.post("/api/chat", {"message": ASK_MID})[0] == 200  # and still answering
    assert "aaaaaaaaaa" not in server.log()  # none of it was written down

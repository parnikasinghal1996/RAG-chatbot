"""Phase 6: the page's three files, read as text. These checks need no browser: the structure and
design tokens the brief names, the colour contrast of the pairs the page really uses, and the rules
that keep the page safe under its Content-Security-Policy (no inline script or style, nothing from
outside, no innerHTML). The browser tests check that the page behaves; these check what it is made
of."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from app.main import CONTENT_SECURITY_POLICY
from config.settings import PROJECT_ROOT

STATIC = PROJECT_ROOT / "app" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
CSS = (STATIC / "styles.css").read_text(encoding="utf-8")
JS = (STATIC / "app.js").read_text(encoding="utf-8")
SOUP = BeautifulSoup(HTML, "html.parser")
FAVICON = (STATIC / "favicon.svg").read_text(encoding="utf-8")
W3C_NAMESPACE = "http://www.w3.org/2000/svg"  # an XML name inside the icons, not a request


def token(name: str) -> str:
    match = re.search(rf"--{re.escape(name)}:\s*(#[0-9a-fA-F]{{6}})\b", CSS)
    assert match, f"design token --{name} is not defined as a colour"
    return match.group(1).lower()


# --- the markup the brief describes -----------------------------------------------------------


def test_the_page_has_the_structure_the_brief_names():
    assert SOUP.select_one("header.topbar")
    thread = SOUP.select_one("main#thread")
    assert thread and thread.get("aria-live") == "polite"
    assert thread.select_one("section#welcome")
    form = SOUP.select_one("footer.composer form")
    assert form
    box = form.select_one("textarea")
    assert box and box.get("id") == "question" and box.get("maxlength") == "300"
    assert box.get("rows") == "1"
    send = form.select_one("button[type=submit]")
    assert send and send.get("id") == "send" and send.get("aria-label")
    assert SOUP.select_one("footer.composer p.disclaimer")


def test_the_disclaimer_is_in_the_page_itself_and_reads_exactly_as_required():
    disclaimer = SOUP.select_one("p.disclaimer")
    assert disclaimer.get_text() == "Facts-only. No investment advice."  # before any script runs


def test_the_box_has_a_label_and_the_page_has_one_h1_and_a_language():
    label = SOUP.select_one('label[for="question"]')
    assert label and label.get_text(strip=True) == "Your question"
    assert "visually-hidden" in label.get("class", [])
    assert len(SOUP.find_all("h1")) == 1
    assert SOUP.html.get("lang") == "en"


def test_the_head_is_set_up_for_phones_and_a_light_theme_only():
    viewport = SOUP.find("meta", attrs={"name": "viewport"})["content"]
    assert "width=device-width" in viewport and "viewport-fit=cover" in viewport
    assert SOUP.find("meta", attrs={"name": "color-scheme"})["content"] == "light"
    assert SOUP.title.get_text() == "MF FAQ Assistant · HDFC Mutual Fund"
    assert "dark" not in CSS.lower().replace("darker", "")  # no dark theme (PRD)
    assert "prefers-color-scheme" not in CSS


def test_the_page_shows_the_product_name_and_the_fund_house_tag():
    assert SOUP.select_one(".brand-name").get_text() == "MF FAQ Assistant"
    assert SOUP.select_one(".amc-tag").get_text() == "HDFC Mutual Fund"


def test_every_element_the_script_looks_for_exists():
    wanted = set(re.findall(r'getElementById\("([^"]+)"\)', JS))
    present = {tag["id"] for tag in SOUP.find_all(id=True)}
    assert wanted and wanted <= present, wanted - present
    for selector in re.findall(r'querySelector\("([^"]+)"\)', JS):
        assert SOUP.select_one(selector), selector


def test_the_live_regions_and_the_alert_have_their_roles():
    assert SOUP.select_one("#toast").get("role") == "alert"
    assert SOUP.select_one("#banner").get("role") == "status"
    assert SOUP.select_one("#toast").has_attr("hidden") and SOUP.select_one("#banner").has_attr(
        "hidden"
    )


# --- safe under the Content-Security-Policy ---------------------------------------------------


def test_there_is_no_inline_script_no_inline_style_and_no_event_handler_in_the_markup():
    assert [s for s in SOUP.find_all("script") if not s.get("src")] == []
    assert SOUP.find_all("style") == []
    assert SOUP.select("[style]") == []
    handlers = [
        (tag.name, attr)
        for tag in SOUP.find_all(True)
        for attr in tag.attrs
        if attr.startswith("on")
    ]
    assert handlers == []


def test_the_page_loads_only_its_own_files_by_a_path_on_this_origin():
    refs = [s["src"] for s in SOUP.find_all("script", src=True)]
    refs += [link["href"] for link in SOUP.find_all("link", href=True)]
    refs += [img["src"] for img in SOUP.find_all("img", src=True)]
    assert sorted(refs) == ["/app.js", "/favicon.svg", "/favicon.svg", "/styles.css"]
    for ref in refs:
        assert ref.startswith("/") and not ref.startswith("//")
        assert (STATIC / ref.lstrip("/")).is_file(), ref
    assert SOUP.find("script", src="/app.js").get("type") == "module"


@pytest.mark.parametrize("name", ["index.html", "styles.css", "app.js", "favicon.svg"])
def test_nothing_in_the_files_points_outside_the_origin(name):
    text = (STATIC / name).read_text(encoding="utf-8").replace(W3C_NAMESPACE, "")
    assert not re.search(r"https?://|//cdn|@import", text), name
    assert "url(http" not in text and 'src="http' not in text


def test_the_policy_covers_what_the_page_uses():
    assert "script-src 'self'" in CONTENT_SECURITY_POLICY
    assert "style-src 'self'" in CONTENT_SECURITY_POLICY
    assert (
        "img-src 'self' data:" in CONTENT_SECURITY_POLICY
    )  # the icons in the style sheet are data: URLs
    assert "data:image/svg+xml" in CSS


def test_the_script_never_builds_markup_from_text_or_runs_text_as_code():
    forbidden = [
        r"\.innerHTML",
        r"\.outerHTML",
        r"insertAdjacentHTML",
        r"document\.write",
        r"\beval\s*\(",
        r"new\s+Function\s*\(",
        r"setTimeout\(\s*[\"'`]",
        r"setInterval\(\s*[\"'`]",
        r"javascript:",
        r"\.srcdoc",
        r"createContextualFragment",
        r"DOMParser",
    ]
    for pattern in forbidden:
        assert not re.search(pattern, JS), pattern
    assert JS.count("textContent") >= 5


def test_the_script_talks_only_to_this_servers_api():
    calls = re.findall(r'(?:fetch|getJson)\(\s*("[^"]*"|`[^`]*`|[A-Za-z_.]+)', JS)
    literals = [call for call in calls if call.startswith('"')]
    assert literals and all(call.startswith('"/api/') for call in literals), literals
    assert not re.search(r"\b(XMLHttpRequest|WebSocket|EventSource|sendBeacon|importScripts)\b", JS)
    assert not re.search(
        r"\b(localStorage|sessionStorage|indexedDB|document\.cookie)\b", JS
    )  # no memory


def test_links_the_script_makes_open_safely_and_only_for_listed_pages():
    assert 'link.target = "_blank"' in JS
    assert 'link.rel = "noopener noreferrer"' in JS
    assert "state.allowed.has(source.url)" in JS


# --- the design tokens the brief names --------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("accent", "#00b386"),
        ("text", "#1f2933"),
        ("muted", "#6b7785"),
        ("surface", "#f6f8fa"),
        ("border", "#e4e8ec"),
        ("bg", "#ffffff"),
        ("notice-bg", "#fff6e5"),
        ("notice-border", "#f2c46d"),
    ],
)
def test_the_design_tokens_are_the_briefs(name, value):
    assert token(name) == value


def test_the_radius_the_width_and_the_font_stack_are_the_briefs():
    assert re.search(r"--radius:\s*14px", CSS)
    assert re.search(r"--maxw:\s*760px", CSS)
    assert re.search(r"--font:\s*system-ui", CSS)  # the system stack: nothing to fetch
    assert "@font-face" not in CSS and "fonts.googleapis" not in CSS


def test_the_layout_rules_the_brief_asks_for_are_there():
    assert "env(safe-area-inset-bottom)" in CSS  # the composer clears a phone's home bar
    assert re.search(r"height:\s*100dvh", CSS) and re.search(r"height:\s*100vh", CSS)
    assert re.search(r"max-width:\s*var\(--maxw\)", CSS)
    assert ":focus-visible" in CSS
    assert "prefers-reduced-motion: reduce" in CSS
    assert re.search(r"@media \(max-width:\s*\d+px\)", CSS)  # a small-screen layout
    assert "overflow-wrap: anywhere" in CSS  # long words cannot push the page sideways


def test_the_page_never_scrolls_itself_only_the_thread_does():
    bodies = re.findall(r"(?m)^body\s*\{([^}]*)\}", CSS)  # "html, body" has its own block
    assert any(re.search(r"overflow:\s*hidden", block) for block in bodies)  # an app shell
    thread = re.search(r"\n#thread\s*\{([^}]*)\}", CSS).group(1)
    assert re.search(r"overflow-y:\s*auto", thread) and re.search(r"min-height:\s*0", thread)


def test_the_hidden_attribute_always_wins_over_a_display_rule():
    # the page hides and shows the banner, toast, counter and welcome block with `hidden`; without
    # this rule a later `display: flex` on one of them would quietly un-hide it
    assert re.search(r"\[hidden\]\s*\{\s*display:\s*none\s*!important;\s*\}", CSS)


# --- contrast: WCAG 2.2, relative luminance ---------------------------------------------------


def luminance(colour: str) -> float:
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: str, second: str) -> float:
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize(
    ("foreground", "background", "minimum", "what"),
    [
        ("text", "bg", 7.0, "body text"),
        ("muted", "bg", 4.5, "secondary text on white (welcome line, date, disclaimer)"),
        ("accent-ink", "bg", 4.5, "the Source link and the HDFC tag on white"),
        ("accent-ink", "accent-soft", 4.5, "the HDFC tag, and the Source link when hovered"),
        ("accent-ink", "notice-bg", 4.5, "the Source link on a notice card"),
        ("muted-strong", "notice-bg", 4.5, "the date on a notice card"),
        ("notice-ink", "notice-bg", 4.5, "the maintenance banner"),
        ("text", "accent-soft", 7.0, "a question bubble"),
        ("bg", "text", 4.5, "the toast and the skip link"),
        ("focus", "bg", 3.0, "the focus ring and the focused field's border"),
    ],
)
def test_text_and_focus_colours_have_enough_contrast(foreground, background, minimum, what):
    ratio = contrast(token(foreground), token(background))
    assert ratio >= minimum, f"{what}: {foreground} on {background} is {ratio:.2f} to 1"


def test_the_send_icon_on_the_green_button_is_visible_enough():
    icon = re.search(r"\.send-icon\s*\{[^}]*background-color:\s*(#[0-9a-f]{6})", CSS).group(1)
    assert contrast(icon, token("accent")) >= 3.0  # a graphic, so 3 to 1


def test_the_notice_cards_icon_is_visible_enough():
    icon = re.search(
        r"\.card--notice::before\s*\{[^}]*background-color:\s*(#[0-9a-f]{6})", CSS
    ).group(1)
    assert contrast(icon, token("notice-bg")) >= 3.0


def test_the_brief_accent_alone_would_not_be_readable_as_text_which_is_why_there_is_an_ink_shade():
    assert contrast(token("accent"), token("bg")) < 3.0  # #00B386 on white: for fills, not words
    assert contrast(token("accent-ink"), token("bg")) >= 4.5


def test_the_favicon_is_the_accent_with_a_white_bubble():
    assert 'fill="#00B386"' in FAVICON and 'fill="#fff"' in FAVICON
    assert Path(STATIC / "favicon.svg").stat().st_size < 2_000

"""The search demo in headless Chrome: it must find what `colmed search` finds.

Each test opens the built site in Chrome, served from this machine, and
compares what the page shows with `search_registrations()` on the same
release: the same counts, and the same registrations with the same
presentations, in the same order.

These tests run only when asked for: `uv run poe test-browser`. They need
Google Chrome. By default they use the test release; set DEMO_RELEASE to a
release folder to run them on that one instead. The demo workflow does so,
on the published release, before it publishes the site.
"""

import functools
import json
import os
import shutil
import threading
from collections.abc import Iterator
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route, sync_playwright

from colombia_medicines_catalog import demo
from colombia_medicines_catalog.export import export_release
from colombia_medicines_catalog.search import GroupedResult, search_registrations

from .catalog_data import build_normalized
from .test_demo import DATA_CARD, SEARCHES

pytestmark = pytest.mark.browser

LIMIT = demo.LIMIT
MANY = "invima"  # matches more than 2 * FEW registrations, in both releases
FEW = 4  # registrations shown at first by a copy of the site, to test Show more


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        """Keep the test output free of one line per request."""


@pytest.fixture(scope="module")
def release(tmp_path_factory: pytest.TempPathFactory) -> Path:
    given = os.environ.get("DEMO_RELEASE")
    if given:
        return Path(given)
    normalized = build_normalized(tmp_path_factory.mktemp("catalog")).parent
    return export_release(
        normalized, tmp_path_factory.mktemp("release"), DATA_CARD
    ).folder


@pytest.fixture(scope="module")
def site(release: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest = tmp_path_factory.mktemp("demo") / "site"
    demo.build_site(release, dest)
    return dest


@pytest.fixture(scope="module")
def address(site: Path) -> Iterator[str]:
    handler = functools.partial(QuietHandler, directory=str(site))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield f"http://127.0.0.1:{server.server_address[1]}/"
        server.shutdown()
        thread.join()


def showing(site: Path, address: str, limit: int) -> str:
    """A copy of the site that shows `limit` registrations at first.

    The test release has fewer registrations than the page shows at first,
    so Show more is tested on copies; the page takes the number from
    meta.json. Each copy is served under limit-<n>/.
    """
    name = f"limit-{limit}"
    copy = site / name
    if not copy.exists():
        shutil.copytree(site, copy, ignore=shutil.ignore_patterns("limit-*"))
        meta_file = copy / demo.DATA / demo.META
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        meta_file.write_text(json.dumps({**meta, "limit": limit}), encoding="utf-8")
    return f"{address}{name}/"


@pytest.fixture(scope="module")
def few(site: Path, address: str) -> str:
    return showing(site, address, FEW)


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    chrome = shutil.which("google-chrome") or shutil.which("google-chrome-stable")
    with sync_playwright() as playwright:
        if chrome:
            launched = playwright.chromium.launch(executable_path=chrome)
        else:
            launched = playwright.chromium.launch(channel="chrome")
        yield launched
        launched.close()


def answer_empty(route: Route) -> None:
    script = route.request.url.endswith(".js")
    route.fulfill(content_type="text/javascript" if script else "text/css", body="")


@pytest.fixture
def page(browser: Browser, address: str) -> Iterator[Page]:
    context = browser.new_context()
    # The shared menu is published by another repository, so it is not here.
    context.route(f"{address}menu.*", answer_empty)
    opened = context.new_page()
    problems: list[str] = []
    opened.on("pageerror", lambda error: problems.append(str(error)))
    opened.on(
        "console",
        lambda message: (
            problems.append(message.text) if message.type == "error" else None
        ),
    )
    yield opened
    context.close()
    assert problems == []


def open_page(page: Page, address: str, query: str = "") -> None:
    page.goto(address + query)
    page.wait_for_function("document.body.dataset.state !== 'loading'")
    assert page.get_attribute("body", "data-state") == "ready", page.inner_text(
        "#status"
    )


def wait_for(page: Page, text: str) -> None:
    page.wait_for_function(
        "text => document.getElementById('status').dataset.query === text", arg=text
    )


Shown = tuple[str | None, str | None, list[list[str]]]


def shown(page: Page) -> Shown:
    """The counts the page gives, and the CUM codes of each registration."""
    groups: list[list[str]] = page.eval_on_selector_all(
        "#results > li",
        "items => items.map(item => Array.from("
        "item.querySelectorAll('li[data-cum]'), row => row.dataset.cum))",
    )
    return (
        page.get_attribute("#status", "data-presentations"),
        page.get_attribute("#status", "data-registrations"),
        groups,
    )


def expected(result: GroupedResult) -> Shown:
    return (
        str(result.presentations),
        str(result.registrations),
        [[match.cum for match in group.presentations] for group in result.groups],
    )


def search_page(page: Page, text: str) -> Shown:
    page.fill("#text", text)
    page.press("#text", "Enter")
    wait_for(page, text)
    return shown(page)


def test_page_loads_every_presentation_and_names_its_source(
    page: Page, address: str, site: Path
) -> None:
    open_page(page, address)
    meta = json.loads((site / demo.DATA / demo.META).read_text(encoding="utf-8"))

    assert page.inner_text("#status") == (
        f"{meta['presentations']:,} presentations in "
        f"{meta['registrations']:,} registrations loaded."
    )
    assert page.inner_text("#snapshot") == meta["snapshot"]
    assert page.get_attribute("#release", "href") == meta["release_url"]
    assert page.inner_text("#attribution") == meta["attribution"]
    assert page.get_attribute("#license", "href") == meta["license"]["url"]


@pytest.mark.parametrize("text", [*SEARCHES, "acetaminofen 500"])
def test_page_finds_what_the_search_finds(
    page: Page, address: str, release: Path, text: str
) -> None:
    open_page(page, address)

    found = search_page(page, text)

    result = search_registrations(release, text, limit=LIMIT)
    assert found == expected(result)
    if result.groups:  # the first registration is named as `colmed search` names it
        first = result.groups[0]
        cum = first.presentations[0].cum
        assert page.inner_text("#results > li h2 >> nth=0") == (
            first.shared().get("producto") or f"Expediente {cum.split('-')[0]}"
        )


def test_what_presentations_do_not_share_is_shown_on_each(
    page: Page, address: str
) -> None:
    open_page(page, address)
    search_page(page, "aspegic")

    # The two presentations of 1980607 spell the registration number two ways.
    card = '#results > li:has(li[data-cum="1980607-1"])'
    header = page.inner_text(f"{card} .registration")
    rows = page.eval_on_selector_all(
        f"{card} li[data-cum]", "rows => rows.map(row => row.innerText)"
    )
    assert "M-008476" not in header
    assert "Vencido" in header
    assert [("M-008476 R1" in row, "INVIMA M-008476-R1" in row) for row in rows] == [
        (True, False),
        (False, True),
    ]


def test_show_more_lists_the_next_registrations(
    page: Page, few: str, release: Path
) -> None:
    open_page(page, few)
    assert search_page(page, MANY) == expected(
        search_registrations(release, MANY, limit=FEW)
    )

    page.click("#more")

    result = search_registrations(release, MANY, limit=2 * FEW)
    assert shown(page) == expected(result)
    assert page.is_visible("#more")
    assert page.inner_text("#status").endswith(
        f"Showing the first {2 * FEW} registrations."
    )


def test_the_last_registrations_hide_show_more(
    page: Page, site: Path, address: str, release: Path
) -> None:
    # A search with a few registrations, in the test release and in a real one.
    candidates = ("invima", "eltrombopag", "lidoject", "union", "%")
    results = [search_registrations(release, text, limit=1000) for text in candidates]
    text, result = next(
        (
            pair
            for pair in zip(candidates, results, strict=True)
            if 2 <= pair[1].registrations <= 50
        ),
        (None, None),
    )
    assert text is not None and result is not None, (
        "no search with 2 to 50 registrations"
    )
    half = -(-result.registrations // 2)  # one click shows the rest
    open_page(page, showing(site, address, half))
    search_page(page, text)

    page.click("#more")

    assert shown(page) == expected(result)
    assert page.is_hidden("#more")
    assert "Showing" not in page.inner_text("#status")


def test_page_links_to_the_portal_without_the_shared_menu(
    page: Page, address: str
) -> None:
    open_page(page, address)

    links = page.locator(".portfolio-menu a")
    assert links.all_inner_texts() == ["Juan David Alvarez Gamez", "Medicines catalog"]
    assert links.first.get_attribute("href") == "https://juandavidalvarez9.github.io/"


def test_empty_search_asks_for_a_word(page: Page, address: str) -> None:
    open_page(page, address)

    found = search_page(page, "   ")

    assert (
        page.inner_text("#status") == "Write at least one word, such as acetaminofen."
    )
    assert found == ("", "", [])


def test_search_in_the_address_runs_when_the_page_opens(
    page: Page, address: str, release: Path
) -> None:
    open_page(page, address, "?q=lidoca%C3%ADna")
    wait_for(page, "lidocaína")

    assert shown(page) == expected(
        search_registrations(release, "lidocaína", limit=LIMIT)
    )
    assert page.input_value("#text") == "lidocaína"


def test_a_search_is_kept_in_the_address(page: Page, address: str) -> None:
    open_page(page, address)

    search_page(page, "union farma")

    assert page.url == f"{address}?q=union%20farma"


def test_typing_searches_without_pressing_enter(
    page: Page, address: str, release: Path
) -> None:
    open_page(page, address)

    page.type("#text", "eltrombopag")
    wait_for(page, "eltrombopag")

    result = search_registrations(release, "eltrombopag", limit=LIMIT)
    assert shown(page) == expected(result)

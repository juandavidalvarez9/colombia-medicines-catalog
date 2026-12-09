"""The search demo in headless Chrome: it must find what `colmed search` finds.

Each test opens the built site in Chrome, served from this machine, and
compares what the page shows with `search()` on the same release: the same
number of matches, and the same presentations in the same order.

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
from playwright.sync_api import Browser, Page, sync_playwright

from colombia_medicines_catalog import demo
from colombia_medicines_catalog.export import export_release
from colombia_medicines_catalog.search import search

from .catalog_data import build_normalized
from .test_demo import DATA_CARD, SEARCHES

pytestmark = pytest.mark.browser

LIMIT = demo.LIMIT
MANY = "invima"  # more matches than the page shows at first, in both releases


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


@pytest.fixture
def page(browser: Browser, address: str) -> Iterator[Page]:
    context = browser.new_context()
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


def shown(page: Page) -> tuple[str | None, list[str]]:
    total = page.get_attribute("#status", "data-total")
    cums: list[str] = page.eval_on_selector_all(
        "#results li", "items => items.map(item => item.dataset.cum)"
    )
    return total, cums


def search_page(page: Page, text: str) -> tuple[str | None, list[str]]:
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
        f"{meta['presentations']:,} presentations loaded."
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

    total, cums = search_page(page, text)

    expected = search(release, text, limit=LIMIT)
    assert total == str(expected.total)
    assert cums == [match.cum for match in expected.matches]
    if expected.matches:  # the first match is shown as text, as found
        assert page.inner_text("#results li h2 >> nth=0") == (
            expected.matches[0].producto or "—"
        )


def test_show_more_lists_the_next_matches(
    page: Page, address: str, release: Path
) -> None:
    open_page(page, address)
    search_page(page, MANY)

    page.click("#more")

    expected = search(release, MANY, limit=2 * LIMIT)
    assert shown(page)[1] == [match.cum for match in expected.matches]
    assert page.is_hidden("#more") == (expected.total <= 2 * LIMIT)


def test_empty_search_asks_for_a_word(page: Page, address: str) -> None:
    open_page(page, address)

    total, cums = search_page(page, "   ")

    assert (
        page.inner_text("#status") == "Write at least one word, such as acetaminofen."
    )
    assert (total, cums) == ("", [])


def test_search_in_the_address_runs_when_the_page_opens(
    page: Page, address: str, release: Path
) -> None:
    open_page(page, address, "?q=lidoca%C3%ADna")
    wait_for(page, "lidocaína")

    expected = search(release, "lidocaína", limit=LIMIT)
    assert shown(page) == (str(expected.total), [m.cum for m in expected.matches])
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

    assert shown(page)[0] == str(search(release, "eltrombopag", limit=LIMIT).total)

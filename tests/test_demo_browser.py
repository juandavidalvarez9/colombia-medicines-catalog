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
from urllib.parse import unquote

import pytest
from playwright.sync_api import Browser, Locator, Page, Route, sync_playwright

from colombia_medicines_catalog import demo
from colombia_medicines_catalog.export import export_release
from colombia_medicines_catalog.search import (
    GroupedResult,
    Registration,
    search_registrations,
)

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


def open_all(page: Page) -> None:
    """Open the presentations of every result, now and in later searches."""
    if page.is_visible("#open-all[aria-pressed=false]"):
        page.click("#open-all")


def shown(page: Page) -> Shown:
    """The counts the page gives, and the CUM codes of each registration."""
    open_all(page)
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


def run_search(page: Page, text: str) -> None:
    """Search and wait for the results, without opening any."""
    page.fill("#text", text)
    page.press("#text", "Enter")
    wait_for(page, text)


def search_page(page: Page, text: str) -> Shown:
    """Search, open every result and read what the page shows."""
    run_search(page, text)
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
    open_all(page)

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


def codes(groups: list[Registration]) -> list[list[str]]:
    return [[match.cum for match in group.presentations] for group in groups]


def narrowed(result: GroupedResult, name: str, value: str) -> list[Registration]:
    """The registrations of a whole result, with one value of a column."""
    kept = [
        [match for match in group.presentations if getattr(match, name) == value]
        for group in result.groups
    ]
    return [Registration(matches) for matches in kept if matches]


@pytest.mark.parametrize(
    ("name", "key"),
    [("estadoregistro", "registration"), ("estadocum", "cum"), ("forma", "form")],
)
def test_a_filter_keeps_what_has_its_value(
    page: Page, address: str, release: Path, name: str, key: str
) -> None:
    open_page(page, address)
    whole = search_registrations(release, "lidocaina", limit=100_000)
    before = search_page(page, "lidocaina")

    page.click(f"[data-filter={name}] > button")
    option = page.locator(f"#filter-{name} .option").first
    value = option.locator("span").first.inner_text()
    count = option.locator(".count").inner_text()
    option.locator("input").check()

    kept = narrowed(whole, name, value)
    assert count == f"{len(kept):,}"
    assert shown(page) == (
        str(sum(len(group.presentations) for group in kept)),
        str(len(kept)),
        codes(kept[:LIMIT]),
    )
    assert f"{key}=" in page.url

    # The address brings the same back, and without the filter all return.
    page.reload()
    page.wait_for_function("document.body.dataset.state === 'ready'")
    assert page.get_attribute("#status", "data-registrations") == str(len(kept))
    page.click("#chosen button")
    assert shown(page) == before
    assert page.url == f"{address}?q=lidocaina"


def test_order_changes_only_the_order(page: Page, address: str, release: Path) -> None:
    open_page(page, address)
    before = search_page(page, "lidocaina")

    page.select_option("#order", "most")

    whole = search_registrations(release, "lidocaina", limit=100_000)
    by_size = sorted(whole.groups, key=lambda group: -len(group.presentations))
    assert shown(page) == (before[0], before[1], codes(by_size[:LIMIT]))
    page.select_option("#order", "")
    assert shown(page) == before


def test_a_suggestion_is_chosen_with_the_keyboard(
    page: Page, address: str, release: Path
) -> None:
    open_page(page, address)

    page.type("#text", "eltrom")
    page.wait_for_selector("#suggestions:not([hidden])")
    page.press("#text", "ArrowDown")
    first = page.locator("#suggestions li").first
    assert first.get_attribute("aria-selected") == "true"
    assert page.get_attribute("#text", "aria-activedescendant") == "suggestion-0"
    text = first.get_attribute("data-text")
    assert text is not None
    page.press("#text", "Enter")
    wait_for(page, text)

    assert page.is_hidden("#suggestions")
    assert page.input_value("#text") == text
    assert shown(page) == expected(search_registrations(release, text, limit=LIMIT))
    assert page.get_attribute("#status", "data-presentations") != "0"


def test_escape_closes_the_suggestions_and_keeps_the_text(
    page: Page, address: str
) -> None:
    open_page(page, address)

    page.type("#text", "eltrom")
    page.wait_for_selector("#suggestions:not([hidden])")
    page.press("#text", "Escape")

    assert page.is_hidden("#suggestions")
    assert page.input_value("#text") == "eltrom"


def test_a_result_opens_and_its_codes_can_be_copied(
    page: Page, address: str, release: Path
) -> None:
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    open_page(page, address)
    run_search(page, MANY)
    group = search_registrations(release, MANY, limit=1).groups[0]
    card = page.locator(".match").first
    assert card.locator("li[data-cum]").count() == 0

    card.locator(".arrow").click()

    assert card.locator(".arrow").get_attribute("aria-expanded") == "true"
    card.get_by_text("Copy CUM code").click()
    page.wait_for_function(
        "document.querySelector('.match').textContent.includes('Copied')"
    )
    copied = page.evaluate("navigator.clipboard.readText()")
    assert copied.split() == [match.cum for match in group.presentations]


def test_a_code_that_is_not_shown_says_where_it_was_found(
    page: Page, address: str
) -> None:
    open_page(page, address)

    search_page(page, "N02BA01")

    assert page.inner_text(".match .through >> nth=0").startswith("Found in: n02ba01")


def named(page: Page) -> list[str | None]:
    """What each result says of the name that found it."""
    lines: list[str | None] = page.eval_on_selector_all(
        "#results > li",
        "items => items.map(item => item.querySelector('.named')?.textContent ?? null)",
    )
    return lines


# "paracetamol" and "dipirona" are for the published release: the test one has
# neither.
@pytest.mark.parametrize("text", ["aspirina", "paracetamol 500", "dipirona"])
def test_a_result_says_which_other_name_found_it(
    page: Page, address: str, release: Path, text: str
) -> None:
    open_page(page, address)
    run_search(page, text)

    result = search_registrations(release, text, limit=LIMIT)
    assert named(page) == [
        f"Found by another name: {', '.join(map(str, group.found_by))}"
        if group.found_by
        else None
        for group in result.groups
    ]
    assert page.get_attribute("#status", "data-named") == str(result.by_name)
    said = "found by another name of an ingredient" in page.inner_text("#status")
    assert said == (result.by_name > 0)


def test_only_as_written_leaves_out_the_other_names(
    page: Page, address: str, release: Path
) -> None:
    open_page(page, address)
    whole = search_page(page, "aspirina")

    page.click("#as-written")

    written = search_registrations(release, "aspirina", limit=LIMIT, as_written=True)
    kept = (str(written.presentations), str(written.registrations))
    assert whole == expected(search_registrations(release, "aspirina", limit=LIMIT))
    assert kept != whole[:2]
    assert shown(page)[:2] == kept
    assert page.url == f"{address}?q=aspirina&written=1"

    # The address brings the same back.
    page.reload()
    page.wait_for_function("document.body.dataset.state === 'ready'")
    assert page.get_attribute("#as-written", "aria-pressed") == "true"
    assert page.get_attribute("#status", "data-registrations") == kept[1]
    page.click("#as-written")
    assert shown(page) == whole


def test_a_result_shows_its_substances_and_their_unii(
    page: Page, address: str, release: Path
) -> None:
    open_page(page, address)
    run_search(page, "eltrombopag")

    substance = search_registrations(release, "eltrombopag", limit=1).groups[0]
    (known,) = substance.substances()
    line = page.locator(".match .substances li").first
    assert known.name in line.inner_text()
    assert "code not reviewed" in line.inner_text()
    link = line.locator("a.unii")
    assert link.inner_text() == f"UNII {known.unii}"
    assert link.get_attribute("href") == (
        f"https://precision.fda.gov/uniisearch/srs/unii/{known.unii}"
    )


def test_many_substances_open_with_a_button(
    page: Page, address: str, release: Path
) -> None:
    open_page(page, address)
    run_search(page, "corticol")
    group = search_registrations(release, "corticol", limit=1).groups[0]
    block = page.locator(".match .substances-block").first
    assert block.locator("li").first.is_hidden()

    block.locator("summary").click()

    names = block.locator(".substance").all_inner_texts()
    assert names == [one.name for one in group.substances()]
    assert len(names) > 2


def test_a_suggestion_says_of_which_ingredient_it_is_a_name(
    page: Page, address: str
) -> None:
    open_page(page, address)

    page.type("#text", "aspiri")
    page.wait_for_selector("#suggestions:not([hidden])")

    option = page.locator("#suggestions li[data-text=Aspirina]")
    assert "is Ácido acetilsalicílico" in option.inner_text()


def test_a_search_without_results_says_what_to_do(page: Page, address: str) -> None:
    open_page(page, address)
    search_page(page, "lidocaina")
    page.click("[data-filter=estadocum] > button")
    page.locator("#filter-estadocum input").first.check()

    search_page(page, "no existe nada asi")
    assert "does not fix spelling" in page.inner_text("#message")
    assert page.is_hidden("#message button")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [320, 768, 1280])
def test_page_fits_the_screen_and_is_always_light(
    browser: Browser, address: str, width: int, scheme: str
) -> None:
    opened = browser.new_page(
        viewport={"width": width, "height": 800},
        color_scheme="dark" if scheme == "dark" else "light",
    )
    opened.route(f"{address}menu.*", answer_empty)
    open_page(opened, address, "?q=lidocaina")
    open_all(opened)

    for name in ("estadoregistro", "estadocum", "forma", "titulares"):
        opened.click(f"[data-filter={name}] > button")
        box = opened.locator(f"#filter-{name}").bounding_box()
        assert box is not None
        assert box["x"] >= 0
        assert box["x"] + box["width"] <= width
        opened.keyboard.press("Escape")
        assert opened.is_hidden(f"#filter-{name}")

    assert opened.evaluate("document.documentElement.scrollWidth") <= width
    background = opened.evaluate("getComputedStyle(document.body).backgroundColor")
    assert background == "rgb(255, 255, 255)"
    opened.close()


def open_numbers(page: Page, address: str) -> None:
    """Open the page without a search, with the catalog in numbers drawn."""
    open_page(page, address)
    page.wait_for_selector("[data-chart=companies] h3")


def numbers(site: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (site / demo.DATA / demo.OVERVIEW).read_text(encoding="utf-8")
    )
    return data


def follow(page: Page, link: Locator) -> None:
    """The link of a bar opens as many registrations as the bar says."""
    count = link.get_attribute("data-count")
    address = link.get_attribute("href")
    assert address is not None

    link.click()

    assert page.get_attribute("#status", "data-registrations") == count
    assert unquote(page.url).endswith(unquote(address))
    assert page.is_hidden("#overview")
    page.click("#home")
    assert page.is_visible("#overview")
    assert page.locator("#results > li").count() == 0


def test_the_bars_open_what_they_count(page: Page, address: str) -> None:
    open_numbers(page, address)

    statuses = page.locator("[data-chart=status] a.bar")
    for index in range(statuses.count()):
        follow(page, statuses.nth(index))

    groups = page.locator("[data-chart=groups] button.bar")
    for index in range(groups.count()):
        groups.nth(index).click()
        assert groups.nth(index).get_attribute("aria-pressed") == "true"
        follow(page, page.locator("[data-chart=groups] .detail a.bar").first)


def test_the_companies_follow_the_buttons(page: Page, address: str, site: Path) -> None:
    open_numbers(page, address)
    companies = numbers(site)["companies"]
    chart = page.locator("[data-chart=companies]")

    for role, views in companies["rankings"].items():
        for view, ranking in views.items():
            chart.locator(f"[data-choice={role}]").click()
            chart.locator(f"[data-choice={view}]").click()

            shown_now = chart.locator("button.bar")
            names = shown_now.locator(".bar-name").all_text_contents()
            assert names == [one["name"] for one in ranking["top"]]
            if not names:
                assert "No company" in chart.inner_text()
                continue
            shown_now.last.click()
            assert chart.locator(".detail h4").text_content() == names[-1]
            held = chart.locator(".detail a.button")
            valid = companies["profiles"][names[-1]]["counts"]["holder"]["valid"]
            assert held.count() == (1 if valid else 0)
            if valid:
                assert held.get_attribute("data-count") == str(valid)
                follow(page, held)


def test_the_browser_goes_back_to_the_numbers(page: Page, address: str) -> None:
    open_numbers(page, address)
    page.locator("[data-chart=status] a.bar").first.click()
    assert page.is_hidden("#overview")

    page.go_back()

    page.wait_for_selector("#overview", state="visible")
    assert page.url == address
    assert page.is_hidden("#home")


def test_the_years_are_read_with_the_keyboard(
    page: Page, address: str, site: Path
) -> None:
    open_numbers(page, address)
    years = numbers(site)["years"]
    columns = page.locator("[data-chart=years] [role=slider]")

    columns.press("End")

    last = str(years[-1]["year"])
    assert columns.get_attribute("aria-valuenow") == last
    assert page.inner_text("[data-chart=years] .reading").startswith(last)
    columns.press("Home")
    assert columns.get_attribute("aria-valuenow") == str(years[0]["year"])


@pytest.mark.parametrize("width", [320, 768, 1280])
def test_the_numbers_fit_the_screen(browser: Browser, address: str, width: int) -> None:
    opened = browser.new_page(viewport={"width": width, "height": 800})
    opened.route(f"{address}menu.*", answer_empty)
    open_numbers(opened, address)

    for summary in opened.locator("#overview summary").all():
        summary.click()

    assert opened.evaluate("document.documentElement.scrollWidth") <= width
    opened.close()


def test_the_search_works_without_the_numbers(
    browser: Browser, address: str, release: Path
) -> None:
    opened = browser.new_page()
    opened.route(f"{address}menu.*", answer_empty)
    opened.route("**/data/overview.json", lambda route: route.fulfill(status=503))
    open_page(opened, address)

    assert opened.locator("#overview > *").count() == 0
    assert search_page(opened, "eltrombopag") == expected(
        search_registrations(release, "eltrombopag", limit=LIMIT)
    )
    opened.close()


def test_a_failed_load_can_be_tried_again(
    browser: Browser, address: str, release: Path
) -> None:
    opened = browser.new_page()
    opened.route(f"{address}menu.*", answer_empty)
    opened.route("**/data/meta.json", lambda route: route.fulfill(status=503))
    opened.goto(f"{address}?q=eltrombopag")
    opened.wait_for_function("document.body.dataset.state === 'error'")
    assert "could not be loaded" in opened.inner_text("#status")

    opened.unroute("**/data/meta.json")
    opened.click("#message button")
    wait_for(opened, "eltrombopag")

    result = search_registrations(release, "eltrombopag", limit=LIMIT)
    assert shown(opened) == expected(result)
    opened.close()

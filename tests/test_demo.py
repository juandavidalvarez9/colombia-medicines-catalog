"""Building the search demo: `colmed demo` turns a release into a static site.

The release is made of the real test rows, through the real download,
cleaning, normalization and export. What the page does with the site is
tested in headless Chrome, in test_demo_browser.py.
"""

import gzip
import json
import re
from pathlib import Path
from typing import Any

import duckdb
import pytest

from colombia_medicines_catalog import demo, substances
from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.export import MANIFEST, export_release
from colombia_medicines_catalog.search import (
    COLUMNS,
    REGISTRATION_FIELDS,
    search_registrations,
    texts_query,
)

from .catalog_data import build_normalized

ROOT = Path(__file__).resolve().parent.parent
DATA_CARD = ROOT / "docs" / "data-card.md"

# Searches that each test a part of the matching; the browser tests use them too.
SEARCHES = (
    "lidocaina",  # the data has the accent, the search does not
    "LIDOCAÍNA",  # and the reverse, in upper case
    "oftálmica",
    "américas",
    "19980406-5",  # a CUM code
    "1191980406",  # an expediente
    "INVIMA 2021M-0020448",  # a registration number, two words
    "eltrombopag",  # an active ingredient
    "N02BA01",  # an ATC code
    "union farma",  # a holder
    "haupt pharma",  # a manufacturer, from the roles
    "%",  # not a wildcard
    "_",
    "' OR 1=1 --",
    "aspirina",  # another name of the ingredient, and no text has it
    "aspirina 500",
    "acido acetilsalicilico",  # only the name of its ATC code is so
    "R16CO5Y76E",  # a UNII
    "invima",  # more matches than the page shows at once
    "no existe nada asi",
)


@pytest.fixture(scope="module")
def release(tmp_path_factory: pytest.TempPathFactory) -> Path:
    normalized = build_normalized(tmp_path_factory.mktemp("catalog")).parent
    dest = tmp_path_factory.mktemp("release")
    return export_release(normalized, dest, DATA_CARD).folder


@pytest.fixture(scope="module")
def site(release: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest = tmp_path_factory.mktemp("demo") / "site"
    demo.build_site(release, dest)
    return dest


def read_rows(site: Path) -> list[list[Any]]:
    with gzip.open(site / demo.DATA / demo.ROWS, "rt", encoding="utf-8") as lines:
        return [json.loads(line) for line in lines]


def read_meta(site: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (site / demo.DATA / demo.META).read_text(encoding="utf-8")
    )
    return data


def read_substances(site: Path) -> list[list[Any]]:
    data: list[list[Any]] = json.loads(
        (site / demo.DATA / demo.SUBSTANCES).read_text(encoding="utf-8")
    )
    return data


def presentations(release: Path) -> int:
    manifest = json.loads((release / MANIFEST).read_text(encoding="utf-8"))
    rows = next(t["rows"] for t in manifest["tables"] if t["name"] == "presentaciones")
    return int(rows)


def normalized(word: str) -> str:
    """A searched word as the search compares it, by DuckDB itself."""
    with duckdb.connect() as connection:
        row = connection.execute("SELECT lower(strip_accents(?))", [word]).fetchone()
    assert row is not None
    return str(row[0])


def test_site_has_the_page_and_its_data(site: Path) -> None:
    for name in demo.PAGE:
        assert (site / name).is_file(), name
    assert (site / demo.DATA / demo.ROWS).is_file()
    assert (site / demo.DATA / demo.SUBSTANCES).is_file()
    assert (site / demo.DATA / demo.META).is_file()
    assert (site / demo.DATA / demo.OVERVIEW).is_file()


def test_site_publishes_every_file_of_the_page(site: Path) -> None:
    """A file added to site/ and left out of PAGE would fail only when published."""
    folder = ROOT / "src" / "colombia_medicines_catalog" / "site"

    assert sorted(demo.PAGE) == sorted(path.name for path in folder.iterdir())
    for name in demo.PAGE:
        assert (site / name).read_bytes() == (folder / name).read_bytes()


def test_page_is_always_light_and_loads_only_its_own_files() -> None:
    """Except the shared menu, which the page can do without."""
    folder = ROOT / "src" / "colombia_medicines_catalog" / "site"
    html = (folder / "index.html").read_text(encoding="utf-8")

    assert '<meta name="color-scheme" content="only light">' in html
    loaded = re.findall(
        r'<(?:link rel="stylesheet" href|script [^>]*src)="([^"]+)"', html
    )
    assert set(loaded) - {"/menu.css", "/menu.js"} <= set(demo.PAGE)
    for name in ("portfolio.css", "style.css"):
        css = (folder / name).read_text(encoding="utf-8")
        assert "prefers-color-scheme" not in css
        assert set(re.findall(r'url\("([^"]+)"\)', css)) <= set(demo.PAGE)
    for name in ("app.js", "catalog.js", "overview.js", "portfolio.js"):
        code = (folder / name).read_text(encoding="utf-8")
        assert set(re.findall(r'from "\./([^"]+)"', code)) <= set(demo.PAGE)


def test_data_has_one_row_per_presentation(site: Path, release: Path) -> None:
    rows = read_rows(site)

    assert len(rows) == presentations(release)
    assert read_meta(site)["columns"] == [*COLUMNS, "registro", "texto"]
    assert all(len(row) == len(COLUMNS) + 2 for row in rows)


def test_a_registration_has_one_number(site: Path, release: Path) -> None:
    with duckdb.connect() as connection:
        keys = dict(
            connection.execute(
                f"{texts_query(release)} "
                "SELECT cum, (source_dataset, expediente) FROM textos"
            ).fetchall()
        )
    numbers = {row[0]: row[-2] for row in read_rows(site)}

    pairs = {(numbers[cum], keys[cum]) for cum in numbers}
    # One number per registration, and one registration per number.
    assert len(pairs) == len({number for number, _ in pairs})
    assert len(pairs) == len({key for _, key in pairs})
    assert sorted({number for number, _ in pairs}) == list(range(1, len(pairs) + 1))


@pytest.mark.parametrize("text", SEARCHES)
def test_rows_in_order_give_what_the_search_gives(
    site: Path, release: Path, text: str
) -> None:
    """The page keeps the rows that have every word, in their text or in a name
    of one of their substances, in file order. It groups them by registration
    number, in the order it first meets them.

    Done here with DuckDB's own normalization of the words, it must give
    the same registrations, with the same presentations in the same order,
    as `colmed search`.
    """
    words = [normalized(word) for word in text.split()]
    names = read_substances(site)
    place = read_meta(site)["columns"].index("sustancias")
    mentions = substances.mentions(text.split())

    def has(row: list[Any], number: int) -> bool:
        wanted = {
            name.of.name
            for one in mentions
            if one.start <= number < one.stop
            for name in one.names
        }
        return words[number] in row[-1] or any(
            names[i][0] in wanted for i in row[place]
        )

    kept = [
        row for row in read_rows(site) if all(has(row, n) for n in range(len(words)))
    ]
    groups: dict[int, list[str]] = {}
    for row in kept:
        groups.setdefault(row[-2], []).append(row[0])

    expected = search_registrations(release, text, limit=demo.LIMIT)
    assert (len(kept), len(groups)) == (expected.presentations, expected.registrations)
    assert list(groups.values())[: demo.LIMIT] == [
        [match.cum for match in group.presentations] for group in expected.groups
    ]


def test_searchable_text_is_lower_case_without_accents(site: Path) -> None:
    texts = [row[-1] for row in read_rows(site)]

    assert all(text == text.lower() for text in texts)
    assert not any(letter in text for text in texts for letter in "áéíóúñ")


def test_the_substances_of_the_release_have_their_names_and_code(site: Path) -> None:
    names = read_substances(site)
    place = read_meta(site)["columns"].index("sustancias")

    assert ["Ácido acetilsalicílico", ["Aspirina"], "R16CO5Y76E", False] in names
    # Only the ones that a presentation has, and all of them.
    used = {number for row in read_rows(site) for number in row[place]}
    assert used == set(range(len(names)))


def test_meta_tells_the_page_what_it_shows(site: Path, release: Path) -> None:
    manifest = json.loads((release / MANIFEST).read_text(encoding="utf-8"))

    meta = read_meta(site)

    assert meta == {
        "snapshot": manifest["snapshot"],
        "presentations": presentations(release),
        "registrations": len({row[-2] for row in read_rows(site)}),
        "columns": [*COLUMNS, "registro", "texto"],
        "registration_fields": list(REGISTRATION_FIELDS),
        "limit": demo.LIMIT,
        "license": manifest["license"],
        "attribution": manifest["attribution"],
        "release_url": (f"{demo.REPOSITORY}/releases/tag/data-{manifest['snapshot']}"),
        "repository": demo.REPOSITORY,
        "substances": {
            "repository": substances.source()["repository"],
            "commit": substances.source()["commit"],
            "license": substances.source()["license"],
        },
    }


def test_same_release_builds_the_same_data(
    site: Path, release: Path, tmp_path: Path
) -> None:
    again = tmp_path / "site"
    demo.build_site(release, again)

    for name in (demo.ROWS, demo.SUBSTANCES, demo.META, demo.OVERVIEW):
        assert (again / demo.DATA / name).read_bytes() == (
            site / demo.DATA / name
        ).read_bytes(), name


def test_building_again_replaces_the_old_site(release: Path, tmp_path: Path) -> None:
    dest = tmp_path / "site"
    dest.mkdir()
    (dest / "old.html").write_text("old", encoding="utf-8")

    demo.build_site(release, dest)

    assert not (dest / "old.html").exists()
    assert (dest / "index.html").is_file()


def test_release_without_a_needed_table_is_refused(
    release: Path, tmp_path: Path
) -> None:
    partial = tmp_path / "partial"
    partial.mkdir()
    for path in release.iterdir():
        if path.name != "roles.parquet":
            (partial / path.name).write_bytes(path.read_bytes())

    with pytest.raises(demo.DemoError) as error:
        demo.build_site(partial, tmp_path / "site")

    assert error.value.problems == (f"no roles.parquet in {partial}",)
    assert not (tmp_path / "site").exists()


def test_cli_demo_builds_the_site_and_says_what_it_holds(
    release: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = tmp_path / "site"

    assert main(["demo", "--release", str(release), "--dest", str(dest)]) == 0

    out = capsys.readouterr().out.splitlines()
    size = (dest / demo.DATA / demo.ROWS).stat().st_size
    snapshot = read_meta(dest)["snapshot"]
    assert out == [
        f"Search demo for the snapshot of {snapshot} written to {dest}",
        f"  {presentations(release):,} presentations, data {size / 1e6:.1f} MB",
        "  100.0% of them with an ingredient of the list of names",
        f"  Try it: uv run python -m http.server --directory {dest}",
    ]


def test_cli_demo_reports_a_missing_table(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    assert main(["demo", "--release", str(empty), "--dest", str(tmp_path / "s")]) == 1

    out = capsys.readouterr().out.splitlines()
    assert out[0] == "The search demo could not be built:"
    assert f"  - no registros.parquet in {empty}" in out


def test_cli_demo_without_a_release_says_what_to_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["demo"]) == 1

    assert capsys.readouterr().out == (
        f"No release in {Path('data') / 'release'}; run `colmed export` first, "
        "or pass --release\n"
    )

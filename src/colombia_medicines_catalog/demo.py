"""The search demo: a static site that searches one release in the browser.

`build_site` writes the page (the files of site/) and its data:

- data/presentaciones.ndjson.gz: one JSON array per line and presentation,
  with the columns of a search match, `registro`, a number that the
  presentations of one registration share, and `texto`, the searchable text
  in lower case and without accents. `sustancias` has the place of each
  substance in the next file. The lines are in the order of the
  search, so the page groups the lines that match by `registro`, in the
  order it first meets them, as `colmed search` does.
- data/substances.json: the substances of the release, each with its name, its
  other names, its UNII and whether a person reviewed the code. See
  `substances.py`.
- data/meta.json: the snapshot, the counts, the columns, the fields that a
  registration shows once, the license and the attribution, and the links
  the page shows.
- data/overview.json: the counts that the page draws before a search. See
  `overview.py`.

The presentations are found by the same queries as `colmed search`, so the page
and the command find the same registrations and presentations, in the same
order.
The browser cannot read the files of a GitHub release from another site, so
the site carries its own copy of the data.
"""

import gzip
import json
import shutil
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import duckdb

from colombia_medicines_catalog import export, search, substances
from colombia_medicines_catalog.overview import overview

REPOSITORY = "https://github.com/juandavidalvarez9/colombia-medicines-catalog"
DEFAULT_DEST = Path("data") / "demo"
DATA = "data"
ROWS = "presentaciones.ndjson.gz"
SUBSTANCES = "substances.json"
META = "meta.json"
OVERVIEW = "overview.json"
# The page. portfolio.* and atkinson.* are copies: their source is in the
# repository juandavidalvarez9.github.io, in static/.
PAGE = (
    "index.html",
    "app.js",
    "catalog.js",
    "overview.js",
    "style.css",
    "portfolio.css",
    "portfolio.js",
    "atkinson.woff2",
    "atkinson-license.txt",
)
LIMIT = 20  # registrations the page shows at first, as `colmed search` does


class DemoError(Exception):
    """The demo site could not be built."""

    def __init__(self, problems: tuple[str, ...]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class DemoReport:
    """What a built site holds."""

    folder: Path
    snapshot: str
    presentations: int
    data_bytes: int
    named: float  # the part of the presentations with a known substance


def build_site(release: Path, dest: Path) -> DemoReport:
    """Write the demo site for the release at `release` to `dest`.

    The site is written next to `dest` and then put in its place, so `dest`
    is either the old site or the whole new one. Raises `DemoError` when the
    release lacks a table that the search needs.
    """
    missing = search.missing_tables(release)
    if missing:
        raise DemoError(missing)
    manifest = json.loads((release / export.MANIFEST).read_text(encoding="utf-8"))
    columns = [*search.COLUMNS, "registro", "texto"]

    work = dest.with_name(f"{dest.name}.tmp")
    shutil.rmtree(work, ignore_errors=True)
    (work / DATA).mkdir(parents=True)
    page = files("colombia_medicines_catalog") / "site"
    for name in PAGE:
        (work / name).write_bytes((page / name).read_bytes())

    with duckdb.connect() as connection:
        # A registration's number is its place among the registrations, in
        # the order the search first meets them.
        rows = connection.execute(
            f"{search.texts_query(release)}, "
            "ordered AS (SELECT *, "
            f"row_number() OVER (ORDER BY {search.ORDER}) AS position "
            "FROM textos), "
            "firsts AS (SELECT source_dataset, expediente, "
            "row_number() OVER (ORDER BY min(position)) AS registro "
            "FROM ordered GROUP BY ALL) "
            f"SELECT {', '.join(columns)} FROM ordered "
            "JOIN firsts USING (source_dataset, expediente) ORDER BY position"
        ).fetchall()
    place = columns.index("sustancias")
    known = substances.load()
    used = sorted({id for row in rows for id in row[place] or ()})
    number = {id: index for index, id in enumerate(used)}
    # mtime=0 and no file name keep the bytes the same for the same release.
    with (
        (work / DATA / ROWS).open("wb") as raw,
        gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as packed,
    ):
        for row in rows:
            cells = list(row)
            cells[place] = [number[id] for id in row[place] or ()]
            line = json.dumps(cells, ensure_ascii=False, separators=(",", ":"))
            packed.write(line.encode("utf-8") + b"\n")

    snapshot = manifest["snapshot"]
    origin = substances.source()
    meta = {
        "snapshot": snapshot,
        "presentations": len(rows),
        "registrations": len({row[-2] for row in rows}),
        "columns": columns,
        "registration_fields": list(search.REGISTRATION_FIELDS),
        "limit": LIMIT,
        "license": manifest["license"],
        "attribution": manifest["attribution"],
        "release_url": f"{REPOSITORY}/releases/tag/data-{snapshot}",
        "repository": REPOSITORY,
        "substances": {key: origin[key] for key in ("repository", "commit", "license")},
    }
    names = [
        [one.name, list(one.other_names), one.unii, one.unii_reviewed]
        for one in (known[id] for id in used)
    ]
    for name, content, indent in (
        (META, meta, 2),
        (SUBSTANCES, names, None),
        (OVERVIEW, overview(release), None),
    ):
        (work / DATA / name).write_text(
            json.dumps(content, indent=indent, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    shutil.rmtree(dest, ignore_errors=True)
    work.rename(dest)
    return DemoReport(
        folder=dest,
        snapshot=snapshot,
        presentations=len(rows),
        data_bytes=(dest / DATA / ROWS).stat().st_size,
        named=sum(bool(row[place]) for row in rows) / max(len(rows), 1),
    )

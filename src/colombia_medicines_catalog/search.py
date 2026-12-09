"""Search a release for presentations by name, ingredient, code or company.

A presentation matches when its searchable text contains every word of the
search, in any order. Case and accents do not matter: `lidocaina` finds
`LIDOCAÍNA`, and `oftálmica` finds `OFTALMICA` (and `ñ` counts as `n`).
Each word is matched as written, so `%` and `_` are plain characters.

The searchable text of a presentation joins its product name, registration
number, CUM code (`expedientecum`-`consecutivocum`), expediente, active
ingredients, ATC codes and names, holders and the companies in its roles.
The package description is left out: words such as "caja" or "frasco" would
match almost every presentation.

Valid registrations come first, then active CUM codes, then the product name
and the presentations of each registration in number order.
"""

from dataclasses import dataclass, fields
from pathlib import Path

import duckdb

from colombia_medicines_catalog import export
from colombia_medicines_catalog.contract import quote_text

DEFAULT_RELEASES = export.DEFAULT_DEST
NEEDED = ("registros", "presentaciones", "titulares", "composicion", "atc", "roles")
# The order of the matches: valid registrations first, then active CUM codes,
# then the product name and the presentations of each registration in order.
ORDER = (
    "estadoregistro IS DISTINCT FROM 'Vigente', estadocum IS DISTINCT FROM "
    "'Activo', producto, expedientecum, try_cast(consecutivocum AS BIGINT), cum"
)
EMPTY = (
    "nothing to search for; write at least one word, such as "
    "`colmed search acetaminofen`"
)


class SearchError(Exception):
    """The search could not run."""

    def __init__(self, problems: tuple[str, ...]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Match:
    """One presentation that matches, with what a reader needs to tell it apart."""

    cum: str
    producto: str | None
    empaque: str | None
    principios: str | None
    forma: str | None
    estadoregistro: str | None
    estadocum: str | None
    titulares: str | None
    registrosanitario: str | None


COLUMNS = tuple(field.name for field in fields(Match))


@dataclass(frozen=True)
class SearchResult:
    """How many presentations match, and the first ones, in order."""

    total: int
    matches: list[Match]


def search(folder: Path | None, text: str, limit: int) -> SearchResult:
    """Presentations in the release at `folder` that contain every word of `text`.

    Without a folder, searches the newest release in `data/release`. Raises
    `SearchError` when the text has no words, when there is no release, or
    when the release lacks a table the search needs.
    """
    words = text.split()
    if not words:
        raise SearchError((EMPTY,))
    if folder is None:
        folder = latest_release(DEFAULT_RELEASES)
    if folder is None:
        raise SearchError(
            (
                f"no release in {DEFAULT_RELEASES}; run `colmed export` first, "
                "or pass --release",
            )
        )
    missing = missing_tables(folder)
    if missing:
        raise SearchError(missing)

    conditions = " AND ".join(
        "contains(texto, lower(strip_accents(?)))" for _word in words
    )
    with duckdb.connect() as connection:
        rows = connection.execute(
            f"{texts_query(folder)} "
            f"SELECT {', '.join(COLUMNS)}, count(*) OVER () "
            f"FROM textos WHERE {conditions} ORDER BY {ORDER} LIMIT ?",
            [*words, limit],
        ).fetchall()
    return SearchResult(
        total=int(rows[0][-1]) if rows else 0,
        matches=[Match(*row[:-1]) for row in rows],
    )


def latest_release(releases: Path) -> Path | None:
    """The newest finished release folder, named after its snapshot date."""
    found = [
        folder
        for folder in releases.glob("*")
        if export.SNAPSHOT_NAME.fullmatch(folder.name)
        and (folder / export.MANIFEST).is_file()
    ]
    return max(found, key=lambda folder: folder.name, default=None)


def missing_tables(folder: Path) -> tuple[str, ...]:
    """What the release at `folder` lacks for a search, if anything."""
    return tuple(
        f"no {name}.parquet in {folder}"
        for name in NEEDED
        if not (folder / f"{name}.parquet").is_file()
    )


def texts_query(folder: Path) -> str:
    """A WITH clause that defines `textos`: one row per presentation.

    Besides the columns of a `Match`, each row has `texto`, the searchable
    text in lower case and without accents, and the columns `ORDER` needs.
    """

    def table(name: str) -> str:
        return f"read_parquet({quote_text(str(folder / f'{name}.parquet'))})"

    presentation = "source_dataset, expediente, consecutivocum"
    cum = "r.expedientecum || '-' || p.consecutivocum"
    return (
        "WITH "
        f"principios AS (SELECT {presentation}, "
        "string_agg(DISTINCT principioactivo, ' + ' ORDER BY principioactivo) "
        f"AS principios FROM {table('composicion')} GROUP BY ALL), "
        f"titulares AS (SELECT {presentation}, "
        "string_agg(DISTINCT titular, ' / ' ORDER BY titular) AS titulares "
        f"FROM {table('titulares')} GROUP BY ALL), "
        f"codigos AS (SELECT {presentation}, "
        "string_agg(concat_ws(' ', atc, descripcionatc), ' | ') AS codigos "
        f"FROM {table('atc')} GROUP BY ALL), "
        f"companias AS (SELECT {presentation}, "
        "string_agg(nombrerol, ' | ') AS companias "
        f"FROM {table('roles')} GROUP BY ALL), "
        "textos AS ("
        f"SELECT {cum} AS cum, r.expedientecum, p.consecutivocum, p.producto, "
        "p.descripcioncomercial AS empaque, principios, r.formafarmaceutica AS forma, "
        "r.estadoregistro, p.estadocum, titulares, p.registrosanitario, "
        "lower(strip_accents(concat_ws(' | ', p.producto, p.registrosanitario, "
        f"{cum}, p.expediente, principios, codigos, titulares, companias))) AS texto "
        f"FROM {table('presentaciones')} AS p "
        f"JOIN {table('registros')} AS r USING (source_dataset, expediente) "
        f"LEFT JOIN principios USING ({presentation}) "
        f"LEFT JOIN titulares USING ({presentation}) "
        f"LEFT JOIN codigos USING ({presentation}) "
        f"LEFT JOIN companias USING ({presentation}))"
    )

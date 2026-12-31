"""Search a release for presentations by name, ingredient, code or company.

A presentation matches when its searchable text contains every word of the
search, in any order. Case and accents do not matter: `lidocaina` finds
`LIDOCAÍNA`, and `oftálmica` finds `OFTALMICA` (and `ñ` counts as `n`).
Each word is matched as written, so `%` and `_` are plain characters.

The words that are a whole name of an active ingredient, or its UNII, also
match the presentations that have that ingredient under another name:
`aspirina 100` finds `ACIDO ACETIL SALICILICO` with 100 in its name. The names
and the codes are in `substances.py`. The search only finds more with them;
`as_written` leaves them out.

The searchable text of a presentation joins its product name, registration
number, CUM code (`expedientecum`-`consecutivocum`), expediente, active
ingredients, ATC codes and names, holders and the companies in its roles.
The package description is left out: words such as "caja" or "frasco" would
match almost every presentation.

Valid registrations come first, then active CUM codes, then the product name
and the presentations of each registration in number order.

`search_registrations` groups the matches by registration (expediente): a
registration comes where its first match came, with its matching
presentations in the same order. What all of them share, such as the product
or the holder, is the registration's; what differs, such as the package or
the CUM status, is each presentation's.
"""

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import duckdb

from colombia_medicines_catalog import export, substances
from colombia_medicines_catalog.sql import quote_text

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
    # The substances its ingredients name: the `id` of each in `substances.py`.
    sustancias: tuple[str, ...] = ()


COLUMNS = tuple(column.name for column in fields(Match))
# A registration has these once, whatever its presentation. In the snapshot
# of 2026-11-16 the one that differs most between the presentations of a
# registration is the holder, in 122 of 36,180 registrations (0.34%).
REGISTRATION_FIELDS = (
    "producto",
    "registrosanitario",
    "principios",
    "forma",
    "estadoregistro",
    "titulares",
)


@dataclass(frozen=True)
class Registration:
    """A registration that matches, with its presentations that match, in order."""

    presentations: list[Match]
    # What found it, when no presentation has every word written: the names of
    # its substances that the search has in place of the words missing.
    found_by: tuple[substances.Name, ...] = field(default=())

    def substances(self) -> list[substances.Substance]:
        """The substances of its presentations, in the order they are met."""
        known = substances.load()
        ids = [id for match in self.presentations for id in match.sustancias]
        return [known[id] for id in dict.fromkeys(ids)]

    def shared(self) -> dict[str, str | None]:
        """The registration's fields that all its presentations have alike."""
        return {
            name: getattr(self.presentations[0], name)
            for name in REGISTRATION_FIELDS
            if len({getattr(match, name) for match in self.presentations}) == 1
        }

    def own(self) -> tuple[str, ...]:
        """The registration's fields that differ between its presentations."""
        shared = self.shared()
        return tuple(name for name in REGISTRATION_FIELDS if name not in shared)


@dataclass(frozen=True)
class GroupedResult:
    """How many presentations and registrations match, and the first ones."""

    presentations: int
    registrations: int
    groups: list[Registration]
    # The registrations that only another name of an ingredient found.
    by_name: int = 0


@dataclass(frozen=True)
class SearchResult:
    """How many presentations match, and the first ones, in order."""

    total: int
    matches: list[Match]


def search(
    folder: Path | None, text: str, limit: int, *, as_written: bool = False
) -> SearchResult:
    """Presentations in the release at `folder` that have every word of `text`.

    With `as_written`, only as INVIMA writes them, without the other names.

    Without a folder, searches the newest release in `data/release`. Raises
    `SearchError` when the text has no words, when there is no release, or
    when the release lacks a table the search needs.
    """
    words, folder = _prepare(folder, text)
    asked = _Words(words, as_written)
    with duckdb.connect() as connection:
        rows = connection.execute(
            f"{texts_query(folder)} "
            f"SELECT {', '.join(COLUMNS)}, count(*) OVER () "
            f"FROM textos WHERE {asked.match()} ORDER BY {ORDER} LIMIT $most",
            {**asked.parameters, "most": limit},
        ).fetchall()
    return SearchResult(
        total=int(rows[0][-1]) if rows else 0,
        matches=[_match(row) for row in rows],
    )


def search_registrations(
    folder: Path | None, text: str, limit: int, *, as_written: bool = False
) -> GroupedResult:
    """The search, grouped by registration; `limit` counts registrations.

    Raises `SearchError` as `search` does.
    """
    words, folder = _prepare(folder, text)
    asked = _Words(words, as_written)
    matching, written = asked.match(), asked.written()
    with duckdb.connect() as connection:
        rows = connection.execute(
            f"{texts_query(folder)}, "
            f"matched AS (SELECT *, {written} AS escritas, "
            f"row_number() OVER (ORDER BY {ORDER}) AS position "
            f"FROM textos WHERE {matching}), "
            "registrations AS (SELECT source_dataset, expediente, "
            "row_number() OVER (ORDER BY min(position)) AS rank, "
            "bool_and(list_contains(escritas, false)) AS por_nombre "
            "FROM matched GROUP BY ALL) "
            f"SELECT {', '.join(COLUMNS)}, rank, por_nombre, escritas, "
            "(SELECT count(*) FROM matched), (SELECT count(*) FROM registrations), "
            "(SELECT count(*) FROM registrations WHERE por_nombre) "
            "FROM matched JOIN registrations USING (source_dataset, expediente) "
            "WHERE rank <= $most ORDER BY rank, position",
            {**asked.parameters, "most": limit},
        ).fetchall()
    groups: dict[int, Registration] = {}
    for row in rows:
        match = _match(row)
        rank, by_name, has = row[len(COLUMNS) : len(COLUMNS) + 3]
        if rank not in groups:
            groups[rank] = Registration([], asked.names(match, has) if by_name else ())
        groups[rank].presentations.append(match)
    return GroupedResult(
        presentations=int(rows[0][-3]) if rows else 0,
        registrations=int(rows[0][-2]) if rows else 0,
        groups=list(groups.values()),
        by_name=int(rows[0][-1]) if rows else 0,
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


def _prepare(folder: Path | None, text: str) -> tuple[list[str], Path]:
    """The words of `text` and the release to search, or why there are none."""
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
    return words, folder


def _match(row: tuple[Any, ...]) -> Match:
    values = dict(zip(COLUMNS, row, strict=False))
    return Match(**{**values, "sustancias": tuple(values["sustancias"] or ())})


class _Words:
    """The conditions of a search in SQL.

    `parameters` has the values of the conditions made so far: DuckDB refuses
    one that a query does not use, so read it after making them.
    """

    def __init__(self, words: list[str], as_written: bool) -> None:
        self.words = words
        self.mentions = [] if as_written else substances.mentions(words)
        self.parameters: dict[str, Any] = {}
        self._written = [
            f"contains(texto, lower(strip_accents({self._parameter(word)})))"
            for word in words
        ]

    def _parameter(self, value: Any) -> str:
        name = f"p{len(self.parameters)}"
        self.parameters[name] = value
        return f"${name}"

    def _ways(self, *, codes_only: bool) -> list[str]:
        """How each word can match: written, or as part of a name."""
        ways = []
        for place, written in enumerate(self._written):
            ids = [
                name.of.id
                for one in self.mentions
                if one.start <= place < one.stop
                for name in one.names
                if name.is_code or not codes_only
            ]
            has = f"list_has_any(sustancias, {self._parameter(ids)})" if ids else ""
            ways.append(f"({written} OR {has})" if has else written)
        return ways

    def match(self) -> str:
        """Every word is written, or is part of a name or a UNII."""
        return " AND ".join(self._ways(codes_only=False))

    def written(self) -> str:
        """A list that says of each word if it is written, or is a UNII."""
        return f"[{', '.join(self._ways(codes_only=True))}]"

    def names(self, match: Match, written: list[bool]) -> tuple[substances.Name, ...]:
        """The names that found a presentation, for the words not written."""
        return tuple(
            dict.fromkeys(
                name
                for one in self.mentions
                if not all(written[one.start : one.stop])
                for name in one.names
                if name.of.id in match.sustancias
            )
        )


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
    text in lower case and without accents, the registration's key
    (`source_dataset`, `expediente`), and the columns `ORDER` needs.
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
        "nombradas AS (SELECT DISTINCT principioactivo, t.substance AS id "
        f"FROM (SELECT DISTINCT principioactivo FROM {table('composicion')}) "
        f"JOIN {substances.read(substances.TEXTS)} AS t "
        f"ON t.text = {substances.key('principioactivo')}), "
        f"sustancias AS (SELECT {presentation}, "
        "list(DISTINCT id ORDER BY id) AS sustancias "
        f"FROM {table('composicion')} JOIN nombradas USING (principioactivo) "
        "GROUP BY ALL), "
        "textos AS ("
        f"SELECT {cum} AS cum, source_dataset, expediente, r.expedientecum, "
        "p.consecutivocum, p.producto, "
        "p.descripcioncomercial AS empaque, principios, r.formafarmaceutica AS forma, "
        "r.estadoregistro, p.estadocum, titulares, p.registrosanitario, "
        "sustancias.sustancias, "
        "lower(strip_accents(concat_ws(' | ', p.producto, p.registrosanitario, "
        f"{cum}, p.expediente, principios, codigos, titulares, companias))) AS texto "
        f"FROM {table('presentaciones')} AS p "
        f"JOIN {table('registros')} AS r USING (source_dataset, expediente) "
        f"LEFT JOIN principios USING ({presentation}) "
        f"LEFT JOIN titulares USING ({presentation}) "
        f"LEFT JOIN codigos USING ({presentation}) "
        f"LEFT JOIN companias USING ({presentation}) "
        f"LEFT JOIN sustancias USING ({presentation}))"
    )

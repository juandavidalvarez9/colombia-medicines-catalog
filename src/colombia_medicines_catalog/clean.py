"""Clean a downloaded copy: dates, fill values and "SIN DATO".

The rules come from a profile of the four datasets on datos.gov.co
(2026-12-07, source version of 2026-11-16). Each rule is a SQL expression,
so DuckDB applies it to every row at once.

Dates. The four date columns are read with the type the source contract
declares for that dataset: text is month first (`12/20/1999`), calendar_date
is ISO (`1999-12-20T00:00:00.000`). The cleaned date is a DATE, and the
column `<name>_note` says why it is empty, or why it deserves a second look:

- `empty`: the source has no date;
- `fill value <date>`: a date before 1901 or after 2199, which no
  registration can have. The source uses 3000-01-01, 3000-12-31 and
  1900-01-01 this way. The date becomes empty;
- `unreadable: <text>`: the text is not a date in the expected shape. The
  date becomes empty, and the note keeps the original;
- `possible migration date`: 1999-01-01 as the issue date and 2006-11-10 as
  the activation date. Each appears thousands of times in all three large
  datasets, which fits a bulk load more than a real event, but nothing
  proves the date false. The date is kept.

"SIN DATO". In descriptions it stands where a line break was
(`CAPSULASSIN DATOBLANDAS` was "CAPSULAS / BLANDAS"), so it becomes a space.
As the whole value of a field it means "no data", so the field becomes empty.

Every row of the copy is kept. The quality report counts how many values
each rule changed, by column.
"""

import csv
import datetime
import io
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from colombia_medicines_catalog import download
from colombia_medicines_catalog.contract import quote_name, quote_text
from colombia_medicines_catalog.source_contract import SourceContract

DEFAULT_DEST = Path("data", "clean")
OUTPUT = "clean.parquet"
QUALITY = "quality.csv"
DATE_COLUMNS = ("fechaexpedicion", "fechavencimiento", "fechaactivo", "fechainactivo")
DATE_FORMATS = {"text": "%m/%d/%Y", "calendar_date": "%Y-%m-%dT%H:%M:%S.%g"}
FIRST_PLAUSIBLE_DATE = "1901-01-01"
LAST_PLAUSIBLE_DATE = "2199-12-31"
POSSIBLE_MIGRATION_DATES = {
    "fechaexpedicion": "1999-01-01",
    "fechaactivo": "2006-11-10",
}
MISSING = "SIN DATO"
INSIDE = "SIN DATO inside the text"
WHOLE = "SIN DATO as the whole value"


class CleanError(Exception):
    """A copy could not be cleaned."""


@dataclass(frozen=True)
class CleanReport:
    """What cleaning one copy did."""

    dataset_id: str
    version: int
    rows_in: int
    rows_out: int
    output: Path
    quality_file: Path
    # (column, rule, rows), in the order of the columns
    quality: tuple[tuple[str, str, int], ...]

    @property
    def updated_at(self) -> datetime.datetime:
        return datetime.datetime.fromtimestamp(self.version, datetime.UTC)


def date_sql(column: str, declared_type: str) -> tuple[str, str]:
    """SQL for a cleaned date column and for its note, from the raw text."""
    name = quote_name(column)
    parsed = f"try_strptime({name}, {quote_text(DATE_FORMATS[declared_type])})::DATE"
    empty = f"({name} IS NULL OR trim({name}) = '')"
    implausible = (
        f"({parsed} < DATE '{FIRST_PLAUSIBLE_DATE}' "
        f"OR {parsed} > DATE '{LAST_PLAUSIBLE_DATE}')"
    )
    value = f"CASE WHEN {empty} OR {implausible} THEN NULL ELSE {parsed} END"
    migration = POSSIBLE_MIGRATION_DATES.get(column)
    migration_case = (
        f"WHEN {parsed} = DATE '{migration}' THEN 'possible migration date' "
        if migration
        else ""
    )
    note = (
        f"CASE WHEN {empty} THEN 'empty' "
        f"WHEN {parsed} IS NULL THEN 'unreadable: ' || {name} "
        f"WHEN {implausible} THEN 'fill value ' || strftime({parsed}, '%Y-%m-%d') "
        f"{migration_case}END"
    )
    return value, note


def text_sql(column: str) -> str:
    """SQL for a cleaned text column: the "SIN DATO" rules."""
    name = quote_name(column)
    missing = quote_text(MISSING)
    return (
        f"CASE WHEN trim({name}) = {missing} THEN NULL "
        f"WHEN contains({name}, {missing}) THEN "
        f"trim(regexp_replace(replace({name}, {missing}, ' '), ' {{2,}}', ' ', 'g')) "
        f"ELSE {name} END"
    )


def clean_copy(
    folder: Path, dataset_id: str, contract: SourceContract, dest: Path
) -> CleanReport:
    """Clean a finished copy into `dest/<dataset id>/<version>/`.

    Raises `CleanError` when the copy breaks the source contract: the rules
    rely on the columns and types it promises.
    """
    check = download.check_copy(folder, dataset_id, contract)
    if not check.ok:
        raise CleanError(
            f"the copy in {folder} breaks the source contract: "
            + "; ".join(check.problems)
        )
    columns = contract.datasets[dataset_id].columns
    manifest = json.loads((folder / download.MANIFEST).read_text(encoding="utf-8"))
    pages = [str(folder / page["file"]) for page in manifest["pages"]]
    out = dest / dataset_id / folder.name
    output = out / OUTPUT

    with duckdb.connect() as connection:
        _run(connection, f"CREATE TABLE raw AS SELECT * FROM {_read(pages, columns)}")
        out.mkdir(parents=True, exist_ok=True)
        partial = output.with_name(output.name + ".partial")
        _run(
            connection,
            f"COPY (SELECT {_cleaned(dataset_id, columns)} FROM raw) "
            f"TO {quote_text(str(partial))} (FORMAT parquet)",
        )
        partial.replace(output)

        rows_in = _count(connection, "SELECT count(*) FROM raw")
        rows_out = _count(
            connection, f"SELECT count(*) FROM read_parquet({quote_text(str(output))})"
        )
        # check_copy counted the rows of the pages; DuckDB must read and write
        # the same number. This can only fail if DuckDB loses rows.
        if rows_in != check.rows or rows_out != rows_in:  # pragma: no cover
            raise CleanError(
                f"{dataset_id}: {check.rows} rows in the copy, {rows_in} read, "
                f"{rows_out} written"
            )
        quality = _quality(connection, columns, output)

    quality_file = out / QUALITY
    _write_quality(quality_file, dataset_id, check.version, quality)
    return CleanReport(
        dataset_id, check.version, rows_in, rows_out, output, quality_file, quality
    )


def _read(pages: list[str], columns: Mapping[str, str]) -> str:
    """SQL that reads the raw pages, every column as text."""
    files = "[" + ", ".join(quote_text(page) for page in pages) + "]"
    types = ", ".join(f"{quote_text(name)}: 'VARCHAR'" for name in columns)
    return f"read_json({files}, format = 'array', columns = {{{types}}})"


def _cleaned(dataset_id: str, columns: Mapping[str, str]) -> str:
    """SQL select list of the cleaned columns, in the order of the contract."""
    selected = [f"{quote_text(dataset_id)} AS source_dataset"]
    for name, declared_type in columns.items():
        if name in DATE_COLUMNS:
            value, note = date_sql(name, declared_type)
            selected += [
                f"{value} AS {quote_name(name)}",
                f"{note} AS {quote_name(name + '_note')}",
            ]
        elif declared_type == "text":
            selected.append(f"{text_sql(name)} AS {quote_name(name)}")
        else:
            selected.append(quote_name(name))
    return ", ".join(selected)


def _quality(
    connection: duckdb.DuckDBPyConnection, columns: Mapping[str, str], output: Path
) -> tuple[tuple[str, str, int], ...]:
    """How many values each rule changed, by column, in contract order."""
    counts: dict[tuple[str, str], int] = {}

    text_columns = [
        name
        for name, kind in columns.items()
        if kind == "text" and name not in DATE_COLUMNS
    ]
    missing = quote_text(MISSING)
    aggregates = []
    for name in text_columns:
        column = quote_name(name)
        # count(*) FILTER gives 0 for a column with no values; count_if gives null.
        aggregates += [
            f"count(*) FILTER (WHERE trim({column}) = {missing})",
            f"count(*) FILTER (WHERE contains({column}, {missing}) "
            f"AND trim({column}) <> {missing})",
        ]
    totals = _one(connection, f"SELECT {', '.join(aggregates)} FROM raw")
    for index, name in enumerate(text_columns):
        counts[(name, WHOLE)] = totals[2 * index]
        counts[(name, INSIDE)] = totals[2 * index + 1]

    parquet = f"read_parquet({quote_text(str(output))})"
    for name in DATE_COLUMNS:
        note = quote_name(name + "_note")
        rows = _run(
            connection,
            f"SELECT CASE WHEN {note} LIKE 'unreadable: %' THEN 'unreadable' "
            f"ELSE {note} END AS rule, count(*) FROM {parquet} "
            f"WHERE {note} IS NOT NULL GROUP BY rule",
        )
        for rule, number in rows:
            counts[(name, rule)] = number

    return tuple(
        (name, rule, number)
        for name in columns
        for (column, rule), number in sorted(counts.items())
        if column == name and number
    )


def _run(connection: duckdb.DuckDBPyConnection, query: str) -> list[tuple[Any, ...]]:
    """Run a query and read its whole result, as DuckDB 2 requires."""
    return connection.execute(query).fetchall()


def _one(connection: duckdb.DuckDBPyConnection, query: str) -> tuple[Any, ...]:
    """The single row of an aggregate query."""
    ((*row,),) = _run(connection, query)
    return tuple(row)


def _count(connection: duckdb.DuckDBPyConnection, query: str) -> int:
    return int(_one(connection, query)[0])


def _write_quality(
    path: Path, dataset_id: str, version: int, quality: tuple[tuple[str, str, int], ...]
) -> None:
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(["dataset", "version", "column", "rule", "rows"])
    for column, rule, rows in quality:
        writer.writerow([dataset_id, version, column, rule, rows])
    partial = path.with_name(path.name + ".partial")
    partial.write_text(text.getvalue(), encoding="utf-8")
    partial.replace(path)

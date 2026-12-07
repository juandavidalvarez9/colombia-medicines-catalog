"""Split the clean rows into one table per entity.

INVIMA publishes each dataset as one flat table. A profile of every row of
vigentes (version of 2026-11-16) showed how that table is built: for each
presentation (expediente + consecutivocum), the rows are every combination
of four lists (its active ingredients, routes, ATC codes and roles), and the
other columns belong either to the registration or to the presentation. So
the clean rows split into seven tables:

- `registros`: one row per registration (source_dataset, expediente);
- `presentaciones`: one row per presentation, with the product name, which
  belongs to the presentation (one registration can cover several
  strengths);
- `composicion`, `vias`, `atc`, `roles`: the four lists, per presentation.
  A list is kept per presentation, not per registration, because in some
  registrations it differs between presentations;
- `titulares`: the holder names of each presentation. In a few
  presentations the source gives two names, paired with the rows without a
  pattern (a holder change applied halfway). Both names are kept; which row
  carried which is not.

Every key starts with `source_dataset`, so the four datasets can share the
tables without clashing. Column names are the source's.

The normalization checks its own assumptions on every run and writes
nothing when one fails: expediente equals expedientecum, a registration or
presentation never has two values in its own columns, and joining the tables
back gives exactly the clean rows (holder pairing aside). The monthly run
must stop, not guess, when INVIMA changes how the table is built.
"""

import datetime
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from colombia_medicines_catalog import clean, source
from colombia_medicines_catalog.contract import quote_name, quote_text

DEFAULT_SOURCE = clean.DEFAULT_DEST
DEFAULT_DEST = Path("data", "normalized")
SNAPSHOT = "snapshot.json"
REGISTRATION = ("source_dataset", "expediente")
PRESENTATION = ("source_dataset", "expediente", "consecutivocum")

# table -> (key, columns)
TABLES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "registros": (
        REGISTRATION,
        (
            "registrosanitario",
            "fechaexpedicion",
            "fechaexpedicion_note",
            "fechavencimiento",
            "fechavencimiento_note",
            "estadoregistro",
            "concentracion",
            "formafarmaceutica",
            "modalidad",
        ),
    ),
    "presentaciones": (
        PRESENTATION,
        (
            "producto",
            "cantidadcum",
            "descripcioncomercial",
            "estadocum",
            "fechaactivo",
            "fechaactivo_note",
            "fechainactivo",
            "fechainactivo_note",
            "muestramedica",
            "unidad",
            "ium",
        ),
    ),
    "titulares": (PRESENTATION, ("titular",)),
    "composicion": (
        PRESENTATION,
        ("principioactivo", "cantidad", "unidadmedida", "unidadreferencia"),
    ),
    "vias": (PRESENTATION, ("viaadministracion",)),
    "atc": (PRESENTATION, ("atc", "descripcionatc")),
    "roles": (PRESENTATION, ("nombrerol", "tiporol")),
}
# Tables with one row per key: their columns must not vary within a key.
ENTITIES = {"registros": "registration", "presentaciones": "presentation"}
# Joined back with the others, these rebuild the clean rows.
REBUILT_FROM = ("presentaciones", "registros", "composicion", "vias", "atc", "roles")
# In the clean rows but not in the tables: equal to expediente, checked.
DROPPED = ("expedientecum",)


class NormalizeError(Exception):
    """The clean data does not fit the table model."""

    def __init__(self, problems: tuple[str, ...]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class NormalizeReport:
    """What the normalization wrote and checked."""

    snapshot: str
    folder: Path
    versions: dict[str, int]
    tables: dict[str, int]
    registrations: dict[str, int]
    presentations: dict[str, int]
    rows_clean: int
    presentations_with_several_holders: int
    registrations_in_several_datasets: int


def normalize(clean_dir: Path, dest: Path) -> NormalizeReport:
    """Normalize the newest clean copy of each dataset into `dest/<snapshot>/`.

    The snapshot is named after the newest source version among the four.
    Raises `NormalizeError`, and writes nothing, when a clean copy is missing
    or the data does not fit the table model.
    """
    files: dict[str, Path] = {}
    missing = []
    for dataset in source.DATASETS:
        found = latest_clean(clean_dir, dataset.id)
        if found is None:
            missing.append(
                f"no clean copy of {dataset.id} in {clean_dir / dataset.id}; "
                "run `colmed clean` first"
            )
        else:
            files[dataset.id] = found
    if missing:
        raise NormalizeError(tuple(missing))

    versions = {dataset_id: int(path.parent.name) for dataset_id, path in files.items()}
    snapshot = (
        datetime.datetime.fromtimestamp(max(versions.values()), datetime.UTC)
        .date()
        .isoformat()
    )

    with duckdb.connect() as connection:
        parquet = ", ".join(quote_text(str(path)) for path in files.values())
        _run(
            connection,
            f"CREATE TABLE flat AS SELECT * FROM "
            f"read_parquet([{parquet}], union_by_name = true)",
        )
        problems = _mismatched_keys(connection)
        problems += _conflicts(connection)
        for name, (key, columns) in TABLES.items():
            listed = ", ".join(quote_name(c) for c in (*key, *columns))
            _run(
                connection,
                f"CREATE TABLE {name} AS SELECT DISTINCT {listed} FROM flat "
                f"ORDER BY ALL",
            )
        rows_clean, round_trip = _round_trip(connection)
        problems += round_trip
        if problems:
            raise NormalizeError(tuple(problems))

        tables = {
            name: _count(connection, f"SELECT count(*) FROM {name}") for name in TABLES
        }
        report = NormalizeReport(
            snapshot=snapshot,
            folder=dest / snapshot,
            versions=versions,
            tables=tables,
            registrations=_per_dataset(connection, "registros"),
            presentations=_per_dataset(connection, "presentaciones"),
            rows_clean=rows_clean,
            presentations_with_several_holders=_count(
                connection,
                "SELECT count(*) FROM (SELECT 1 FROM titulares "
                "GROUP BY source_dataset, expediente, consecutivocum "
                "HAVING count(*) > 1)",
            ),
            registrations_in_several_datasets=_count(
                connection,
                "SELECT count(*) FROM (SELECT expediente FROM registros "
                "GROUP BY expediente HAVING count(*) > 1)",
            ),
        )
        _write(connection, report)
    return report


def latest_clean(clean_dir: Path, dataset_id: str) -> Path | None:
    """The newest clean.parquet of a dataset, if there is one."""
    found = [
        folder / clean.OUTPUT
        for folder in (clean_dir / dataset_id).glob("*")
        if folder.name.isdigit() and (folder / clean.OUTPUT).is_file()
    ]
    return max(found, key=lambda path: int(path.parent.name), default=None)


def _mismatched_keys(connection: duckdb.DuckDBPyConnection) -> list[str]:
    rows = _run(
        connection,
        "SELECT source_dataset, count(*) FROM flat "
        "WHERE expedientecum IS DISTINCT FROM expediente GROUP BY ALL ORDER BY ALL",
    )
    return [
        f"{_n(number, 'row')} of {dataset_id} "
        f"{'has' if number == 1 else 'have'} expedientecum different from expediente"
        for dataset_id, number in rows
    ]


def _conflicts(connection: duckdb.DuckDBPyConnection) -> list[str]:
    """Columns that take more than one value within a registration or presentation."""
    problems = []
    for name, entity in ENTITIES.items():
        key, columns = TABLES[name]
        keys = ", ".join(quote_name(c) for c in key)
        # count(DISTINCT x) ignores nulls; a null next to a value is a conflict too.
        flags = ", ".join(
            f"(count(DISTINCT {quote_name(c)}) "
            f"+ (count(*) FILTER (WHERE {quote_name(c)} IS NULL) > 0)::INT > 1)::INT "
            f"AS {quote_name(c)}"
            for c in columns
        )
        sums = ", ".join(f"sum({quote_name(c)})" for c in columns)
        rows = _run(
            connection,
            f"SELECT source_dataset, {sums} FROM "
            f"(SELECT {keys}, {flags} FROM flat GROUP BY {keys}) "
            f"GROUP BY source_dataset ORDER BY source_dataset",
        )
        for dataset_id, *counts in rows:
            problems += [
                f"{column} differs within {_n(int(number), entity)} of {dataset_id}"
                for column, number in zip(columns, counts, strict=True)
                if number
            ]
    return problems


def _round_trip(connection: duckdb.DuckDBPyConnection) -> tuple[int, list[str]]:
    """Join the tables back and compare the result with the clean rows.

    Returns the number of clean rows and the differences found. EXCEPT ALL
    compares as multisets, so a duplicated clean row counts as missed.
    """
    joins = " ".join(
        f"JOIN {name} USING ({', '.join(TABLES[name][0])})" for name in REBUILT_FROM[1:]
    )
    rebuilt = f"SELECT * FROM {REBUILT_FROM[0]} {joins}"
    columns = [
        quote_name(name)
        for (name,) in _run(
            connection, "SELECT column_name FROM (DESCRIBE flat) ORDER BY ALL"
        )
        if name not in (*DROPPED, "titular")
    ]
    selected = ", ".join(columns)
    _run(connection, f"CREATE TABLE rebuilt AS SELECT {selected} FROM ({rebuilt})")
    extra = _count(
        connection,
        f"SELECT count(*) FROM (SELECT {selected} FROM rebuilt "
        f"EXCEPT ALL SELECT {selected} FROM flat)",
    )
    missing = _count(
        connection,
        f"SELECT count(*) FROM (SELECT {selected} FROM flat "
        f"EXCEPT ALL SELECT {selected} FROM rebuilt)",
    )
    problems = []
    if extra:
        problems.append(
            f"the tables rebuild {_n(extra, 'row')} that "
            f"{'is' if extra == 1 else 'are'} not in the clean data"
        )
    if missing:
        problems.append(f"the tables miss {_n(missing, 'row')} of the clean data")
    return _count(connection, "SELECT count(*) FROM flat"), problems


def _per_dataset(connection: duckdb.DuckDBPyConnection, name: str) -> dict[str, int]:
    counts = dict(
        _run(connection, f"SELECT source_dataset, count(*) FROM {name} GROUP BY ALL")
    )
    return {dataset.id: int(counts.get(dataset.id, 0)) for dataset in source.DATASETS}


def _write(connection: duckdb.DuckDBPyConnection, report: NormalizeReport) -> None:
    partial = report.folder.with_name(report.folder.name + ".partial")
    if partial.exists():
        shutil.rmtree(partial)
    partial.mkdir(parents=True)
    for name in TABLES:
        target = quote_text(str(partial / f"{name}.parquet"))
        _run(connection, f"COPY {name} TO {target} (FORMAT parquet)")
    snapshot = {
        "snapshot": report.snapshot,
        "datasets": report.versions,
        "tables": report.tables,
    }
    (partial / SNAPSHOT).write_text(
        json.dumps(snapshot, indent=2) + "\n", encoding="utf-8"
    )
    if report.folder.exists():
        shutil.rmtree(report.folder)
    partial.rename(report.folder)


def _n(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _run(connection: duckdb.DuckDBPyConnection, query: str) -> list[tuple[Any, ...]]:
    """Run a query and read its whole result, as DuckDB 2 requires."""
    return connection.execute(query).fetchall()


def _count(connection: duckdb.DuckDBPyConnection, query: str) -> int:
    ((number,),) = _run(connection, query)
    return int(number)

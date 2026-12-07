"""Write a release: one normalized snapshot as DuckDB, Parquet and CSV.

A release is one flat folder, so each file can be attached as it is to a
GitHub release:

- `cum.duckdb`: the seven tables in one database;
- `<table>.parquet` and `<table>.csv`: one file per table;
- `DATA_CARD.md`: the data card, copied from the project;
- `cambios.parquet` and `cambios.csv`, also in the database, when a previous
  snapshot is given: what changed since then (see `changes`);
- `manifest.json`: snapshot, previous snapshot, source versions, license,
  every table with its columns and rows, and every file with its size and
  SHA-256;
- `SHA256SUMS`: the same checksums, in the format `sha256sum -c` reads.

Export writes to a `.partial` folder and checks it with `check_release`
before renaming it, so the folder of a snapshot is complete and checked, or
absent. The same check lets anyone verify a downloaded release.
"""

import datetime
import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

from colombia_medicines_catalog import __version__, changes, normalize, source
from colombia_medicines_catalog.contract import quote_name, quote_text

DEFAULT_SOURCE = normalize.DEFAULT_DEST
DEFAULT_DEST = Path("data", "release")
DEFAULT_CARD = Path("docs", "data-card.md")
DATABASE = "cum.duckdb"
MANIFEST = "manifest.json"
CHECKSUMS = "SHA256SUMS"
CARD = "DATA_CARD.md"
# DuckDB 2.0 writes, by default, a format no DuckDB 1.x opens. With this
# storage version the file opens in DuckDB 1.0 and newer (tested on
# 2026-12-07 with 1.0.0, 1.1.3, 1.2.2, 1.3.2 and 1.4.1). The tables get no
# keys: they would raise that floor to 1.1.3 and make the file four times
# larger, and the normalization already guarantees one row per key.
STORAGE_VERSION = "v1.0.0"
LICENSE = {
    "id": "CC-BY-SA-4.0",
    "url": "https://creativecommons.org/licenses/by-sa/4.0/",
}
ATTRIBUTION = (
    "Source: INVIMA, Código Único de Medicamentos (datos.gov.co), CC BY-SA 4.0. "
    "Tables by colombia-medicines-catalog."
)
SNAPSHOT_NAME = re.compile(r"\d{4}-\d{2}-\d{2}")


class ExportError(Exception):
    """The release could not be written."""

    def __init__(self, problems: tuple[str, ...]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class ExportReport:
    """What the export wrote: rows per table, bytes per data file, and the
    changes per table and kind since the previous snapshot, if one was given.
    """

    snapshot: str
    folder: Path
    tables: dict[str, int]
    files: dict[str, int]
    previous: str | None = None
    changes: dict[str, dict[str, int]] = field(default_factory=dict)


def export_release(
    normalized_dir: Path, dest: Path, card: Path, previous: Path | None = None
) -> ExportReport:
    """Write the newest normalized snapshot to `dest/<snapshot>/` and check it.

    With `previous`, a normalized snapshot or a release folder, the release
    also lists what changed since then. Raises `ExportError`, and keeps
    nothing, when there is no snapshot or no data card, when the snapshots
    cannot be compared, or when the written files fail `check_release`.
    """
    snapshot_folder = latest_snapshot(normalized_dir)
    problems = []
    if snapshot_folder is None:
        problems.append(
            f"no normalized snapshot in {normalized_dir}; run `colmed normalize` first"
        )
    if not card.is_file():
        problems.append(f"no data card at {card}")
    if snapshot_folder is None or problems:
        raise ExportError(tuple(problems))

    info = json.loads((snapshot_folder / normalize.SNAPSHOT).read_text("utf-8"))
    previous_date = None
    if previous is not None:
        previous_date = _check_previous(previous, snapshot_folder, info["snapshot"])
    folder = dest / info["snapshot"]
    partial = folder.with_name(folder.name + ".partial")
    if partial.exists():
        shutil.rmtree(partial)
    partial.mkdir(parents=True)

    tables, summary = _write_tables(snapshot_folder, partial, previous)
    shutil.copyfile(card, partial / CARD)
    manifest = _manifest(info, previous_date, tables, partial)
    _write_manifest(partial, manifest)
    problems = list(check_release(partial))
    if problems:
        shutil.rmtree(partial)
        raise ExportError(tuple(problems))

    if folder.exists():
        shutil.rmtree(folder)
    partial.rename(folder)
    return ExportReport(
        snapshot=info["snapshot"],
        folder=folder,
        tables={table["name"]: table["rows"] for table in tables},
        files={entry["name"]: entry["bytes"] for entry in manifest["files"]},
        previous=previous_date,
        changes=summary,
    )


def latest_snapshot(normalized_dir: Path) -> Path | None:
    """The newest finished snapshot folder, named after its date."""
    found = [
        folder
        for folder in normalized_dir.glob("*")
        if SNAPSHOT_NAME.fullmatch(folder.name)
        and (folder / normalize.SNAPSHOT).is_file()
    ]
    return max(found, key=lambda folder: folder.name, default=None)


def _check_previous(previous: Path, snapshot_folder: Path, snapshot: str) -> str:
    """The date of the previous snapshot, once it is known to be comparable."""
    for name in (normalize.SNAPSHOT, MANIFEST):
        if (previous / name).is_file():
            date: str = json.loads((previous / name).read_text("utf-8"))["snapshot"]
            break
    else:
        raise ExportError((f"no {normalize.SNAPSHOT} or {MANIFEST} in {previous}",))
    if date > snapshot:
        raise ExportError(
            (f"the previous snapshot ({date}) is newer than the new one ({snapshot})",)
        )
    with duckdb.connect() as connection:
        problems = changes.problems(connection, previous, snapshot_folder)
    if problems:
        raise ExportError(tuple(problems))
    return date


def check_release(folder: Path) -> tuple[str, ...]:
    """Problems with a release folder; empty when it matches its manifest.

    Every file must match its size and SHA-256, SHA256SUMS must agree with
    the manifest, every table must hold the manifest's rows in each format,
    and the Parquet and CSV files must hold the same rows as the database.
    """
    try:
        manifest = json.loads((folder / MANIFEST).read_text("utf-8"))
    except FileNotFoundError:
        return (f"no manifest.json in {folder}",)
    except json.JSONDecodeError as error:
        return (f"manifest.json cannot be read: {error}",)

    problems = []
    present = set()
    for entry in manifest["files"]:
        path = folder / entry["name"]
        if not path.is_file():
            problems.append(f"{entry['name']} is missing")
            continue
        present.add(entry["name"])
        if (path.stat().st_size, _sha256(path)) != (entry["bytes"], entry["sha256"]):
            problems.append(
                f"{entry['name']} does not match its checksum in {MANIFEST}"
            )
    if _read(folder / CHECKSUMS) != _checksums(manifest, _sha256(folder / MANIFEST)):
        problems.append(f"{CHECKSUMS} does not match {MANIFEST}")

    with duckdb.connect() as connection:
        database = DATABASE in present
        if database:
            database = _attach(connection, folder / DATABASE, problems)
        for table in manifest["tables"]:
            problems += _check_table(connection, folder, table, present, database)
    return tuple(problems)


def _write_tables(
    snapshot_folder: Path, partial: Path, previous: Path | None
) -> tuple[list[dict[str, Any]], dict[str, dict[str, int]]]:
    """Write the database, then each table's Parquet and CSV from it.

    Returns the tables for the manifest and, with a previous snapshot, the
    changes per table and kind.
    """
    tables = []
    summary: dict[str, dict[str, int]] = {}
    with duckdb.connect() as connection:
        database = quote_text(str(partial / DATABASE))
        _run(
            connection,
            f"ATTACH {database} AS cum (STORAGE_VERSION '{STORAGE_VERSION}')",
        )
        _run(connection, "USE cum")
        for name, (key, _columns) in normalize.TABLES.items():
            parquet = _parquet(snapshot_folder / f"{name}.parquet")
            columns = [
                (column, kind)
                for column, kind, *_ in _run(connection, f"DESCRIBE FROM {parquet}")
            ]
            tables.append(
                _store(connection, partial, name, key, columns, f"FROM {parquet}")
            )
        if previous is not None:
            columns = [(column, "VARCHAR") for column in changes.COLUMNS]
            query = changes.query(previous, snapshot_folder)
            tables.append(
                _store(connection, partial, changes.TABLE, (), columns, query)
            )
            summary = changes.summary(connection)
        _run(connection, "USE memory")
        _run(connection, "DETACH cum")
    return tables, summary


def _store(
    connection: duckdb.DuckDBPyConnection,
    partial: Path,
    name: str,
    key: tuple[str, ...],
    columns: list[tuple[str, str]],
    rows: str,
) -> dict[str, Any]:
    """Create one table in the database from `rows`, then write its files."""
    definition = ", ".join(f"{quote_name(c)} {k}" for c, k in columns)
    _run(connection, f"CREATE TABLE {name} ({definition})")
    _run(connection, f"INSERT INTO {name} {rows}")
    parquet_file = quote_text(str(partial / f"{name}.parquet"))
    csv_file = quote_text(str(partial / f"{name}.csv"))
    _run(
        connection,
        f"COPY {name} TO {parquet_file} (FORMAT parquet, COMPRESSION zstd)",
    )
    _run(connection, f"COPY {name} TO {csv_file} (FORMAT csv, HEADER)")
    return {
        "name": name,
        "key": list(key),
        "rows": _count(connection, f"SELECT count(*) FROM {name}"),
        "columns": [{"name": c, "type": k} for c, k in columns],
    }


def _manifest(
    info: dict[str, Any],
    previous: str | None,
    tables: list[dict[str, Any]],
    partial: Path,
) -> dict[str, Any]:
    files = [_file(partial, DATABASE, "duckdb")]
    for table in tables:
        for kind in ("parquet", "csv"):
            entry = _file(partial, f"{table['name']}.{kind}", kind)
            files.append({**entry, "table": table["name"], "rows": table["rows"]})
    files.append(_file(partial, CARD, "markdown"))
    return {
        "snapshot": info["snapshot"],
        "previous": previous,
        "generator": {"name": "colombia-medicines-catalog", "version": __version__},
        "license": LICENSE,
        "attribution": ATTRIBUTION,
        "sources": [
            {
                "id": dataset.id,
                "status": dataset.status,
                "url": f"https://www.datos.gov.co/d/{dataset.id}",
                "version": info["datasets"][dataset.id],
                "updated_at": datetime.datetime.fromtimestamp(
                    info["datasets"][dataset.id], datetime.UTC
                ).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            for dataset in source.DATASETS
        ],
        "tables": tables,
        "files": files,
    }


def _file(folder: Path, name: str, kind: str) -> dict[str, Any]:
    path = folder / name
    return {
        "name": name,
        "format": kind,
        "bytes": path.stat().st_size,
        "sha256": _sha256(path),
    }


def _write_manifest(folder: Path, manifest: dict[str, Any]) -> None:
    (folder / MANIFEST).write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (folder / CHECKSUMS).write_text(
        _checksums(manifest, _sha256(folder / MANIFEST)), encoding="utf-8"
    )


def _checksums(manifest: dict[str, Any], manifest_sha256: str) -> str:
    """SHA256SUMS as the manifest implies it, sorted by file name."""
    sums = {entry["name"]: entry["sha256"] for entry in manifest["files"]}
    sums[MANIFEST] = manifest_sha256
    return "".join(f"{sums[name]}  {name}\n" for name in sorted(sums))


def _attach(
    connection: duckdb.DuckDBPyConnection, path: Path, problems: list[str]
) -> bool:
    try:
        _run(connection, f"ATTACH {quote_text(str(path))} AS cum (READ_ONLY)")
    except duckdb.Error as error:
        problems.append(f"{DATABASE} cannot be read: {_first_line(error)}")
        return False
    return True


def _check_table(
    connection: duckdb.DuckDBPyConnection,
    folder: Path,
    table: dict[str, Any],
    present: set[str],
    database: bool,
) -> list[str]:
    """Row counts of one table in each format, and the formats against the database."""
    name, rows = table["name"], table["rows"]
    names = _names(tuple(column["name"] for column in table["columns"]))
    types = ", ".join(
        f"{quote_text(column['name'])}: {quote_text(column['type'])}"
        for column in table["columns"]
    )
    readers = {
        f"{name}.parquet": _parquet(folder / f"{name}.parquet"),
        f"{name}.csv": (
            f"read_csv({quote_text(str(folder / f'{name}.csv'))}, header = true, "
            f"auto_detect = false, allow_quoted_nulls = false, columns = {{{types}}})"
        ),
    }
    stored = f"(SELECT {names} FROM cum.{quote_name(name)})"
    problems = []
    if database:
        held = _count(connection, f"SELECT count(*) FROM {stored}")
        if held != rows:
            problems.append(
                f"{DATABASE} holds {held} {name} rows; {MANIFEST} says {rows}"
            )
    for label, reader in readers.items():
        if label not in present:
            continue
        query = f"(SELECT {names} FROM {reader})"
        try:
            held = _count(connection, f"SELECT count(*) FROM {query}")
        except duckdb.Error as error:
            problems.append(f"{label} cannot be read: {_first_line(error)}")
            continue
        if held != rows:
            problems.append(f"{label} holds {held} rows; {MANIFEST} says {rows}")
        if database and _differ(connection, query, stored):
            problems.append(f"{label} and {DATABASE} hold different rows")
    return problems


def _differ(connection: duckdb.DuckDBPyConnection, left: str, right: str) -> bool:
    for one, two in ((left, right), (right, left)):
        if _count(connection, f"SELECT count(*) FROM ({one} EXCEPT ALL {two})"):
            return True
    return False


def _parquet(path: Path) -> str:
    return f"read_parquet({quote_text(str(path))})"


def _names(columns: tuple[str, ...]) -> str:
    return ", ".join(quote_name(column) for column in columns)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _read(path: Path) -> str | None:
    return path.read_text("utf-8") if path.is_file() else None


def _first_line(error: Exception) -> str:
    return str(error).splitlines()[0]


def _run(connection: duckdb.DuckDBPyConnection, query: str) -> list[tuple[Any, ...]]:
    """Run a query and read its whole result, as DuckDB 2 requires."""
    return connection.execute(query).fetchall()


def _count(connection: duckdb.DuckDBPyConnection, query: str) -> int:
    ((number,),) = _run(connection, query)
    return int(number)

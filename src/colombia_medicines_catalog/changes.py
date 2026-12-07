"""Changes between two snapshots: altas, bajas and modificaciones.

INVIMA replaces its datasets every month, so what changed is only known by
comparing two kept snapshots. The comparison writes one row per change to
the `cambios` table:

- `registros` and `presentaciones`: an `alta` for each registration or
  presentation that appears, a `baja` for each one that disappears, and a
  `modificacion` for each column whose value changed, with the value
  before and after;
- the lists (`titulares`, `composicion`, `vias`, `atc`, `roles`): a
  `modificacion` for each presentation, present in both snapshots, whose
  list changed, with the whole list before and after as JSON.

A registration is recognised by `expediente` alone, and a presentation by
`expediente` and `consecutivocum`: `source_dataset` is a value that can
change, so a registration that moves from vigentes to vencidos is a
`modificacion`, not a `baja` and an `alta`. That needs one row per
registration and per presentation in each snapshot, which is checked.

The `_note` columns are not compared: they explain a date, and a note that
changes while the date does not is not a change of the data.
"""

from pathlib import Path

import duckdb

from colombia_medicines_catalog import normalize
from colombia_medicines_catalog.contract import quote_name, quote_text

TABLE = "cambios"
COLUMNS = (
    "tabla",
    "expediente",
    "consecutivocum",
    "cambio",
    "columna",
    "antes",
    "despues",
)
# How a registration and a presentation are recognised from one snapshot to
# the next.
IDENTITY = {
    "registros": ("expediente",),
    "presentaciones": ("expediente", "consecutivocum"),
}
KINDS = ("alta", "baja", "modificacion")


def problems(connection: duckdb.DuckDBPyConnection, old: Path, new: Path) -> list[str]:
    """Why the snapshots in `old` and `new` cannot be compared; empty if they can."""
    missing = [
        f"no {name}.parquet in {folder}"
        for folder in (old, new)
        for name in normalize.TABLES
        if not (folder / f"{name}.parquet").is_file()
    ]
    if missing:
        return missing
    found = [
        f"{name} has different columns in the previous snapshot"
        for name in normalize.TABLES
        if _columns(connection, old, name) != _columns(connection, new, name)
    ]
    for name, identity in IDENTITY.items():
        for which, folder in (("previous", old), ("new", new)):
            duplicated = _count(
                connection,
                f"SELECT count(*) FROM (SELECT 1 FROM {_parquet(folder, name)} "
                f"GROUP BY {_names(identity)} HAVING count(*) > 1)",
            )
            if duplicated:
                found.append(
                    f"{name} in the {which} snapshot has {duplicated} duplicated "
                    f"{', '.join(identity)}"
                )
    return found


def query(old: Path, new: Path) -> str:
    """SQL for the `cambios` rows, sorted by table, entity, change and column."""
    parts = []
    for order, (name, (key, columns)) in enumerate(normalize.TABLES.items()):
        before, after = _parquet(old, name), _parquet(new, name)
        if name in IDENTITY:
            compared = [
                column
                for column in (*key, *columns)
                if column not in IDENTITY[name] and not column.endswith("_note")
            ]
            parts += _entity_changes(order, name, before, after, compared)
        else:
            parts.append(_list_changes(order, name, old, new, columns))
    selected = ", ".join(quote_name(column) for column in COLUMNS)
    return (
        f"SELECT {selected} FROM ({' UNION ALL '.join(parts)}) "
        "ORDER BY orden, expediente, consecutivocum, cambio, columna"
    )


def summary(connection: duckdb.DuckDBPyConnection) -> dict[str, dict[str, int]]:
    """Changes per table and kind, for the tables that have any."""
    counts = connection.execute(
        f"SELECT tabla, cambio, count(*) FROM {TABLE} GROUP BY ALL"
    ).fetchall()
    found: dict[str, dict[str, int]] = {}
    for name in normalize.TABLES:
        kinds = {kind: int(n) for table, kind, n in counts if table == name}
        if kinds:
            found[name] = {kind: kinds[kind] for kind in KINDS if kind in kinds}
    return found


def _entity_changes(
    order: int, name: str, before: str, after: str, compared: list[str]
) -> list[str]:
    identity = IDENTITY[name]
    number = "consecutivocum" if "consecutivocum" in identity else "NULL"
    head = (
        f"SELECT {order} AS orden, '{name}' AS tabla, expediente, "
        f"{number} AS consecutivocum"
    )
    using = f"USING ({_names(identity)})"
    parts = [
        f"{head}, 'alta' AS cambio, NULL AS columna, NULL AS antes, NULL AS despues "
        f"FROM {after} AS n ANTI JOIN {before} AS o {using}",
        f"{head}, 'baja', NULL, NULL, NULL "
        f"FROM {before} AS o ANTI JOIN {after} AS n {using}",
    ]
    for column in compared:
        quoted = quote_name(column)
        parts.append(
            f"{head}, 'modificacion', {quote_text(column)}, "
            f"CAST(o.{quoted} AS VARCHAR), CAST(n.{quoted} AS VARCHAR) "
            f"FROM {before} AS o JOIN {after} AS n {using} "
            f"WHERE o.{quoted} IS DISTINCT FROM n.{quoted}"
        )
    return parts


def _list_changes(
    order: int, name: str, old: Path, new: Path, columns: tuple[str, ...]
) -> str:
    """One row per presentation in both snapshots whose list `name` changed."""
    identity = _names(IDENTITY["presentaciones"])
    in_both = (
        f"SELECT {identity} FROM {_parquet(old, 'presentaciones')} INTERSECT "
        f"SELECT {identity} FROM {_parquet(new, 'presentaciones')}"
    )
    return (
        f"SELECT {order}, '{name}', expediente, consecutivocum, 'modificacion', "
        "NULL, o.items, n.items "
        f"FROM ({_lists(old, name, columns)}) AS o "
        f"FULL JOIN ({_lists(new, name, columns)}) AS n USING ({identity}) "
        f"SEMI JOIN ({in_both}) USING ({identity}) "
        "WHERE o.items IS DISTINCT FROM n.items"
    )


def _lists(folder: Path, name: str, columns: tuple[str, ...]) -> str:
    """Each presentation's list as a JSON array of its items, in a fixed order."""
    fields = ", ".join(f"{quote_name(c)} := {quote_name(c)}" for c in columns)
    item = f"struct_pack({fields})"
    return (
        f"SELECT {_names(IDENTITY['presentaciones'])}, "
        f"CAST(to_json(list({item} ORDER BY to_json({item}))) AS VARCHAR) AS items "
        f"FROM {_parquet(folder, name)} GROUP BY ALL"
    )


def _columns(
    connection: duckdb.DuckDBPyConnection, folder: Path, name: str
) -> list[tuple[str, str]]:
    described = connection.execute(f"DESCRIBE FROM {_parquet(folder, name)}").fetchall()
    return [(column, kind) for column, kind, *_ in described]


def _parquet(folder: Path, name: str) -> str:
    return f"read_parquet({quote_text(str(folder / f'{name}.parquet'))})"


def _names(columns: tuple[str, ...]) -> str:
    return ", ".join(quote_name(column) for column in columns)


def _count(connection: duckdb.DuckDBPyConnection, query: str) -> int:
    ((number,),) = connection.execute(query).fetchall()
    return int(number)

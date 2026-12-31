"""The catalog in numbers: what the search page draws before a search.

`overview` counts one release. Every count is of registrations, except
`presentations`. "Valid" means that INVIMA's status is exactly `Vigente`:
other statuses, such as `Temp. no comerc - Vigente`, are counted under their
own name.

- `status`: registrations by status, most first.
- `groups`: valid registrations by the first letter of their ATC codes, most
  first, each with its most frequent codes. A registration with codes of two
  groups counts in both, so the groups can add up to more than `valid`.
- `years`: valid registrations by year of issue, without gaps. Those with no
  date, or with the date that probably marks a migration (see the data card),
  are in `undated` instead.
- `companies`: the companies with most registrations; see `companies.py`.
- `changes`: registrations that appeared, disappeared or changed status since
  the previous snapshot; null when the release does not say.
"""

import json
from pathlib import Path
from typing import Any

import duckdb

from colombia_medicines_catalog import export
from colombia_medicines_catalog.companies import rankings
from colombia_medicines_catalog.sql import quote_text

VALID = "Vigente"
CODES = 5  # ATC codes listed for each group
RECENT = 5  # years, with the one of the snapshot, that count as recent
MIGRATION = "possible migration date"  # the note that the cleaning leaves


def overview(release: Path) -> dict[str, Any]:
    """The counts that the page draws, from the tables of the release."""
    manifest = json.loads((release / export.MANIFEST).read_text(encoding="utf-8"))
    with duckdb.connect() as connection:
        for name in ("registros", "presentaciones", "atc", "titulares", "roles"):
            connection.execute(f"CREATE VIEW {name} AS {_table(release, name)}")
        connection.execute(
            "CREATE VIEW validos AS SELECT * FROM registros "
            f"WHERE estadoregistro = {quote_text(VALID)}"
        )
        status = connection.execute(
            "SELECT estadoregistro, count(*) AS n FROM registros "
            "GROUP BY 1 ORDER BY n DESC, 1"
        ).fetchall()
        return {
            "snapshot": manifest["snapshot"],
            "registrations": sum(count for _, count in status),
            "presentations": _one(connection, "SELECT count(*) FROM presentaciones"),
            "valid": _one(connection, "SELECT count(*) FROM validos"),
            "status": [{"value": value, "count": count} for value, count in status],
            "groups": _groups(connection),
            **_years(connection),
            "companies": rankings(
                connection, int(manifest["snapshot"][:4]) - RECENT + 1
            ),
            "changes": _changes(connection, release, manifest["previous"]),
        }


def _table(release: Path, name: str) -> str:
    path = quote_text(str(release / f"{name}.parquet"))
    return f"SELECT * FROM read_parquet({path})"


def _one(connection: duckdb.DuckDBPyConnection, query: str) -> int:
    return int(connection.execute(query).fetchall()[0][0])


def _groups(connection: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    # A code has several names in the source: the most frequent one is used.
    codes = connection.execute(
        "WITH codes AS (SELECT DISTINCT source_dataset, expediente, atc "
        "FROM atc JOIN validos USING (source_dataset, expediente) "
        "WHERE atc IS NOT NULL), "
        "names AS (SELECT atc, descripcionatc, count(*) AS n FROM atc "
        "JOIN validos USING (source_dataset, expediente) GROUP BY 1, 2 "
        "QUALIFY row_number() OVER "
        "(PARTITION BY atc ORDER BY count(*) DESC, descripcionatc) = 1), "
        "counts AS (SELECT atc, count(*) AS n FROM codes GROUP BY 1) "
        "SELECT atc[1], atc, descripcionatc, counts.n "
        "FROM counts JOIN names USING (atc) "
        "QUALIFY row_number() OVER "
        f"(PARTITION BY atc[1] ORDER BY counts.n DESC, atc) <= {CODES} "
        "ORDER BY 1, counts.n DESC, atc"
    ).fetchall()
    groups = connection.execute(
        "SELECT atc[1] AS letter, "
        "count(DISTINCT (source_dataset, expediente)) AS n "
        "FROM atc JOIN validos USING (source_dataset, expediente) "
        "WHERE atc IS NOT NULL GROUP BY 1 ORDER BY n DESC, 1"
    ).fetchall()
    return [
        {
            "letter": letter,
            "count": count,
            "codes": [
                {"code": code, "name": name, "count": n}
                for first, code, name, n in codes
                if first == letter
            ],
        }
        for letter, count in groups
    ]


def _years(connection: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    dated = f"fechaexpedicion_note IS DISTINCT FROM {quote_text(MIGRATION)}"
    found: dict[int, int] = dict(
        connection.execute(
            "SELECT year(fechaexpedicion), count(*) FROM validos "
            f"WHERE fechaexpedicion IS NOT NULL AND {dated} GROUP BY 1"
        ).fetchall()
    )
    span = range(min(found), max(found) + 1) if found else range(0)
    return {
        "years": [{"year": year, "count": found.get(year, 0)} for year in span],
        "undated": {
            "migration": _one(
                connection, f"SELECT count(*) FROM validos WHERE NOT ({dated})"
            ),
            "empty": _one(
                connection,
                "SELECT count(*) FROM validos WHERE fechaexpedicion IS NULL",
            ),
        },
    }


def _changes(
    connection: duckdb.DuckDBPyConnection, release: Path, previous: str | None
) -> dict[str, Any] | None:
    if previous is None:  # then the release has no `cambios` either
        return None
    connection.execute(
        f"CREATE VIEW cambios AS {_table(release, 'cambios')} WHERE tabla = 'registros'"
    )
    status = connection.execute(
        "SELECT antes, despues, count(*) AS n FROM cambios "
        "WHERE columna = 'estadoregistro' GROUP BY 1, 2 ORDER BY n DESC, 1, 2"
    ).fetchall()
    return {
        "previous": previous,
        "new": _one(connection, "SELECT count(*) FROM cambios WHERE cambio = 'alta'"),
        "gone": _one(connection, "SELECT count(*) FROM cambios WHERE cambio = 'baja'"),
        "status": [
            {"before": before, "after": after, "count": count}
            for before, after, count in status
        ],
    }

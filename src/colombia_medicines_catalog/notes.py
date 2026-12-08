"""Release notes: a short Markdown summary of a release folder.

The release workflow puts it on each GitHub release. Everything in it comes
from the release itself: the snapshot, the row count of each table and the
source versions from `manifest.json`, and the changes from `cambios`.
"""

import json
from pathlib import Path
from typing import Any

import duckdb

from colombia_medicines_catalog import changes
from colombia_medicines_catalog.contract import quote_text
from colombia_medicines_catalog.export import MANIFEST


def release_notes(folder: Path, note: str | None = None) -> str:
    """The notes of the release in `folder`, with `note` as an extra paragraph.

    Raises FileNotFoundError when the folder has no manifest.
    """
    manifest: dict[str, Any] = json.loads(
        (folder / MANIFEST).read_text(encoding="utf-8")
    )
    lines = [
        "The Código Único de Medicamentos (CUM) of INVIMA, as published on "
        f"datos.gov.co, in the snapshot of {manifest['snapshot']}.",
        "",
        "| Table | Rows |",
        "| --- | ---: |",
        *(
            f"| `{table['name']}` | {table['rows']:,} |"
            for table in manifest["tables"]
            if table["name"] != changes.TABLE
        ),
        "",
        *_changes(folder, manifest["previous"]),
    ]
    if note:
        lines += ["", note]
    lines += [
        "",
        "Sources, as downloaded:",
        "",
        "| Dataset | Registrations | Updated |",
        "| --- | --- | --- |",
        *(
            f"| [{source['id']}]({source['url']}) | {source['status']} | "
            f"{source['updated_at']} |"
            for source in manifest["sources"]
        ),
        "",
        "`cum.duckdb` opens in DuckDB 1.0 or newer; the Parquet and CSV files "
        "hold the same tables. Check the files with `sha256sum -c SHA256SUMS`. "
        "`DATA_CARD.md` explains every table and column.",
        "",
        f"License: [{manifest['license']['id']}]({manifest['license']['url']}). "
        f"{manifest['attribution']}",
    ]
    return "\n".join(lines)


def _changes(folder: Path, previous: str | None) -> list[str]:
    if previous is None:
        return ["Not compared with a previous snapshot."]
    with duckdb.connect() as connection:
        parquet = quote_text(str(folder / f"{changes.TABLE}.parquet"))
        connection.execute(
            f"CREATE VIEW {changes.TABLE} AS FROM read_parquet({parquet})"
        )
        counts = changes.summary(connection)
    if not counts:
        return [f"No changes since the snapshot of {previous}."]
    return [
        f"Changes since the snapshot of {previous}:",
        "",
        "| Table | Added | Removed | Changed |",
        "| --- | ---: | ---: | ---: |",
        *(
            f"| `{table}` | {kinds.get('alta', 0):,} | {kinds.get('baja', 0):,} | "
            f"{kinds.get('modificacion', 0):,} |"
            for table, kinds in counts.items()
        ),
        "",
        f"`{changes.TABLE}` has one row for each of them.",
    ]

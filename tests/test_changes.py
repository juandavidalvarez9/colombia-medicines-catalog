"""Changes between two snapshots: altas, bajas and modificaciones.

Snapshot A is made of the real test rows, through the real download,
cleaning and normalization. Snapshot B is A with a known set of edits, so
every expected change is written out below.
"""

import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb
import pytest

from colombia_medicines_catalog.changes import TABLE
from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.export import (
    DATABASE,
    MANIFEST,
    ExportError,
    check_release,
    export_release,
)
from colombia_medicines_catalog.normalize import SNAPSHOT, TABLES

from .catalog_data import build_normalized, card_columns

ROOT = Path(__file__).resolve().parent.parent
DATA_CARD = ROOT / "docs" / "data-card.md"
OLD, NEW = "2026-11-16", "2026-12-16"

EDITS = [
    # Baja: a registration and its only presentation disappear.
    *(f"DELETE FROM {name} WHERE expediente = '20146305'" for name in TABLES),
    # Alta: a new registration, copied from 20193113 before it moves.
    *(
        f"INSERT INTO {name} SELECT * REPLACE ('99999999' AS expediente) "
        f"FROM {name} WHERE expediente = '20193113'"
        for name in TABLES
    ),
    # 20193113 moves from vigentes to vencidos: a change, not a baja + alta.
    *(
        f"UPDATE {name} SET source_dataset = 'vwwf-4ftk' WHERE expediente = '20193113'"
        for name in TABLES
    ),
    "UPDATE registros SET estadoregistro = 'Vencido' WHERE expediente = '20193113'",
    "UPDATE presentaciones SET estadocum = 'Inactivo' "
    "WHERE expediente = '20325287' AND consecutivocum = '1'",
    "UPDATE registros SET fechavencimiento = DATE '2031-01-01', "
    "fechavencimiento_note = NULL WHERE expediente = '20158766'",
    # Only the note changes, not the date: not a change of the data.
    "UPDATE registros SET fechavencimiento_note = 'fill value 3000-01-01' "
    "WHERE expediente = '20152814'",
    "INSERT INTO roles VALUES "
    "('i7cb-raxc', '20152814', '1', 'NEW LAB S.A.S', 'IMPORTADOR')",
]

EXPECTED = [
    ("registros", "20146305", None, "baja", None, None, None),
    (
        "registros",
        "20158766",
        None,
        "modificacion",
        "fechavencimiento",
        None,
        "2031-01-01",
    ),
    (
        "registros",
        "20193113",
        None,
        "modificacion",
        "estadoregistro",
        "Vigente",
        "Vencido",
    ),
    (
        "registros",
        "20193113",
        None,
        "modificacion",
        "source_dataset",
        "i7cb-raxc",
        "vwwf-4ftk",
    ),
    ("registros", "99999999", None, "alta", None, None, None),
    ("presentaciones", "20146305", "1", "baja", None, None, None),
    *(
        (
            "presentaciones",
            "20193113",
            number,
            "modificacion",
            "source_dataset",
            "i7cb-raxc",
            "vwwf-4ftk",
        )
        for number in ("1", "2")
    ),
    (
        "presentaciones",
        "20325287",
        "1",
        "modificacion",
        "estadocum",
        "Activo",
        "Inactivo",
    ),
    ("presentaciones", "99999999", "1", "alta", None, None, None),
    ("presentaciones", "99999999", "2", "alta", None, None, None),
]
OLD_ROLES = [
    {
        "nombrerol": "CLINICOS Y HOSPITALARIOS DE COLOMBIA S.A.S.",
        "tiporol": "IMPORTADOR",
    },
    {"nombrerol": "HAUPT PHARMA MUNSTER GMBH", "tiporol": "FABRICANTE"},
]
NEW_ROLES = [*OLD_ROLES, {"nombrerol": "NEW LAB S.A.S", "tiporol": "IMPORTADOR"}]


def edited_snapshot(source: Path, dest: Path, date: str, edits: Sequence[str]) -> Path:
    """A copy of the snapshot at `source`, dated `date`, with `edits` applied."""
    folder = dest / date
    folder.mkdir(parents=True)
    tables = {}
    with duckdb.connect() as connection:
        for name in TABLES:
            connection.execute(
                f"CREATE TABLE {name} AS FROM read_parquet('{source / name}.parquet')"
            )
        for edit in edits:
            connection.execute(edit)
        for name in TABLES:
            # Written in reverse order: the same data in another order must
            # not show as a change.
            connection.execute(
                f"COPY (FROM {name} ORDER BY ALL DESC) TO '{folder / name}.parquet'"
            )
            ((tables[name],),) = connection.execute(
                f"SELECT count(*) FROM {name}"
            ).fetchall()
    info = json.loads((source / SNAPSHOT).read_text(encoding="utf-8"))
    info.update(
        snapshot=date,
        tables=tables,
        datasets=dict.fromkeys(info["datasets"], 1797500000),
    )
    (folder / SNAPSHOT).write_text(json.dumps(info), encoding="utf-8")
    return folder


@pytest.fixture(scope="module")
def snapshots(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A normalized folder with snapshot A (OLD) and snapshot B (NEW)."""
    old = build_normalized(tmp_path_factory.mktemp("catalog"))
    edited_snapshot(old, old.parent, NEW, EDITS)
    return old.parent


@pytest.fixture(scope="module")
def release(snapshots: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest = tmp_path_factory.mktemp("release")
    return export_release(snapshots, dest, DATA_CARD, previous=snapshots / OLD).folder


def changes_in(folder: Path) -> list[tuple[Any, ...]]:
    with duckdb.connect(str(folder / DATABASE), read_only=True) as connection:
        return connection.execute(f"FROM {TABLE}").fetchall()


def manifest_of(folder: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    return data


# What the changes say ------------------------------------------------------------


def test_release_lists_the_changes_since_the_previous_snapshot(release: Path) -> None:
    rows = changes_in(release)

    assert [row for row in rows if row[0] != "roles"] == EXPECTED
    ((table, expediente, number, change, column, before, after),) = [
        row for row in rows if row[0] == "roles"
    ]
    assert (table, expediente, number, change, column) == (
        "roles",
        "20152814",
        "1",
        "modificacion",
        None,
    )
    # A list change holds the whole list before and after, as JSON.
    assert (json.loads(before), json.loads(after)) == (OLD_ROLES, NEW_ROLES)


def test_report_counts_the_changes(snapshots: Path, tmp_path: Path) -> None:
    report = export_release(snapshots, tmp_path, DATA_CARD, previous=snapshots / OLD)

    assert report.previous == OLD
    assert report.changes == {
        "registros": {"alta": 1, "baja": 1, "modificacion": 3},
        "presentaciones": {"alta": 2, "baja": 1, "modificacion": 3},
        "roles": {"modificacion": 1},
    }


def test_changes_ship_in_every_format_with_the_manifest_and_the_card(
    release: Path,
) -> None:
    manifest = manifest_of(release)

    assert manifest["previous"] == OLD
    assert [table["name"] for table in manifest["tables"]] == [*TABLES, TABLE]
    (changes,) = [table for table in manifest["tables"] if table["name"] == TABLE]
    assert changes["rows"] == len(EXPECTED) + 1
    assert changes["key"] == []
    assert (release / f"{TABLE}.parquet").is_file()
    assert (release / f"{TABLE}.csv").is_file()
    assert check_release(release) == ()
    assert card_columns(DATA_CARD.read_text(encoding="utf-8"), TABLE) == [
        (column["name"], column["type"]) for column in changes["columns"]
    ]


def test_snapshot_compared_with_itself_has_no_changes(
    snapshots: Path, tmp_path: Path
) -> None:
    report = export_release(snapshots, tmp_path, DATA_CARD, previous=snapshots / NEW)

    assert report.previous == NEW
    assert report.changes == {}
    assert changes_in(report.folder) == []


def test_previous_snapshot_can_be_a_release(snapshots: Path, tmp_path: Path) -> None:
    only_old = tmp_path / "old"
    shutil.copytree(snapshots / OLD, only_old / OLD)
    previous = export_release(only_old, tmp_path / "first", DATA_CARD).folder

    report = export_release(
        snapshots, tmp_path / "second", DATA_CARD, previous=previous
    )

    assert report.previous == OLD
    assert len(changes_in(report.folder)) == len(EXPECTED) + 1


def test_without_a_previous_snapshot_there_is_no_changes_table(
    snapshots: Path, tmp_path: Path
) -> None:
    report = export_release(snapshots, tmp_path, DATA_CARD)

    assert report.previous is None
    assert report.changes == {}
    assert manifest_of(report.folder)["previous"] is None
    assert not (report.folder / f"{TABLE}.csv").exists()


# When the comparison stops ------------------------------------------------------


def previous_with(snapshots: Path, tmp_path: Path, edits: Sequence[str]) -> Path:
    return edited_snapshot(snapshots / OLD, tmp_path / "previous", OLD, edits)


@pytest.mark.parametrize(
    ("edits", "problem"),
    [
        (
            [
                "INSERT INTO registros SELECT * REPLACE "
                "('vwwf-4ftk' AS source_dataset) FROM registros "
                "WHERE expediente = '20193113'"
            ],
            "registros in the previous snapshot has 1 duplicated expediente",
        ),
        (
            [
                "INSERT INTO presentaciones SELECT * REPLACE "
                "('vwwf-4ftk' AS source_dataset) FROM presentaciones "
                "WHERE expediente = '20325287'"
            ],
            "presentaciones in the previous snapshot has 4 duplicated "
            "expediente, consecutivocum",
        ),
        (
            ["ALTER TABLE vias DROP COLUMN viaadministracion"],
            "vias has different columns in the previous snapshot",
        ),
    ],
)
def test_snapshots_that_cannot_be_compared_stop_the_export(
    snapshots: Path, tmp_path: Path, edits: list[str], problem: str
) -> None:
    previous = previous_with(snapshots, tmp_path, edits)

    with pytest.raises(ExportError) as raised:
        export_release(snapshots, tmp_path / "release", DATA_CARD, previous=previous)

    assert raised.value.problems == (problem,)
    assert not (tmp_path / "release").exists()  # checked before writing anything


def test_duplicates_in_the_new_snapshot_stop_the_export_too(
    snapshots: Path, tmp_path: Path
) -> None:
    source = tmp_path / "normalized"
    edited_snapshot(
        snapshots / NEW,
        source,
        NEW,
        [
            "INSERT INTO registros SELECT * REPLACE ('spzp-dfuc' AS source_dataset) "
            "FROM registros WHERE expediente = '20325287'"
        ],
    )

    with pytest.raises(ExportError) as raised:
        export_release(
            source, tmp_path / "release", DATA_CARD, previous=snapshots / OLD
        )

    assert raised.value.problems == (
        "registros in the new snapshot has 1 duplicated expediente",
    )


def test_previous_snapshot_must_not_be_newer(snapshots: Path, tmp_path: Path) -> None:
    only_old = tmp_path / "old"
    shutil.copytree(snapshots / OLD, only_old / OLD)

    with pytest.raises(ExportError) as raised:
        export_release(
            only_old, tmp_path / "release", DATA_CARD, previous=snapshots / NEW
        )

    assert raised.value.problems == (
        f"the previous snapshot ({NEW}) is newer than the new one ({OLD})",
    )


def test_previous_snapshot_must_hold_every_table(
    snapshots: Path, tmp_path: Path
) -> None:
    previous = Path(shutil.copytree(snapshots / OLD, tmp_path / "previous"))
    (previous / "vias.parquet").unlink()

    with pytest.raises(ExportError) as raised:
        export_release(snapshots, tmp_path / "release", DATA_CARD, previous=previous)

    assert raised.value.problems == (f"no vias.parquet in {previous}",)


def test_previous_must_be_a_snapshot_or_a_release(
    snapshots: Path, tmp_path: Path
) -> None:
    with pytest.raises(ExportError) as raised:
        export_release(snapshots, tmp_path / "release", DATA_CARD, previous=tmp_path)

    assert raised.value.problems == (
        f"no snapshot.json or manifest.json in {tmp_path}",
    )


# The command -------------------------------------------------------------------


def test_cli_export_reports_the_changes(
    snapshots: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["export", "--normalized", str(snapshots), "--card", str(DATA_CARD)]

    code = main(
        [*args, "--dest", str(tmp_path / "a"), "--previous", str(snapshots / OLD)]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert f"Changes since {OLD}:" in out
    assert "  registros  1 added, 1 removed, 3 modified" in out
    assert "  presentaciones  2 added, 1 removed, 3 modified" in out
    assert "  roles  1 modified" in out

    code = main(
        [*args, "--dest", str(tmp_path / "b"), "--previous", str(snapshots / NEW)]
    )

    assert code == 0
    assert f"No changes since {NEW}." in capsys.readouterr().out

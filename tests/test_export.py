"""The release: one snapshot as DuckDB, Parquet and CSV, with a manifest.

The snapshot is made of the same real rows as the normalization tests, taken
through the real download, cleaning and normalization.
"""

import csv
import hashlib
import json
import re
import shutil
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any

import duckdb
import pytest

from colombia_medicines_catalog import __version__, export
from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.export import (
    CARD,
    CHECKSUMS,
    DATABASE,
    MANIFEST,
    ExportError,
    check_release,
    export_release,
)
from colombia_medicines_catalog.normalize import TABLES, normalize
from colombia_medicines_catalog.source import DATASETS

from .catalog_data import build_clean, build_normalized, source_rows

ROOT = Path(__file__).resolve().parent.parent
DATA_CARD = ROOT / "docs" / "data-card.md"
SNAPSHOT = "2026-11-16"
TABLE_ROWS = {
    "registros": 11,
    "presentaciones": 23,
    "titulares": 24,
    "composicion": 25,
    "vias": 39,
    "atc": 27,
    "roles": 31,
}


@pytest.fixture(scope="module")
def normalized(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A normalized snapshot; tests read it and never change it."""
    return build_normalized(tmp_path_factory.mktemp("catalog")).parent


@pytest.fixture(scope="module")
def release(normalized: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A release folder; tests that change it work on a copy."""
    dest = tmp_path_factory.mktemp("release")
    return export_release(normalized, dest, DATA_CARD).folder


def copy_of(release: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(release, tmp_path / release.name))


def manifest_of(folder: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    return data


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch(query: str) -> list[tuple[Any, ...]]:
    return duckdb.execute(query).fetchall()


def csv_sql(folder: Path, table: str) -> str:
    columns = {
        column["name"]: column["type"]
        for entry in manifest_of(folder)["tables"]
        if entry["name"] == table
        for column in entry["columns"]
    }
    return (
        f"read_csv('{folder / (table + '.csv')}', header = true, "
        f"auto_detect = false, allow_quoted_nulls = false, columns = {columns})"
    )


# What the release holds -------------------------------------------------------


def test_export_writes_every_table_in_three_formats(
    normalized: Path, tmp_path: Path
) -> None:
    report = export_release(normalized, tmp_path / "release", DATA_CARD)

    assert report.snapshot == SNAPSHOT
    assert report.folder == tmp_path / "release" / SNAPSHOT
    assert report.tables == TABLE_ROWS
    assert sorted(path.name for path in report.folder.iterdir()) == sorted(
        [
            DATABASE,
            MANIFEST,
            CHECKSUMS,
            CARD,
            *(f"{name}.parquet" for name in TABLES),
            *(f"{name}.csv" for name in TABLES),
        ]
    )
    assert report.files == {
        path.name: path.stat().st_size
        for path in report.folder.iterdir()
        if path.name not in (MANIFEST, CHECKSUMS)
    }
    assert not (tmp_path / "release" / f"{SNAPSHOT}.partial").exists()


def test_three_formats_hold_the_normalized_rows(
    release: Path, normalized: Path
) -> None:
    source = normalized / SNAPSHOT
    with duckdb.connect() as connection:
        connection.execute(f"ATTACH '{release / DATABASE}' AS cum (READ_ONLY)")
        for name in TABLES:
            expected = f"read_parquet('{source / (name + '.parquet')}')"
            outputs = {
                "duckdb": f"cum.{name}",
                "parquet": f"read_parquet('{release / (name + '.parquet')}')",
                "csv": csv_sql(release, name),
            }
            for label, output in outputs.items():
                ((one,),) = connection.execute(
                    f"SELECT count(*) FROM (FROM {expected} EXCEPT ALL FROM {output})"
                ).fetchall()
                ((two,),) = connection.execute(
                    f"SELECT count(*) FROM (FROM {output} EXCEPT ALL FROM {expected})"
                ).fetchall()
                assert (name, label, one, two) == (name, label, 0, 0)


def test_manifest_records_the_snapshot_sources_and_tables(
    release: Path, normalized: Path
) -> None:
    manifest = manifest_of(release)

    assert manifest["snapshot"] == SNAPSHOT
    assert manifest["generator"] == {
        "name": "colombia-medicines-catalog",
        "version": __version__,
    }
    assert manifest["license"] == {
        "id": "CC-BY-SA-4.0",
        "url": "https://creativecommons.org/licenses/by-sa/4.0/",
    }
    assert "INVIMA" in manifest["attribution"]
    assert manifest["sources"] == [
        {
            "id": dataset.id,
            "status": dataset.status,
            "url": f"https://www.datos.gov.co/d/{dataset.id}",
            "version": 1794831203,
            "updated_at": "2026-11-16T12:13:23Z",
        }
        for dataset in DATASETS
    ]
    assert [table["name"] for table in manifest["tables"]] == list(TABLES)
    for table in manifest["tables"]:
        key, _columns = TABLES[table["name"]]
        parquet = normalized / SNAPSHOT / f"{table['name']}.parquet"
        assert table["key"] == list(key)
        assert table["rows"] == TABLE_ROWS[table["name"]]
        assert [(c["name"], c["type"]) for c in table["columns"]] == [
            (name, kind) for name, kind, *_ in fetch(f"DESCRIBE FROM '{parquet}'")
        ]


def test_manifest_checksums_match_the_files(release: Path) -> None:
    manifest = manifest_of(release)
    files = {entry["name"]: entry for entry in manifest["files"]}

    assert sorted(files) == sorted(
        path.name
        for path in release.iterdir()
        if path.name not in (MANIFEST, CHECKSUMS)
    )
    for name, entry in files.items():
        path = release / name
        assert (entry["bytes"], entry["sha256"]) == (path.stat().st_size, sha256(path))
    for name in TABLES:
        for kind in ("parquet", "csv"):
            assert files[f"{name}.{kind}"]["rows"] == TABLE_ROWS[name]
            assert files[f"{name}.{kind}"]["table"] == name
    # The format `sha256sum -c` reads, one line per file, sorted by name.
    sums = (release / CHECKSUMS).read_text(encoding="utf-8").splitlines()
    assert sums == [
        f"{sha256(release / name)}  {name}" for name in sorted([*files, MANIFEST])
    ]


def test_parquet_files_are_compressed_with_zstd(release: Path) -> None:
    for name in TABLES:
        assert fetch(
            "SELECT DISTINCT compression "
            f"FROM parquet_metadata('{release / (name + '.parquet')}')"
        ) == [("ZSTD",)]


def duplicate_last_line(path: Path) -> None:
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(b"".join([*lines, lines[-1]]))


def test_duckdb_file_opens_in_duckdb_1_0_and_newer(release: Path) -> None:
    header = (release / DATABASE).read_bytes()[:20]
    # Storage version 64 is the one DuckDB 1.x reads (2.0 writes 999 by default).
    assert header[8:12] == b"DUCK"
    assert struct.unpack("<Q", header[12:20])[0] == 64

    # Keys would raise the floor to DuckDB 1.1.3 and quadruple the file; the
    # normalization already guarantees one row per key.
    with duckdb.connect(str(release / DATABASE), read_only=True) as connection:
        assert (
            connection.execute(
                "SELECT table_name, constraint_type FROM duckdb_constraints() "
                "WHERE constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY', 'UNIQUE')"
            ).fetchall()
            == []
        )
        tables = connection.execute(
            "SELECT table_name FROM duckdb_tables() ORDER BY table_name"
        ).fetchall()
    assert tables == sorted((name,) for name in TABLES)


def test_csv_is_plain_utf8_with_a_header_and_iso_dates(release: Path) -> None:
    raw = (release / "registros.csv").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")  # no byte order mark

    with (release / "registros.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    _key, columns = TABLES["registros"]
    assert list(rows[0]) == ["source_dataset", "expediente", *columns]
    issued = {row["expediente"]: row["fechaexpedicion"] for row in rows}
    assert issued["20193113"] == "2021-10-27"
    for row in rows:
        for column in ("fechaexpedicion", "fechavencimiento"):
            assert re.fullmatch(r"(\d{4}-\d{2}-\d{2})?", row[column])

    assert "MSN LABS AMÉRICAS S.A.S" in (release / "roles.csv").read_text("utf-8")


def test_empty_text_stays_empty_text_through_the_csv(tmp_path: Path) -> None:
    rows = source_rows()
    for row in rows["vgr4-gemg"]:  # one presentation, in all its rows
        row["descripcioncomercial"] = ""
    clean = build_clean(tmp_path, rows)
    normalize(clean, tmp_path / "normalized")

    folder = export_release(
        tmp_path / "normalized", tmp_path / "release", DATA_CARD
    ).folder

    assert check_release(folder) == ()
    assert '""' in (folder / "presentaciones.csv").read_text(encoding="utf-8")
    assert fetch(
        f"SELECT descripcioncomercial FROM {csv_sql(folder, 'presentaciones')} "
        "WHERE source_dataset = 'vgr4-gemg'"
    ) == [("",)]


def test_data_card_ships_with_the_release(release: Path) -> None:
    assert (release / CARD).read_bytes() == DATA_CARD.read_bytes()


def test_data_card_describes_every_column_with_its_type(release: Path) -> None:
    card = DATA_CARD.read_text(encoding="utf-8")
    for table in manifest_of(release)["tables"]:
        section = re.search(
            rf"^### `{table['name']}`\n(.*?)(?=^#)", card, re.MULTILINE | re.DOTALL
        )
        assert section, f"the card has no section for {table['name']}"
        rows = re.findall(
            r"^\| `([a-z_]+)` \| ([A-Z]+) \| (.+?) \|$", section.group(1), re.MULTILINE
        )
        assert [(name, kind) for name, kind, _meaning in rows] == [
            (column["name"], column["type"]) for column in table["columns"]
        ]
        assert all(meaning.strip() for _name, _kind, meaning in rows)


# Checking a release -------------------------------------------------------------


def test_check_release_passes_on_a_fresh_release(release: Path) -> None:
    assert check_release(release) == ()


def drop_last_line(path: Path) -> None:
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(b"".join(lines[:-1]))


def change_one_value(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("Vigente", "Vencido", 1), encoding="utf-8")


def refresh_checksums(folder: Path) -> None:
    """Make the manifest agree with the files again, as a broken export would."""
    manifest = manifest_of(folder)
    for entry in manifest["files"]:
        path = folder / entry["name"]
        entry["bytes"], entry["sha256"] = path.stat().st_size, sha256(path)
    (folder / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", "utf-8")
    names = sorted([entry["name"] for entry in manifest["files"]] + [MANIFEST])
    (folder / CHECKSUMS).write_text(
        "".join(f"{sha256(folder / name)}  {name}\n" for name in names),
        encoding="utf-8",
    )


def wrong_count(folder: Path) -> None:
    manifest = manifest_of(folder)
    manifest["tables"][0]["rows"] = 12
    (folder / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", "utf-8")
    refresh_checksums(folder)


def broken_export(folder: Path) -> None:
    change_one_value(folder / "registros.csv")
    refresh_checksums(folder)


Tamper = Callable[[Path], object]


@pytest.mark.parametrize(
    ("tamper", "problems"),
    [
        (
            lambda folder: (folder / "vias.parquet").unlink(),
            ["vias.parquet is missing"],
        ),
        (
            # Without the database, the files are still counted.
            lambda folder: (folder / DATABASE).unlink(),
            ["cum.duckdb is missing"],
        ),
        (
            wrong_count,
            [
                "cum.duckdb holds 11 registros rows; manifest.json says 12",
                "registros.parquet holds 11 rows; manifest.json says 12",
                "registros.csv holds 11 rows; manifest.json says 12",
            ],
        ),
        (
            lambda folder: drop_last_line(folder / "registros.csv"),
            [
                "registros.csv does not match its checksum in manifest.json",
                "registros.csv holds 10 rows; manifest.json says 11",
                "registros.csv and cum.duckdb hold different rows",
            ],
        ),
        (
            lambda folder: duplicate_last_line(folder / "registros.csv"),
            [
                "registros.csv does not match its checksum in manifest.json",
                "registros.csv holds 12 rows; manifest.json says 11",
                "registros.csv and cum.duckdb hold different rows",
            ],
        ),
        (
            lambda folder: (folder / CHECKSUMS).write_text("", encoding="utf-8"),
            ["SHA256SUMS does not match manifest.json"],
        ),
        (
            # A broken export: the checksums agree, the rows do not.
            broken_export,
            ["registros.csv and cum.duckdb hold different rows"],
        ),
        (
            lambda folder: (folder / MANIFEST).unlink(),
            ["no manifest.json in {folder}"],
        ),
    ],
)
def test_check_release_finds_what_changed(
    release: Path, tmp_path: Path, tamper: Tamper, problems: list[str]
) -> None:
    folder = copy_of(release, tmp_path)
    tamper(folder)

    assert check_release(folder) == tuple(
        problem.format(folder=folder) for problem in problems
    )


def test_check_release_reports_a_manifest_it_cannot_read(
    release: Path, tmp_path: Path
) -> None:
    folder = copy_of(release, tmp_path)
    (folder / MANIFEST).write_text("{", encoding="utf-8")

    (problem,) = check_release(folder)
    assert problem.startswith("manifest.json cannot be read: ")


@pytest.mark.parametrize("name", ["atc.parquet", DATABASE])
def test_check_release_reports_a_file_it_cannot_read(
    release: Path, tmp_path: Path, name: str
) -> None:
    folder = copy_of(release, tmp_path)
    (folder / name).write_bytes(b"not a data file")
    refresh_checksums(folder)

    (problem,) = check_release(folder)
    assert problem.startswith(f"{name} cannot be read: ")


# When export stops -------------------------------------------------------------


def test_export_without_a_normalized_snapshot_stops(tmp_path: Path) -> None:
    (tmp_path / "normalized" / "notes").mkdir(parents=True)

    with pytest.raises(ExportError) as raised:
        export_release(tmp_path / "normalized", tmp_path / "release", DATA_CARD)

    assert raised.value.problems == (
        f"no normalized snapshot in {tmp_path / 'normalized'}; "
        "run `colmed normalize` first",
    )
    assert not (tmp_path / "release").exists()


def test_export_without_the_data_card_stops(normalized: Path, tmp_path: Path) -> None:
    with pytest.raises(ExportError) as raised:
        export_release(normalized, tmp_path / "release", tmp_path / "card.md")

    assert raised.value.problems == (f"no data card at {tmp_path / 'card.md'}",)
    assert not (tmp_path / "release").exists()


def test_export_reads_the_newest_snapshot(normalized: Path, tmp_path: Path) -> None:
    source = Path(shutil.copytree(normalized, tmp_path / "normalized"))
    newer = Path(shutil.copytree(source / SNAPSHOT, source / "2026-12-16"))
    snapshot = json.loads((newer / "snapshot.json").read_text(encoding="utf-8"))
    (newer / "snapshot.json").write_text(
        json.dumps(dict(snapshot, snapshot="2026-12-16")), encoding="utf-8"
    )
    # An interrupted normalization leaves its snapshot.json in a .partial folder.
    partial = Path(shutil.copytree(newer, source / "2027-01-16.partial"))
    (partial / "snapshot.json").write_text(
        json.dumps(dict(snapshot, snapshot="2027-01-16")), encoding="utf-8"
    )

    report = export_release(source, tmp_path / "release", DATA_CARD)

    assert report.snapshot == "2026-12-16"
    assert manifest_of(report.folder)["snapshot"] == "2026-12-16"


def test_failed_check_writes_nothing(
    normalized: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export, "check_release", lambda folder: ("a problem",))

    with pytest.raises(ExportError) as raised:
        export_release(normalized, tmp_path / "release", DATA_CARD)

    assert raised.value.problems == ("a problem",)
    assert list((tmp_path / "release").iterdir()) == []


def test_rerun_replaces_the_release_and_clears_a_partial_one(
    normalized: Path, tmp_path: Path
) -> None:
    dest = tmp_path / "release"
    first = export_release(normalized, dest, DATA_CARD)
    (first.folder / "stale.csv").write_text("old", encoding="utf-8")
    (dest / f"{SNAPSHOT}.partial").mkdir()
    (dest / f"{SNAPSHOT}.partial" / "half.csv").write_text("cut", encoding="utf-8")

    second = export_release(normalized, dest, DATA_CARD)

    assert sorted(path.name for path in dest.iterdir()) == [SNAPSHOT]
    assert not (second.folder / "stale.csv").exists()
    assert check_release(second.folder) == ()


# The commands --------------------------------------------------------------------


def test_cli_export_writes_and_checks_the_release(
    normalized: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = tmp_path / "release"
    card = tmp_path / "card.md"
    card.write_text("# Another card\n", encoding="utf-8")
    args = ["--normalized", str(normalized), "--dest", str(dest)]

    assert main(["export", *args, "--card", str(card)]) == 0

    out = capsys.readouterr().out
    assert f"Release {SNAPSHOT} written to {dest / SNAPSHOT}" in out
    size = (dest / SNAPSHOT / "registros.csv").stat().st_size
    assert f"  registros.csv  {size:,} bytes" in out
    assert "Every file matches manifest.json, and the three formats" in out
    assert (dest / SNAPSHOT / CARD).read_text(encoding="utf-8") == "# Another card\n"


def test_cli_export_lists_problems_and_exits_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["export", "--normalized", str(tmp_path), "--dest", str(tmp_path)])

    assert code == 1
    out = capsys.readouterr().out
    assert "The release could not be written:" in out
    assert f"  - no normalized snapshot in {tmp_path}" in out


def test_cli_check_release(
    release: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["check-release", str(release)]) == 0
    assert "Every file matches manifest.json" in capsys.readouterr().out

    folder = copy_of(release, tmp_path)
    (folder / "vias.csv").unlink()
    assert main(["check-release", str(folder)]) == 1
    out = capsys.readouterr().out
    assert "The release does not match its manifest:" in out
    assert "  - vias.csv is missing" in out

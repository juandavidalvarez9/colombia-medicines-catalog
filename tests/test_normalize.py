"""The normalization: from the flat clean rows to one table per entity.

The vigentes rows are every row of five real registrations
(tests/data/socrata/normalize_cases.json), each picked for one shape the
model must handle. The other three datasets use the recorded cases of the
cleaning tests, plus two real registrations from vencidos and otros estados
that the full-data run showed the model must handle. Copies are made with
the real download and cleaned with the real cleaning, so the tables come
from the same path as in production.
"""

import dataclasses
import json
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest

from colombia_medicines_catalog import download as download_module
from colombia_medicines_catalog.clean import clean_copy
from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.normalize import (
    TABLES,
    NormalizeError,
    normalize,
)
from colombia_medicines_catalog.source import DATASETS
from colombia_medicines_catalog.source_contract import load_contract

from .fake_socrata import PAGE_ROWS, Run, serve

DATA = Path(__file__).parent / "data" / "socrata"
VIGENTES = json.loads((DATA / "normalize_cases.json").read_text(encoding="utf-8"))
CASES = json.loads((DATA / "cases.json").read_text(encoding="utf-8"))["cases"]

Rows = list[dict[str, str]]


def source_rows() -> dict[str, Rows]:
    rows: dict[str, Rows] = {"i7cb-raxc": [dict(row) for row in VIGENTES["rows"]]}
    for case in [*CASES.values(), *VIGENTES["other_datasets"]]:
        if case["dataset"] != "i7cb-raxc":
            rows.setdefault(case["dataset"], []).extend(dict(r) for r in case["rows"])
    return rows


def build_clean(base: Path, rows: dict[str, Rows], version: int = 1794831203) -> Path:
    """Download, check and clean a copy of each dataset made of `rows`."""
    contract = dataclasses.replace(load_contract(), small_dataset_rows=10**9)
    with serve() as socrata:
        socrata.rows_for.update(rows)
        socrata.versions = [version]
        for dataset in DATASETS:
            folder = download_module.download(
                dataset,
                base / "raw",
                base_url=socrata.url,
                page_rows=PAGE_ROWS,
                sleep=Run().sleeps.append,
            ).folder
            clean_copy(folder, dataset.id, contract, base / "clean")
    return base / "clean"


@pytest.fixture
def clean_dir(tmp_path: Path) -> Iterator[Path]:
    yield build_clean(tmp_path, source_rows())


def fetch(query: str, *params: object) -> list[tuple[Any, ...]]:
    return duckdb.execute(query, list(params)).fetchall()


def table(folder: Path, name: str) -> str:
    return f"read_parquet('{folder / (name + '.parquet')}') AS {name}"


# The tables ------------------------------------------------------------------


def test_normalize_writes_one_table_per_entity(clean_dir: Path, tmp_path: Path) -> None:
    report = normalize(clean_dir, tmp_path / "normalized")

    assert report.folder == tmp_path / "normalized" / "2026-11-16"
    assert report.tables == {
        "registros": 11,
        "presentaciones": 23,
        "titulares": 24,
        "composicion": 25,
        "vias": 39,
        "atc": 27,
        "roles": 31,
    }
    for name in TABLES:
        rows = fetch(f"SELECT count(*) FROM {table(report.folder, name)}")
        assert rows == [(report.tables[name],)]
    snapshot = json.loads((report.folder / "snapshot.json").read_text())
    assert snapshot == {
        "snapshot": "2026-11-16",
        "datasets": {dataset.id: 1794831203 for dataset in DATASETS},
        "tables": report.tables,
    }


def test_counts_registrations_and_presentations_per_dataset(
    clean_dir: Path, tmp_path: Path
) -> None:
    report = normalize(clean_dir, tmp_path / "normalized")

    assert report.registrations == {
        "i7cb-raxc": 5,
        "vgr4-gemg": 1,
        "vwwf-4ftk": 3,
        "spzp-dfuc": 2,
    }
    assert report.presentations == {
        "i7cb-raxc": 11,
        "vgr4-gemg": 1,
        "vwwf-4ftk": 4,
        "spzp-dfuc": 7,
    }


def test_registration_columns_are_kept_once_per_registration(
    clean_dir: Path, tmp_path: Path
) -> None:
    folder = normalize(clean_dir, tmp_path / "normalized").folder

    assert fetch(
        "SELECT source_dataset, expedientecum, estadoregistro, concentracion, "
        f"formafarmaceutica, modalidad FROM {table(folder, 'registros')} "
        "WHERE expediente = '20193113'"
    ) == [
        (
            "i7cb-raxc",
            "20193113",
            "Vigente",
            "A",
            "TABLETA CUBIERTA CON PELICULA",
            "IMPORTAR Y VENDER",
        )
    ]
    columns = [
        row[0]
        for row in fetch(
            "SELECT column_name FROM "
            f"(DESCRIBE SELECT * FROM {table(folder, 'registros')})"
        )
    ]
    assert "fechavencimiento_note" in columns
    # Both belong to the presentation.
    assert "producto" not in columns
    assert "registrosanitario" not in columns


def test_expedientecum_is_kept_when_it_differs_from_expediente(
    clean_dir: Path, tmp_path: Path
) -> None:
    folder = normalize(clean_dir, tmp_path / "normalized").folder

    # In a few registrations of otros estados and vencidos, expediente has
    # digits that expedientecum, the number in the CUM code, does not.
    assert fetch(
        f"SELECT source_dataset, expediente, expedientecum FROM "
        f"{table(folder, 'registros')} WHERE expedientecum <> expediente"
    ) == [("spzp-dfuc", "1191980406", "19980406")]


def test_registration_number_is_kept_per_presentation(
    clean_dir: Path, tmp_path: Path
) -> None:
    folder = normalize(clean_dir, tmp_path / "normalized").folder

    # A vencidos registration writes its number two ways, one per presentation;
    # both spellings are kept as published.
    assert fetch(
        "SELECT expediente, consecutivocum, registrosanitario "
        f"FROM {table(folder, 'presentaciones')} "
        "WHERE expediente IN ('1980607', '20193113') ORDER BY ALL"
    ) == [
        ("1980607", "1", "M-008476 R1"),
        ("1980607", "2", "INVIMA M-008476-R1"),
        ("20193113", "1", "INVIMA 2021M-0020448"),
        ("20193113", "2", "INVIMA 2021M-0020448"),
    ]


def test_product_name_and_composition_belong_to_the_presentation(
    clean_dir: Path, tmp_path: Path
) -> None:
    folder = normalize(clean_dir, tmp_path / "normalized").folder

    assert fetch(
        f"SELECT consecutivocum, producto FROM {table(folder, 'presentaciones')} "
        "WHERE expediente = '20193113' ORDER BY consecutivocum"
    ) == [
        ("1", "BIEMPAG® 25MG TABLETAS RECUBIERTAS"),
        ("2", "BIEMPAG® 50MG TABLETAS RECUBIERTAS"),
    ]
    assert fetch(
        "SELECT consecutivocum, principioactivo, cantidad "
        f"FROM {table(folder, 'composicion')} "
        "WHERE expediente = '20193113' ORDER BY consecutivocum"
    ) == [
        ("1", "ELTROMBOPAG OLAMINA 31.90 MG EQUIVALENTE A ELTROMBOPAG", "25"),
        ("2", "ELTROMBOPAG OLAMINA 63.80 MG EQUIVALENTE A ELTROMBOPAG", "50"),
    ]


def test_lists_are_kept_per_presentation(clean_dir: Path, tmp_path: Path) -> None:
    folder = normalize(clean_dir, tmp_path / "normalized").folder

    routes = fetch(
        f"SELECT consecutivocum, list(viaadministracion ORDER BY viaadministracion) "
        f"FROM {table(folder, 'vias')} WHERE expediente = '20325287' "
        "GROUP BY 1 ORDER BY 1"
    )
    assert [len(names) for _, names in routes] == [5, 5, 5, 5]
    assert routes[0][1] == [
        "EPIDURAL",
        "INTRADERMAL",
        "INTRAVENOSA",
        "PERINEURAL",
        "SUBCUTANEA",
    ]
    assert fetch(
        f"SELECT DISTINCT atc FROM {table(folder, 'atc')} "
        "WHERE expediente = '20325287' ORDER BY 1"
    ) == [("C01BB01",), ("N01BB02",)]
    # The importer's name is spelled two ways across the three presentations.
    assert fetch(
        f"SELECT consecutivocum, nombrerol FROM {table(folder, 'roles')} "
        "WHERE expediente = '20158766' AND tiporol = 'IMPORTADOR' ORDER BY 1"
    ) == [
        ("1", "MSN LABS AMÉRICAS S.A.S"),
        ("2", "MSN LABS AMERICAS S.A.S"),
        ("3", "MSN LABS AMERICAS S.A.S"),
    ]


def test_presentation_with_two_holders_keeps_both_and_is_counted(
    clean_dir: Path, tmp_path: Path
) -> None:
    report = normalize(clean_dir, tmp_path / "normalized")

    assert fetch(
        f"SELECT titular FROM {table(report.folder, 'titulares')} "
        "WHERE expediente = '20152814' ORDER BY 1"
    ) == [("CLINICOS Y HOSPITALARIOS DE COLOMBIA S.A.S.",), ("SUNTEC MEDICAL INC",)]
    assert report.presentations_with_several_holders == 1


def test_tables_rebuild_every_clean_row(clean_dir: Path, tmp_path: Path) -> None:
    report = normalize(clean_dir, tmp_path / "normalized")
    folder = report.folder

    # Rebuilt here, independently of the module: join the tables back. The
    # holder is left out: which row carried which name is not kept.
    keys = "source_dataset, expediente, consecutivocum"
    rebuilt = (
        f"SELECT * FROM {table(folder, 'presentaciones')} "
        f"JOIN {table(folder, 'registros')} USING (source_dataset, expediente) "
        f"JOIN {table(folder, 'composicion')} USING ({keys}) "
        f"JOIN {table(folder, 'vias')} USING ({keys}) "
        f"JOIN {table(folder, 'atc')} USING ({keys}) "
        f"JOIN {table(folder, 'roles')} USING ({keys})"
    )
    clean = (
        "read_parquet('" + str(clean_dir) + "/*/*/clean.parquet', union_by_name = true)"
    )
    columns = [
        row[0]
        for row in fetch(f"SELECT column_name FROM (DESCRIBE SELECT * FROM {clean})")
        if row[0] != "titular"
    ]
    selected = ", ".join(columns)
    missing = fetch(
        f"SELECT count(*) FROM (SELECT {selected} FROM {clean} "
        f"EXCEPT ALL SELECT {selected} FROM ({rebuilt}))"
    )
    extra = fetch(
        f"SELECT count(*) FROM (SELECT {selected} FROM ({rebuilt}) "
        f"EXCEPT ALL SELECT {selected} FROM {clean})"
    )
    assert (missing, extra) == ([(0,)], [(0,)])
    assert report.rows_clean == 69


def test_reads_the_newest_clean_copy_and_names_the_snapshot_after_it(
    tmp_path: Path,
) -> None:
    build_clean(tmp_path, source_rows())
    newer = source_rows()
    newer["i7cb-raxc"] = [
        r for r in newer["i7cb-raxc"] if r["expediente"] != "20152814"
    ]
    clean = build_clean(tmp_path, newer, version=1797500000)
    # en tramite stays at the old version; a folder that is not a version is skipped.
    shutil.rmtree(clean / "vgr4-gemg" / "1797500000")
    shutil.copytree(clean / "i7cb-raxc" / "1794831203", clean / "i7cb-raxc" / "copy")

    report = normalize(clean, tmp_path / "normalized")

    assert report.snapshot == "2026-12-17"
    assert report.versions == {
        "i7cb-raxc": 1797500000,
        "vgr4-gemg": 1794831203,
        "vwwf-4ftk": 1797500000,
        "spzp-dfuc": 1797500000,
    }
    assert report.registrations["i7cb-raxc"] == 4


def test_registration_in_two_datasets_is_counted(tmp_path: Path) -> None:
    rows = source_rows()
    rows["vwwf-4ftk"].extend(
        dict(row, estadoregistro="Vencido")
        for row in VIGENTES["rows"]
        if row["expediente"] == "20146305"
    )

    report = normalize(build_clean(tmp_path, rows), tmp_path / "normalized")

    assert report.registrations_in_several_datasets == 1
    assert report.registrations["vwwf-4ftk"] == 4


# What stops the normalization ------------------------------------------------


Change = Callable[[dict[str, Rows]], object]


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (
            lambda rows: rows["i7cb-raxc"][0].update(descripcioncomercial="OTRA"),
            "descripcioncomercial differs within 1 presentation of i7cb-raxc",
        ),
        (
            lambda rows: rows["i7cb-raxc"][0].update(registrosanitario="INVIMA X"),
            "registrosanitario differs within 1 presentation of i7cb-raxc",
        ),
        (
            lambda rows: rows["i7cb-raxc"][0].update(expedientecum="1"),
            "expedientecum differs within 1 registration of i7cb-raxc",
        ),
        (
            lambda rows: rows["i7cb-raxc"][0].update(estadoregistro="Vencido"),
            "estadoregistro differs within 1 registration of i7cb-raxc",
        ),
        (
            # Socrata leaves out null fields: a null next to a value is a conflict.
            lambda rows: rows["i7cb-raxc"][0].pop("concentracion"),
            "concentracion differs within 1 registration of i7cb-raxc",
        ),
        (
            lambda rows: rows["i7cb-raxc"].pop(0),
            "the tables rebuild 1 row that is not in the clean data",
        ),
        (
            lambda rows: rows["i7cb-raxc"].append(dict(rows["i7cb-raxc"][0])),
            "the tables miss 1 row of the clean data",
        ),
    ],
)
def test_broken_assumption_stops_and_writes_nothing(
    tmp_path: Path, change: Change, problem: str
) -> None:
    rows = source_rows()
    change(rows)
    clean = build_clean(tmp_path, rows)

    with pytest.raises(NormalizeError) as raised:
        normalize(clean, tmp_path / "normalized")

    assert problem in raised.value.problems
    assert not (tmp_path / "normalized").exists()


def test_rerun_replaces_the_snapshot_and_clears_a_partial_one(
    clean_dir: Path, tmp_path: Path
) -> None:
    dest = tmp_path / "normalized"
    first = normalize(clean_dir, dest)
    (first.folder / "stale.parquet").write_bytes(b"old")
    (dest / f"{first.snapshot}.partial").mkdir()
    (dest / f"{first.snapshot}.partial" / "half.parquet").write_bytes(b"cut")

    second = normalize(clean_dir, dest)

    assert second.folder == first.folder
    assert sorted(path.name for path in dest.iterdir()) == [first.snapshot]
    assert sorted(path.name for path in second.folder.iterdir()) == sorted(
        [*(f"{name}.parquet" for name in TABLES), "snapshot.json"]
    )


def test_missing_clean_dataset_stops(clean_dir: Path, tmp_path: Path) -> None:
    for path in sorted((clean_dir / "vwwf-4ftk").rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()

    with pytest.raises(NormalizeError) as raised:
        normalize(clean_dir, tmp_path / "normalized")

    assert raised.value.problems == (
        f"no clean copy of vwwf-4ftk in {clean_dir / 'vwwf-4ftk'}; "
        "run `colmed clean` first",
    )


# The command -----------------------------------------------------------------


def test_cli_normalize_reports_the_tables_and_exits_0(
    clean_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = tmp_path / "normalized"

    assert main(["normalize", "--clean", str(clean_dir), "--dest", str(dest)]) == 0

    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"Snapshot 2026-11-16 written to {dest / '2026-11-16'}"
    assert "  registros  11 rows" in out
    assert "  roles  31 rows" in out
    assert "  i7cb-raxc  vigentes  5 registrations, 11 presentations" in out
    assert "69 clean rows rebuilt exactly from the tables." in out
    assert (
        "1 presentation has more than one holder name; the tables keep the names, "
        "not which row carried each." in out
    )


def test_cli_normalize_reports_shared_registrations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = source_rows()
    rows["i7cb-raxc"] = [r for r in rows["i7cb-raxc"] if r["expediente"] != "20152814"]
    rows["vwwf-4ftk"].extend(
        dict(row, estadoregistro="Vencido")
        for row in VIGENTES["rows"]
        if row["expediente"] in ("20146305", "20193113")
    )
    clean = build_clean(tmp_path, rows)

    assert (
        main(["normalize", "--clean", str(clean), "--dest", str(tmp_path / "n")]) == 0
    )

    out = capsys.readouterr().out
    assert "2 registrations appear in more than one dataset." in out
    assert "holder" not in out


def test_cli_normalize_lists_problems_and_exits_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = source_rows()
    rows["i7cb-raxc"][0]["estadoregistro"] = "Vencido"
    clean = build_clean(tmp_path, rows)

    code = main(["normalize", "--clean", str(clean), "--dest", str(tmp_path / "n")])

    assert code == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "The clean data does not fit the table model:"
    assert "  - estadoregistro differs within 1 registration of i7cb-raxc" in out


def test_cli_normalize_reads_and_writes_under_data_by_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["normalize"]) == 1

    out = capsys.readouterr().out
    assert f"no clean copy of i7cb-raxc in {Path('data', 'clean', 'i7cb-raxc')}" in out

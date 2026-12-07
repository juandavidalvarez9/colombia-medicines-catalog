"""The cleaning: dates, fill values and "SIN DATO", on real values.

The values come from datos.gov.co. tests/data/socrata/cases.json holds whole
rows, one or two per rule, recorded with the query that found them; the text
cases below were seen in the same profile of the source. The few values that
are not real (an unreadable date, the edges of the plausible range) say so.
"""

import csv
import dataclasses
import datetime
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest

from colombia_medicines_catalog import download as download_module
from colombia_medicines_catalog.clean import (
    DATE_COLUMNS,
    CleanError,
    clean_copy,
    date_sql,
    text_sql,
)
from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.source import DATASETS
from colombia_medicines_catalog.source_contract import SourceContract, load_contract

from .fake_socrata import PAGE_ROWS, Run, serve

CASES = json.loads(
    (Path(__file__).parent / "data" / "socrata" / "cases.json").read_text(
        encoding="utf-8"
    )
)["cases"]


def clean_text(raw: str | None, column: str = "descripcioncomercial") -> object:
    query = f"SELECT {text_sql(column)} FROM (SELECT ?::VARCHAR AS {column})"
    ((value,),) = duckdb.execute(query, [raw]).fetchall()
    return value


def clean_date(
    raw: str | None, kind: str = "text", column: str = "fechavencimiento"
) -> tuple[object, object]:
    value, note = date_sql(column, kind)
    query = f"SELECT {value}, {note} FROM (SELECT ?::VARCHAR AS {column})"
    ((cleaned, why),) = duckdb.execute(query, [raw]).fetchall()
    return cleaned, why


def day(text: str) -> datetime.date:
    return datetime.date.fromisoformat(text)


# "SIN DATO" ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        (
            "CAJA PLEGADIZA POR 1 AMPOLLA EN VIDRIO TIPO I X 2SIN DATOML CADA UNO",
            "CAJA PLEGADIZA POR 1 AMPOLLA EN VIDRIO TIPO I X 2 ML CADA UNO",
        ),
        (
            "USO INSTITUCIONALSIN DATOCAJA POR 100 TABLETAS CUBIERTAS EN BLISTER"
            " ALU/ALU POR 10 TABLETAS",
            "USO INSTITUCIONAL CAJA POR 100 TABLETAS CUBIERTAS EN BLISTER"
            " ALU/ALU POR 10 TABLETAS",
        ),
        (
            "SACHET CONSIN DATO50 CÁPSULAS EN BLISTER MUESTRA MEDICA",
            "SACHET CON 50 CÁPSULAS EN BLISTER MUESTRA MEDICA",
        ),
        # A word that ends in S just before it: only "SIN DATO" goes.
        (
            "CAJA PLEGADIZA CON 3 BLISTER PVC/ PVDC /ALUMINIO POR 10"
            " CAPSULASSIN DATOBLANDAS C/U.",
            "CAJA PLEGADIZA CON 3 BLISTER PVC/ PVDC /ALUMINIO POR 10"
            " CAPSULAS BLANDAS C/U.",
        ),
        # Twice in one value.
        (
            "BOLSA DE PLÁSTICO MULTIESTRATIFICADA DE COPOLIMERO POLI-EP / EVA /"
            " PCCESIN DATOCON TRES COMPARTIMENTOSSIN DATOPOR 1500 ML",
            "BOLSA DE PLÁSTICO MULTIESTRATIFICADA DE COPOLIMERO POLI-EP / EVA /"
            " PCCE CON TRES COMPARTIMENTOS POR 1500 ML",
        ),
        # At the end, and before a sign that already has a space after it.
        (
            "MUESTRA MEDICA: CAJA POR 10 FRASCOS DE VIDRIO INCOLORO TIPO II POR"
            " 500 MLSIN DATO",
            "MUESTRA MEDICA: CAJA POR 10 FRASCOS DE VIDRIO INCOLORO TIPO II POR 500 ML",
        ),
        (
            "CAJA X 5 BOLSAS (CADA BOLSA PLÁSTICA FLEXIBLE CON TRES"
            " COMPARTIMENTOS X 1250 ML)SIN DATO+ INDERTO",
            "CAJA X 5 BOLSAS (CADA BOLSA PLÁSTICA FLEXIBLE CON TRES"
            " COMPARTIMENTOS X 1250 ML) + INDERTO",
        ),
    ],
)
def test_sin_dato_inside_the_text_becomes_a_space(raw: str, clean: str) -> None:
    assert clean_text(raw) == clean


def test_sin_dato_between_spaces_leaves_a_single_space() -> None:
    # Not seen in the profile, which only showed it between letters.
    assert clean_text("CAJA X 10 SIN DATO BLISTER") == "CAJA X 10 BLISTER"


@pytest.mark.parametrize(
    "column", ["unidadreferencia", "formafarmaceutica", "viaadministracion", "atc"]
)
def test_sin_dato_as_the_whole_value_becomes_empty(column: str) -> None:
    assert clean_text("SIN DATO", column) is None


@pytest.mark.parametrize(
    "raw",
    [
        # A missing space that INVIMA typed: not ours to guess.
        "PRESENTACION INSTITUCIONAL: CAJA POR 203 TABLETASEN BLISTER OPA/AL/PVC"
        " - ALUMINIO.",
        "1R1016171002100 CAJA PLEGADIZA POR 7 TABLETAS EN BLÍSTER ALU/OPA-ALU-PVC",
        "TABLETA  RECUBIERTA",
        None,
    ],
)
def test_text_without_sin_dato_is_left_as_it_is(raw: str | None) -> None:
    assert clean_text(raw) == raw


# Dates -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("06/01/2004", "2004-06-01"),  # month first: June 1
        ("12/20/1999", "1999-12-20"),
        ("02/15/2017", "2017-02-15"),
        ("10/07/2020", "2020-10-07"),
    ],
)
def test_text_date_is_read_month_first(raw: str, value: str) -> None:
    assert clean_date(raw) == (day(value), None)


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("2017-01-13T00:00:00.000", "2017-01-13"),
        ("1997-09-22T00:00:00.000", "1997-09-22"),
    ],
)
def test_calendar_date_is_read_as_iso(raw: str, value: str) -> None:
    assert clean_date(raw, "calendar_date") == (day(value), None)


@pytest.mark.parametrize(
    ("raw", "kind", "note"),
    [
        ("01/01/3000", "text", "fill value 3000-01-01"),
        ("12/31/3000", "text", "fill value 3000-12-31"),
        ("01/01/1900", "text", "fill value 1900-01-01"),
        ("1900-01-01T00:00:00.000", "calendar_date", "fill value 1900-01-01"),
        ("3000-12-31T00:00:00.000", "calendar_date", "fill value 3000-12-31"),
        ("3000-01-01T00:00:00.000", "calendar_date", "fill value 3000-01-01"),
    ],
)
def test_fill_value_becomes_empty_with_a_note(raw: str, kind: str, note: str) -> None:
    assert clean_date(raw, kind) == (None, note)


@pytest.mark.parametrize(
    ("raw", "value", "note"),
    [
        # Not seen in the source: the edges of the plausible range.
        ("01/01/1901", "1901-01-01", None),
        ("12/31/1900", None, "fill value 1900-12-31"),
        ("12/31/2199", "2199-12-31", None),
        ("01/01/2200", None, "fill value 2200-01-01"),
    ],
)
def test_plausible_dates_run_from_1901_to_2199(
    raw: str, value: str | None, note: str | None
) -> None:
    assert clean_date(raw) == (value and day(value), note)


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_missing_date_is_noted_as_empty(raw: str | None) -> None:
    assert clean_date(raw) == (None, "empty")


@pytest.mark.parametrize(
    ("raw", "kind"),
    [
        # Not seen in the source, which only sends the two shapes above.
        ("25/12/2020", "text"),  # day first
        ("2017-01-13T00:00:00.000", "text"),
        ("12/20/1999", "calendar_date"),
        ("PENDIENTE", "text"),
    ],
)
def test_unreadable_date_keeps_the_original_in_its_note(raw: str, kind: str) -> None:
    assert clean_date(raw, kind) == (None, f"unreadable: {raw}")


@pytest.mark.parametrize(
    ("column", "raw", "kind"),
    [
        ("fechaexpedicion", "01/01/1999", "text"),
        ("fechaexpedicion", "1999-01-01T00:00:00.000", "calendar_date"),
        ("fechaactivo", "11/10/2006", "text"),
        ("fechaactivo", "2006-11-10T00:00:00.000", "calendar_date"),
    ],
)
def test_possible_migration_date_is_kept_with_a_note(
    column: str, raw: str, kind: str
) -> None:
    value, note = clean_date(raw, kind, column)

    assert value in (day("1999-01-01"), day("2006-11-10"))
    assert note == "possible migration date"


@pytest.mark.parametrize(
    ("column", "raw"),
    [("fechavencimiento", "01/01/1999"), ("fechainactivo", "11/10/2006")],
)
def test_migration_dates_are_noted_only_in_their_own_column(
    column: str, raw: str
) -> None:
    assert clean_date(raw, "text", column)[1] is None


# A whole copy ----------------------------------------------------------------


@pytest.fixture
def contract() -> SourceContract:
    """The real contract, but any copy with rows meets its row count rule."""
    return dataclasses.replace(load_contract(), small_dataset_rows=10**9)


@pytest.fixture
def raw(tmp_path: Path) -> Iterator[Path]:
    """A copy of each dataset whose rows are the recorded real cases."""
    with serve() as socrata:
        for case in CASES.values():
            socrata.rows_for.setdefault(case["dataset"], []).extend(case["rows"])
        for dataset in DATASETS:
            download_module.download(
                dataset,
                tmp_path / "raw",
                base_url=socrata.url,
                page_rows=PAGE_ROWS,
                sleep=Run().sleeps.append,
            )
    yield tmp_path / "raw"


def clean(raw: Path, dataset_id: str, contract: SourceContract) -> Path:
    folder = download_module.latest_copy(raw, dataset_id)
    assert folder is not None
    report = clean_copy(folder, dataset_id, contract, raw.parent / "clean")
    return report.output


def fetch(query: str) -> list[tuple[Any, ...]]:
    return duckdb.execute(query).fetchall()


def rows_by_key(output: Path) -> dict[tuple[str, str], dict[str, object]]:
    result = duckdb.execute(f"SELECT * FROM read_parquet('{output}')")
    names = [column[0] for column in result.description]
    return {
        (
            str(row[names.index("expedientecum")]),
            str(row[names.index("consecutivocum")]),
        ): dict(zip(names, row, strict=True))
        for row in result.fetchall()
    }


def test_clean_copy_keeps_every_row_and_writes_parquet(
    raw: Path, contract: SourceContract
) -> None:
    folder = download_module.latest_copy(raw, "i7cb-raxc")
    assert folder is not None

    report = clean_copy(folder, "i7cb-raxc", contract, raw.parent / "clean")

    assert (
        report.output
        == raw.parent / "clean" / "i7cb-raxc" / folder.name / "clean.parquet"
    )
    assert (report.rows_in, report.rows_out) == (8, 8)
    assert fetch(f"SELECT count(*) FROM read_parquet('{report.output}')") == [(8,)]
    assert not list(report.output.parent.glob("*.partial"))


def test_clean_copy_types_dates_and_notes_every_empty_one(
    raw: Path, contract: SourceContract
) -> None:
    for dataset in DATASETS:
        output = clean(raw, dataset.id, contract)
        types = dict(
            fetch(
                "SELECT column_name, column_type FROM "
                f"(DESCRIBE SELECT * FROM read_parquet('{output}'))"
            )
        )
        for column in DATE_COLUMNS:
            assert types[column] == "DATE"
            assert types[f"{column}_note"] == "VARCHAR"
            ((unexplained, implausible),) = fetch(
                f"SELECT count(*) FILTER ({column} IS NULL AND {column}_note IS NULL), "
                f"count(*) FILTER ({column} < DATE '1901-01-01' "
                f"OR {column} > DATE '2199-12-31') "
                f"FROM read_parquet('{output}')"
            )
            assert (unexplained, implausible) == (0, 0), (dataset.id, column)


def test_clean_copy_applies_each_rule_to_the_real_rows(
    raw: Path, contract: SourceContract
) -> None:
    vigentes = rows_by_key(clean(raw, "i7cb-raxc", contract))
    vencidos = rows_by_key(clean(raw, "vwwf-4ftk", contract))
    renovacion = rows_by_key(clean(raw, "vgr4-gemg", contract))
    otros = rows_by_key(clean(raw, "spzp-dfuc", contract))

    inmunoprin = vigentes[("19942618", "6")]
    assert inmunoprin["source_dataset"] == "i7cb-raxc"
    assert inmunoprin["fechaexpedicion"] == day("2004-06-01")
    assert inmunoprin["fechavencimiento"] is None
    assert inmunoprin["fechavencimiento_note"] == "fill value 3000-01-01"
    assert inmunoprin["fechaactivo"] == day("2006-11-10")
    assert inmunoprin["fechaactivo_note"] == "possible migration date"
    assert inmunoprin["producto"] == "INMUNOPRIN® 100 MG COMPRIMIDOS RECUBIERTOS"

    rozavel = vigentes[("20138124", "1")]
    assert rozavel["fechainactivo_note"] == "fill value 1900-01-01"
    assert rozavel["ium"] == "1R1016171002100"

    rytmonorm = vigentes[("45821", "20")]
    assert rytmonorm["fechaexpedicion"] == day("1999-01-01")
    assert rytmonorm["fechaexpedicion_note"] == "possible migration date"
    assert rytmonorm["fechavencimiento_note"] == "empty"
    assert rytmonorm["ium"] is None

    tramadol = vigentes[("19924285", "37")]
    assert tramadol["descripcioncomercial"] == (
        "CAJA PLEGADIZA POR 1 AMPOLLA EN VIDRIO TIPO I X 2 ML CADA UNO"
    )

    generador = vigentes[("20148384", "1")]
    assert generador["unidadreferencia"] is None
    assert generador["formafarmaceutica"] is None

    gastacid = vencidos[("20104528", "5")]
    assert gastacid["fechaexpedicion"] == day("2017-01-13")
    assert gastacid["fechavencimiento_note"] == "fill value 1900-01-01"

    naropin = vencidos[("214286", "7")]
    assert (
        naropin["atc"],
        naropin["descripcionatc"],
        naropin["viaadministracion"],
    ) == (
        None,
        None,
        None,
    )
    assert naropin["fechaactivo_note"] == "possible migration date"

    jointima = renovacion[("20096693", "3")]
    assert jointima["fechavencimiento_note"] == "fill value 3000-12-31"
    assert jointima["fechaactivo"] == day("2020-10-07")  # text in this dataset
    assert jointima["fechaexpedicion"] == day("2015-12-18")  # calendar_date

    pharmaton = otros[("20031626", "39")]
    assert pharmaton["descripcioncomercial"] == (
        "SACHET CON 50 CÁPSULAS EN BLISTER MUESTRA MEDICA"
    )
    assert pharmaton["fechavencimiento"] == day("2017-02-15")


def test_clean_copy_reports_how_many_values_each_rule_changed(
    raw: Path, contract: SourceContract
) -> None:
    folder = download_module.latest_copy(raw, "i7cb-raxc")
    assert folder is not None

    report = clean_copy(folder, "i7cb-raxc", contract, raw.parent / "clean")

    expected = [
        ("fechaexpedicion", "possible migration date", 1),
        ("fechavencimiento", "empty", 5),
        ("fechavencimiento", "fill value 3000-01-01", 1),
        ("fechavencimiento", "fill value 3000-12-31", 2),
        ("descripcioncomercial", "SIN DATO inside the text", 2),
        ("fechaactivo", "possible migration date", 1),
        ("fechainactivo", "empty", 4),
        ("fechainactivo", "fill value 1900-01-01", 1),
        ("unidadreferencia", "SIN DATO as the whole value", 1),
        ("formafarmaceutica", "SIN DATO as the whole value", 1),
    ]
    assert list(report.quality) == expected
    with report.quality_file.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert [(row["column"], row["rule"], int(row["rows"])) for row in rows] == expected
    assert {row["dataset"] for row in rows} == {"i7cb-raxc"}
    assert {row["version"] for row in rows} == {folder.name}


def test_quality_counts_unreadable_dates_under_one_rule(
    tmp_path: Path, contract: SourceContract
) -> None:
    # Not seen in the source: two real rows with their expiry date retyped.
    rows = [dict(row) for row in CASES["vig_sin_dato_inside"]["rows"]]
    rows[0]["fechavencimiento"] = "31/12/2030"
    rows[1]["fechavencimiento"] = "2030-12-31"
    with serve() as socrata:
        socrata.rows = rows
        folder = download_module.download(
            DATASETS[0], tmp_path / "raw", base_url=socrata.url, page_rows=PAGE_ROWS
        ).folder

    report = clean_copy(folder, DATASETS[0].id, contract, tmp_path / "clean")

    assert ("fechavencimiento", "unreadable", 2) in report.quality
    notes = fetch(f"SELECT fechavencimiento_note FROM read_parquet('{report.output}')")
    assert sorted(notes) == [("unreadable: 2030-12-31",), ("unreadable: 31/12/2030",)]


def test_clean_copy_refuses_a_copy_that_breaks_the_contract(
    raw: Path, contract: SourceContract
) -> None:
    folder = download_module.latest_copy(raw, "i7cb-raxc")
    assert folder is not None
    (folder / "page-00000.json").write_bytes(b"[]")

    with pytest.raises(CleanError, match=r"breaks the source contract.*page-00000"):
        clean_copy(folder, "i7cb-raxc", contract, raw.parent / "clean")

    assert not (raw.parent / "clean").exists()


def test_cleaning_again_gives_the_same_file(
    raw: Path, contract: SourceContract
) -> None:
    first = clean(raw, "i7cb-raxc", contract).read_bytes()

    second = clean(raw, "i7cb-raxc", contract).read_bytes()

    assert first == second


# The command -----------------------------------------------------------------


@pytest.fixture
def lenient(contract: SourceContract, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "colombia_medicines_catalog.source_contract.load_contract", lambda: contract
    )


@pytest.mark.usefixtures("lenient")
def test_cli_clean_cleans_every_dataset_and_exits_0(
    raw: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = raw.parent / "clean"

    assert main(["clean", "--raw", str(raw), "--dest", str(dest)]) == 0

    out = capsys.readouterr().out.splitlines()
    summaries = [line for line in out if not line.startswith("  ")]
    assert summaries == [
        f"i7cb-raxc  vigentes  version of 2026-11-16  8 rows in, 8 rows out  "
        f"{dest / 'i7cb-raxc' / '1794831203'}",
        f"vgr4-gemg  en_tramite_renovacion  version of 2026-11-16  1 rows in, "
        f"1 rows out  {dest / 'vgr4-gemg' / '1794831203'}",
        f"vwwf-4ftk  vencidos  version of 2026-11-16  2 rows in, 2 rows out  "
        f"{dest / 'vwwf-4ftk' / '1794831203'}",
        f"spzp-dfuc  otros_estados  version of 2026-11-16  1 rows in, 1 rows out  "
        f"{dest / 'spzp-dfuc' / '1794831203'}",
        "All 4 datasets cleaned.",
    ]
    assert "  fechavencimiento: fill value 3000-01-01  1" in out
    assert "  viaadministracion: SIN DATO as the whole value  1" in out


@pytest.mark.usefixtures("lenient")
def test_cli_clean_stops_a_dataset_whose_copy_breaks_the_contract(
    raw: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    next((raw / "vwwf-4ftk").glob("*/page-00000.json")).write_bytes(b"[]")

    assert main(["clean", "--raw", str(raw), "--dest", str(raw.parent / "c")]) == 1

    out = capsys.readouterr().out.splitlines()
    assert "vwwf-4ftk  vencidos  PROBLEM" in out
    assert any(line.startswith("  - ") and "page-00000" in line for line in out)
    assert out[-1] == "1 of 4 datasets could not be cleaned."


def test_cli_clean_without_a_copy_says_to_download(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["clean"]) == 1

    out = capsys.readouterr().out.splitlines()
    assert out[:2] == [
        "i7cb-raxc  vigentes  PROBLEM",
        f"  - no finished copy in {Path('data', 'raw', 'i7cb-raxc')}; "
        "run `colmed download` first",
    ]
    assert out[-1] == "4 of 4 datasets could not be cleaned."
    assert not Path("data", "clean").exists()

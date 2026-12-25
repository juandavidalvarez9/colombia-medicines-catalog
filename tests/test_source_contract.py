"""The source contract: what each CUM dataset is expected to look like.

The contract is checked twice: against the live metadata by `check-source`,
before anything is downloaded, and against a downloaded copy by `check-copy`.
The copies here are made by the real download, from the fake datos.gov.co in
fake_socrata.py.
"""

import dataclasses
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from colombia_medicines_catalog import download as download_module
from colombia_medicines_catalog import source
from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.download import check_copy
from colombia_medicines_catalog.source import DATASETS, Dataset
from colombia_medicines_catalog.source_contract import SourceContract, load_contract

from .fake_socrata import PAGE_ROWS, FakeSocrata, Run, make_rows, serve

VIEWS = Path(__file__).parent / "data" / "socrata" / "views"
VIGENTES = DATASETS[0]
ACCEPTED = {  # the version and rows of each copy of 2026-11-16
    "i7cb-raxc": (1794831203, 156281),
    "vgr4-gemg": (1794831516, 115),
    "vwwf-4ftk": (1794831509, 156805),
    "spzp-dfuc": (1794831581, 114444),
}


def recorded_metadata(dataset_id: str) -> dict[str, object]:
    metadata: dict[str, object] = json.loads(
        (VIEWS / f"{dataset_id}.json").read_text(encoding="utf-8")
    )
    return metadata


def with_columns(
    dataset_id: str, change: dict[str, str | None]
) -> list[dict[str, str]]:
    """The recorded columns of a dataset, with some types changed or removed."""
    columns = []
    for column in recorded_metadata(dataset_id)["columns"]:  # type: ignore[attr-defined]
        name = column["fieldName"]
        if name in change and change[name] is None:
            continue
        columns.append(
            {
                "fieldName": name,
                "dataTypeName": change.get(name) or column["dataTypeName"],
            }
        )
    columns += [
        {"fieldName": name, "dataTypeName": kind}
        for name, kind in change.items()
        if kind is not None and name not in {c["fieldName"] for c in columns}
    ]
    return columns


@pytest.fixture
def contract() -> SourceContract:
    """The real contract, with the copies of 2026-11-16 as the accepted ones.

    They are fixed here because the accepted copies in the real contract change
    with every data release.
    """
    real = load_contract()
    datasets = {
        dataset_id: dataclasses.replace(
            dataset,
            accepted_version=ACCEPTED[dataset_id][0],
            accepted_rows=ACCEPTED[dataset_id][1],
        )
        for dataset_id, dataset in real.datasets.items()
    }
    return dataclasses.replace(real, datasets=datasets)


@pytest.fixture
def socrata() -> Iterator[FakeSocrata]:
    with serve() as fake:
        yield fake


def small_contract(contract: SourceContract, rows: int = 23) -> SourceContract:
    """The real contract, scaled down to the 23 rows of the test copies.

    The 10% rule applies from 10 accepted rows, instead of 1,000, so it also
    applies to these small copies.
    """
    datasets = {
        dataset_id: dataclasses.replace(dataset, accepted_rows=rows)
        for dataset_id, dataset in contract.datasets.items()
    }
    return dataclasses.replace(contract, datasets=datasets, small_dataset_rows=10)


def problems_of(folder: Path, contract: SourceContract) -> list[str]:
    return list(check_copy(folder, VIGENTES.id, contract).problems)


def make_copy(socrata: FakeSocrata, dest: Path, dataset: Dataset = VIGENTES) -> Path:
    return download_module.download(
        dataset,
        dest,
        base_url=socrata.url,
        page_rows=PAGE_ROWS,
        sleep=Run().sleeps.append,
    ).folder


# The contract file ---------------------------------------------------------


def test_contract_covers_the_four_datasets(contract: SourceContract) -> None:
    assert list(contract.datasets) == [dataset.id for dataset in DATASETS]


@pytest.mark.parametrize("dataset", DATASETS, ids=lambda dataset: dataset.id)
def test_contract_columns_are_the_recorded_columns_and_types(
    contract: SourceContract, dataset: Dataset
) -> None:
    columns = recorded_metadata(dataset.id)["columns"]

    assert list(contract.datasets[dataset.id].columns.items()) == [
        (column["fieldName"], column["dataTypeName"])
        for column in columns  # type: ignore[attr-defined]
    ]


def test_contract_accepts_one_copy_of_each_dataset() -> None:
    # Not the `contract` fixture: this checks the numbers in the real file,
    # which never go back to a copy older than the first one.
    contract = load_contract()

    for dataset_id, dataset in contract.datasets.items():
        assert dataset.accepted_version >= ACCEPTED[dataset_id][0]
        assert dataset.accepted_rows > 0
    assert contract.max_row_change == 0.10
    assert contract.small_dataset_rows == 1000


# Columns and their declared types -------------------------------------------


@pytest.mark.parametrize("dataset", DATASETS, ids=lambda dataset: dataset.id)
def test_recorded_metadata_meets_the_contract(
    contract: SourceContract, dataset: Dataset
) -> None:
    assert contract.column_problems(dataset.id, recorded_metadata(dataset.id)) == []


def test_missing_column_breaks_the_contract(contract: SourceContract) -> None:
    metadata = {"columns": with_columns("i7cb-raxc", {"ium": None})}

    assert contract.column_problems("i7cb-raxc", metadata) == [
        "column 'ium' is missing"
    ]


def test_new_column_breaks_the_contract(contract: SourceContract) -> None:
    metadata = {"columns": with_columns("i7cb-raxc", {"precio": "number"})}

    assert contract.column_problems("i7cb-raxc", metadata) == [
        "new column 'precio' (number)"
    ]


def test_changed_type_breaks_the_contract(contract: SourceContract) -> None:
    # INVIMA declares dates as text in vigentes; a fix there is still a change.
    metadata = {
        "columns": with_columns("i7cb-raxc", {"fechaexpedicion": "calendar_date"})
    }

    assert contract.column_problems("i7cb-raxc", metadata) == [
        "column 'fechaexpedicion' changed type from text to calendar_date"
    ]


def test_types_are_checked_per_dataset(contract: SourceContract) -> None:
    # The same column is calendar_date in vencidos and text in vigentes.
    vencidos = recorded_metadata("vwwf-4ftk")

    assert contract.column_problems("i7cb-raxc", vencidos) == [
        f"column {name!r} changed type from text to calendar_date"
        for name in (
            "fechaexpedicion",
            "fechavencimiento",
            "fechaactivo",
            "fechainactivo",
        )
    ]


@pytest.mark.parametrize(
    "metadata",
    [
        [],
        {},
        {"columns": "expediente"},
        {"columns": ["expediente"]},
        {"columns": [{"name": "expediente"}]},
        {"columns": [{"fieldName": "expediente"}]},
    ],
)
def test_metadata_without_a_column_list_breaks_the_contract(
    contract: SourceContract, metadata: object
) -> None:
    assert contract.column_problems("i7cb-raxc", metadata) == [
        "the metadata has no list of columns"
    ]


# Row counts ----------------------------------------------------------------


@pytest.mark.parametrize("rows", [156281, 171909, 140653, 150000])
def test_row_count_within_ten_percent_meets_the_contract(
    contract: SourceContract, rows: int
) -> None:
    assert contract.row_problems("i7cb-raxc", rows) == []


@pytest.mark.parametrize(
    ("rows", "change"), [(120000, "-23.2%"), (180000, "+15.2%"), (0, "-100.0%")]
)
def test_row_count_beyond_ten_percent_breaks_the_contract(
    contract: SourceContract, rows: int, change: str
) -> None:
    assert contract.row_problems("i7cb-raxc", rows) == [
        f"{rows} rows, {change} against the 156281 rows accepted on 2026-11-16; "
        "the limit is 10%"
    ]


@pytest.mark.parametrize("rows", [1, 3, 115, 400])
def test_small_dataset_only_needs_rows(contract: SourceContract, rows: int) -> None:
    assert contract.row_problems("vgr4-gemg", rows) == []


def test_small_dataset_with_no_rows_breaks_the_contract(
    contract: SourceContract,
) -> None:
    assert contract.row_problems("vgr4-gemg", 0) == ["the dataset has no rows"]


# A downloaded copy ---------------------------------------------------------


def test_copy_that_meets_the_contract_has_no_problems(
    socrata: FakeSocrata, tmp_path: Path, contract: SourceContract
) -> None:
    folder = make_copy(socrata, tmp_path)

    assert problems_of(folder, small_contract(contract)) == []


def test_copy_with_rows_beyond_the_limit_breaks_the_contract(
    socrata: FakeSocrata, tmp_path: Path, contract: SourceContract
) -> None:
    folder = make_copy(socrata, tmp_path)

    assert problems_of(folder, small_contract(contract, rows=40)) == [
        "23 rows, -42.5% against the 40 rows accepted on 2026-11-16; the limit is 10%"
    ]


def test_copy_with_fields_that_are_not_columns_breaks_the_contract(
    socrata: FakeSocrata, tmp_path: Path, contract: SourceContract
) -> None:
    socrata.rows = make_rows(23)
    socrata.rows[3]["precio"] = "1200"
    socrata.rows[17]["precio"] = "900"
    socrata.rows[17]["origen"] = "CO"
    folder = make_copy(socrata, tmp_path)

    assert problems_of(folder, small_contract(contract)) == [
        "2 rows have field 'precio', which is not a column",
        "1 row has field 'origen', which is not a column",
    ]


def test_copy_is_checked_against_its_own_saved_metadata(
    socrata: FakeSocrata, tmp_path: Path, contract: SourceContract
) -> None:
    socrata.columns = with_columns("i7cb-raxc", {"cantidad": "text", "ium": None})
    folder = make_copy(socrata, tmp_path)

    assert problems_of(folder, small_contract(contract)) == [
        "column 'cantidad' changed type from number to text",
        "column 'ium' is missing",
    ]


def test_copy_whose_manifest_miscounts_its_rows_is_reported(
    socrata: FakeSocrata, tmp_path: Path, contract: SourceContract
) -> None:
    folder = make_copy(socrata, tmp_path)
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["rows"] = 24  # the pages hold 23
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    assert problems_of(folder, small_contract(contract)) == [
        "the pages hold 23 rows, but manifest.json says 24"
    ]


def test_copy_that_was_edited_is_reported(
    socrata: FakeSocrata, tmp_path: Path, contract: SourceContract
) -> None:
    folder = make_copy(socrata, tmp_path)
    (folder / "page-00002.json").write_bytes(b"[]")

    problems = problems_of(folder, small_contract(contract))

    assert len(problems) == 1
    assert "page-00002.json no longer matches manifest.json" in problems[0]


# The command ---------------------------------------------------------------


@pytest.fixture
def copies(
    socrata: FakeSocrata, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A copy of each of the four datasets, and a contract that fits them."""
    for dataset in DATASETS:
        make_copy(socrata, tmp_path, dataset)
    fitted = small_contract(load_contract())
    monkeypatch.setattr(
        "colombia_medicines_catalog.source_contract.load_contract", lambda: fitted
    )
    return tmp_path


def test_cli_check_copy_reports_each_dataset_and_exits_0(
    copies: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["check-copy", "--dest", str(copies)]) == 0

    out = capsys.readouterr().out.splitlines()
    assert out == [
        f"{dataset.id}  {dataset.status}  version of 2026-11-16  23 rows  ok"
        for dataset in DATASETS
    ] + ["All 4 copies meet the source contract."]


def test_cli_check_copy_lists_problems_and_exits_1(
    copies: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    edited = next((copies / "vwwf-4ftk").glob("*/page-00000.json"))
    edited.write_bytes(b"[]")

    assert main(["check-copy", "--dest", str(copies)]) == 1

    out = capsys.readouterr().out.splitlines()
    assert "vwwf-4ftk  vencidos  PROBLEM" in out
    assert any("page-00000.json no longer matches" in line for line in out)
    assert out[-1] == "1 of 4 copies break the source contract."


def test_cli_check_copy_uses_the_newest_finished_copy(
    copies: Path, socrata: FakeSocrata, capsys: pytest.CaptureFixture[str]
) -> None:
    socrata.versions = [1797423203]  # 2026-12-16
    make_copy(socrata, copies)
    unfinished = copies / VIGENTES.id / "1800000000"
    unfinished.mkdir()

    main(["check-copy", "--dest", str(copies)])

    first = capsys.readouterr().out.splitlines()[0]
    assert first == "i7cb-raxc  vigentes  version of 2026-12-16  23 rows  ok"


def test_cli_check_copy_without_a_copy_says_to_download(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["check-copy", "--dest", str(tmp_path)]) == 1

    out = capsys.readouterr().out.splitlines()
    assert out[:2] == [
        "i7cb-raxc  vigentes  PROBLEM",
        f"  - no finished copy in {tmp_path / 'i7cb-raxc'}; "
        "run `colmed download` first",
    ]
    assert out[-1] == "4 of 4 copies break the source contract."


def test_cli_check_copy_reads_data_raw_by_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    main(["check-copy"])

    out = capsys.readouterr().out
    assert f"no finished copy in {Path('data', 'raw', 'i7cb-raxc')};" in out


def test_check_source_reports_a_changed_type(socrata: FakeSocrata) -> None:
    socrata.columns = with_columns("i7cb-raxc", {"cantidadcum": "text"})

    checks = source.check_source(base_url=socrata.url)

    problems = {check.dataset.id: list(check.problems) for check in checks}
    assert (
        "column 'cantidadcum' changed type from number to text" in problems["i7cb-raxc"]
    )

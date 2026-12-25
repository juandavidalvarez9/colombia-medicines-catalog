"""Accepting a new copy: `colmed accept` records it in the source contract.

The release workflow runs it after a copy has passed every check, and opens
a pull request with the changed contract. The copies here are made by the
real download, from the fake datos.gov.co in fake_socrata.py, and each test
works on its own copy of the contract file.
"""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from colombia_medicines_catalog import download
from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.source import DATASETS
from colombia_medicines_catalog.source_contract import CONTRACT_FILE, load_contract

from .fake_socrata import FakeSocrata, serve

NEW_VERSION = 1797423203  # 2026-12-16 12:13:23 UTC
OLD_VERSIONS = {  # the versions these tests start from, all of 2026-11-16
    "i7cb-raxc": 1794831203,
    "vgr4-gemg": 1794831516,
    "vwwf-4ftk": 1794831509,
    "spzp-dfuc": 1794831581,
}
COPY_ROWS = 23  # the rows the fake server holds for each dataset


@pytest.fixture
def socrata() -> Iterator[FakeSocrata]:
    with serve() as fake:
        fake.versions = [NEW_VERSION]
        yield fake


@pytest.fixture
def contract_file(tmp_path: Path) -> Path:
    """The real contract, with accepted copies that fit the test copies.

    The accepted versions are fixed here because the ones in the real contract
    change with every data release. The 10% rule applies from 10 accepted
    rows, instead of 1,000, so it also applies to these small copies.
    """
    data = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))
    data["small_dataset_rows"] = 10
    for dataset_id, dataset in data["datasets"].items():
        dataset["accepted"] = {"version": OLD_VERSIONS[dataset_id], "rows": COPY_ROWS}
    path = tmp_path / "source_contract.json"
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def make_copies(socrata: FakeSocrata, raw: Path) -> None:
    for dataset in DATASETS:
        download.download(dataset, raw, base_url=socrata.url, sleep=lambda _: None)


def accept(raw: Path, contract_file: Path) -> int:
    return main(["accept", "--raw", str(raw), "--contract", str(contract_file)])


def test_accept_records_the_version_and_rows_of_each_copy(
    socrata: FakeSocrata,
    tmp_path: Path,
    contract_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    socrata.rows_for["vgr4-gemg"] = socrata.rows[:22]
    make_copies(socrata, tmp_path / "raw")
    before = json.loads(contract_file.read_text(encoding="utf-8"))

    assert accept(tmp_path / "raw", contract_file) == 0

    after = json.loads(contract_file.read_text(encoding="utf-8"))
    accepted = {
        dataset_id: dataset["accepted"]
        for dataset_id, dataset in after["datasets"].items()
    }
    assert accepted == {
        "i7cb-raxc": {"version": NEW_VERSION, "rows": 23},
        "vgr4-gemg": {"version": NEW_VERSION, "rows": 22},
        "vwwf-4ftk": {"version": NEW_VERSION, "rows": 23},
        "spzp-dfuc": {"version": NEW_VERSION, "rows": 23},
    }
    for dataset in after["datasets"].values():
        del dataset["accepted"]
    for dataset in before["datasets"].values():
        del dataset["accepted"]
    assert after == before  # nothing but the accepted copies changes
    out = capsys.readouterr().out.splitlines()
    assert out[1] == (
        "vgr4-gemg  en_tramite_renovacion  version of 2026-12-16  22 rows  "
        "accepted (was version of 2026-11-16, 23 rows)"
    )
    assert out[-1] == f"Contract updated: {contract_file}"


def test_accepted_contract_is_written_as_the_repository_writes_it(
    socrata: FakeSocrata, tmp_path: Path, contract_file: Path
) -> None:
    make_copies(socrata, tmp_path / "raw")

    accept(tmp_path / "raw", contract_file)

    text = contract_file.read_text(encoding="utf-8")
    assert text == json.dumps(json.loads(text), indent=2) + "\n"
    assert load_contract(contract_file).datasets["i7cb-raxc"].accepted_version == (
        NEW_VERSION
    )


def test_accepting_the_same_copies_again_changes_nothing(
    socrata: FakeSocrata,
    tmp_path: Path,
    contract_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_copies(socrata, tmp_path / "raw")
    accept(tmp_path / "raw", contract_file)
    written = contract_file.read_bytes()
    capsys.readouterr()

    assert accept(tmp_path / "raw", contract_file) == 0

    assert contract_file.read_bytes() == written
    out = capsys.readouterr().out.splitlines()
    assert (
        out[0]
        == "i7cb-raxc  vigentes  version of 2026-12-16  23 rows  already accepted"
    )
    assert out[-1] == "The contract already accepts these copies."


def test_copy_that_breaks_the_contract_is_not_accepted(
    socrata: FakeSocrata,
    tmp_path: Path,
    contract_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    socrata.rows_for["vwwf-4ftk"] = socrata.rows[:15]  # 15 of 23: -34.8%
    make_copies(socrata, tmp_path / "raw")
    written = contract_file.read_bytes()

    assert accept(tmp_path / "raw", contract_file) == 1

    assert contract_file.read_bytes() == written
    out = capsys.readouterr().out.splitlines()
    assert "vwwf-4ftk  vencidos  PROBLEM" in out
    assert any("-34.8%" in line for line in out)
    assert out[-1] == (
        "1 of 4 copies cannot be accepted; the contract was not changed. "
        "To accept a change on purpose, edit the contract by hand."
    )


def test_copy_older_than_the_accepted_one_is_not_accepted(
    socrata: FakeSocrata,
    tmp_path: Path,
    contract_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    socrata.versions = [OLD_VERSIONS["i7cb-raxc"]]  # older than the other three
    make_copies(socrata, tmp_path / "raw")
    written = contract_file.read_bytes()

    assert accept(tmp_path / "raw", contract_file) == 1

    assert contract_file.read_bytes() == written
    out = capsys.readouterr().out.splitlines()
    assert "vgr4-gemg  en_tramite_renovacion  PROBLEM" in out
    assert (
        "  - the copy (version of 2026-11-16 12:13:23 UTC) is older than the "
        "accepted version (2026-11-16 12:18:36 UTC)"
    ) in out
    assert out[-1].startswith("3 of 4 copies cannot be accepted")


def test_accept_without_a_copy_says_to_download(
    tmp_path: Path, contract_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert accept(tmp_path / "raw", contract_file) == 1

    out = capsys.readouterr().out.splitlines()
    assert out[:2] == [
        "i7cb-raxc  vigentes  PROBLEM",
        f"  - no finished copy in {tmp_path / 'raw' / 'i7cb-raxc'}; "
        "run `colmed download` first",
    ]

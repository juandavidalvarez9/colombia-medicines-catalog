"""The catalog in numbers, counted again from the CSV files of the release.

`overview()` counts with DuckDB on the Parquet files. These tests count the
same with plain Python on the CSV files, on the release of the real test
rows, which has more than one status, year and ATC group.
"""

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pytest

from colombia_medicines_catalog import demo
from colombia_medicines_catalog.companies import ROLES, company_key
from colombia_medicines_catalog.export import MANIFEST, export_release
from colombia_medicines_catalog.normalize import TABLES
from colombia_medicines_catalog.overview import overview

from .catalog_data import build_normalized
from .test_changes import edited_snapshot

DATA_CARD = Path(__file__).resolve().parent.parent / "docs" / "data-card.md"
Row = dict[str, str]
Key = tuple[str, str]


@pytest.fixture(scope="module")
def normalized(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_normalized(tmp_path_factory.mktemp("catalog"))


@pytest.fixture(scope="module")
def release(normalized: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest = tmp_path_factory.mktemp("release")
    return export_release(normalized.parent, dest, DATA_CARD).folder


@pytest.fixture(scope="module")
def data(release: Path) -> dict[str, Any]:
    return overview(release)


def read(release: Path, table: str) -> list[Row]:
    with (release / f"{table}.csv").open(encoding="utf-8-sig", newline="") as lines:
        return list(csv.DictReader(lines))


def key(row: Row) -> Key:
    return row["source_dataset"], row["expediente"]


def valid(release: Path) -> dict[Key, Row]:
    return {
        key(row): row
        for row in read(release, "registros")
        if row["estadoregistro"] == "Vigente"
    }


def test_the_totals_are_those_of_the_release(
    release: Path, data: dict[str, Any]
) -> None:
    manifest = json.loads((release / MANIFEST).read_text(encoding="utf-8"))
    rows = {table["name"]: table["rows"] for table in manifest["tables"]}

    assert data["snapshot"] == manifest["snapshot"]
    assert data["registrations"] == rows["registros"]
    assert data["presentations"] == rows["presentaciones"]
    assert data["valid"] == len(valid(release))
    assert 0 < data["valid"] < data["registrations"]


def test_every_registration_has_one_status(release: Path, data: dict[str, Any]) -> None:
    counts = Counter(row["estadoregistro"] for row in read(release, "registros"))

    found = [(one["value"], one["count"]) for one in data["status"]]
    assert found == sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    assert len(found) > 1


def test_groups_count_valid_registrations_once(
    release: Path, data: dict[str, Any]
) -> None:
    allowed = valid(release)
    letters: dict[str, set[Key]] = defaultdict(set)
    codes: dict[str, set[Key]] = defaultdict(set)
    for row in read(release, "atc"):
        if key(row) in allowed and row["atc"]:
            letters[row["atc"][0]].add(key(row))
            codes[row["atc"]].add(key(row))

    assert {one["letter"]: one["count"] for one in data["groups"]} == {
        letter: len(keys) for letter, keys in letters.items()
    }
    listed = [
        (group["letter"], code["code"], code["count"])
        for group in data["groups"]
        for code in group["codes"]
    ]
    assert listed
    for letter, code, count in listed:
        assert code.startswith(letter)
        assert count == len(codes[code])


def test_years_have_no_gaps_and_leave_nothing_out(
    release: Path, data: dict[str, Any]
) -> None:
    rows = valid(release).values()
    counts = Counter(
        int(row["fechaexpedicion"][:4])
        for row in rows
        if row["fechaexpedicion"]
        and row["fechaexpedicion_note"] != "possible migration date"
    )
    years = [one["year"] for one in data["years"]]

    assert years == list(range(min(counts), max(counts) + 1))
    assert {one["year"]: one["count"] for one in data["years"] if one["count"]} == dict(
        counts
    )
    assert counts.total() + sum(data["undated"].values()) == data["valid"]


def test_companies_have_the_registrations_of_the_tables(
    release: Path, data: dict[str, Any]
) -> None:
    since = int(data["snapshot"][:4]) - 4
    registered = {key(row): row for row in read(release, "registros")}
    named = [("TITULAR", row["titular"], row) for row in read(release, "titulares")]
    named += [(row["tiporol"], row["nombrerol"], row) for row in read(release, "roles")]
    views = {
        "valid": set(valid(release)),
        "recent": {
            one
            for one, row in registered.items()
            if row["fechaexpedicion"] and int(row["fechaexpedicion"][:4]) >= since
        },
        "all": set(registered),
    }

    assert data["companies"]["since"] == since
    for label, role in ROLES.items():
        for view, wanted in views.items():
            found: dict[str, set[Key]] = defaultdict(set)
            for kind, name, row in named:
                if kind == role and name and key(row) in wanted:
                    found[company_key(name)].add(key(row))
            ranking = data["companies"]["rankings"][label][view]
            assert ranking["companies"] == len(found)
            top = {company_key(one["name"]): one["count"] for one in ranking["top"]}
            assert top == {company: len(found[company]) for company in top}, (
                f"{label}, {view}"
            )
            assert len(top) == min(len(found), 10)
            assert sorted(top.values()) == sorted(map(len, found.values()))[-10:]


def test_a_first_release_has_no_changes(data: dict[str, Any]) -> None:
    assert data["changes"] is None


def test_changes_are_those_since_the_previous_snapshot(
    normalized: Path, release: Path, tmp_path: Path
) -> None:
    """The next snapshot loses one registration, gains one and changes one."""
    gone, kept, changed = (expediente for _, expediente in list(valid(release))[:3])
    edits = [
        *(f"DELETE FROM {name} WHERE expediente = '{gone}'" for name in TABLES),
        *(
            f"INSERT INTO {name} SELECT * REPLACE ('99999999' AS expediente) "
            f"FROM {name} WHERE expediente = '{kept}'"
            for name in TABLES
        ),
        "UPDATE registros SET estadoregistro = 'Vencido' "
        f"WHERE expediente = '{changed}'",
    ]
    folder = edited_snapshot(normalized, tmp_path / "next", "2026-12-16", edits)
    newer = export_release(
        folder.parent, tmp_path / "release", DATA_CARD, previous=normalized
    ).folder

    assert overview(newer)["changes"] == {
        "previous": "2026-11-16",
        "new": 1,
        "gone": 1,
        "status": [{"before": "Vigente", "after": "Vencido", "count": 1}],
    }


def test_the_site_carries_the_overview(
    release: Path, data: dict[str, Any], tmp_path: Path
) -> None:
    demo.build_site(release, tmp_path / "site")

    path = tmp_path / "site" / demo.DATA / demo.OVERVIEW
    assert json.loads(path.read_text(encoding="utf-8")) == data

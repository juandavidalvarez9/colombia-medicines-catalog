"""Release notes: what the release workflow writes on each GitHub release.

The releases here are written by the real export, from the two snapshots
of test_changes.py: snapshot A (OLD) and snapshot B (NEW), whose changes
are known one by one.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.export import MANIFEST, export_release
from colombia_medicines_catalog.notes import release_notes

from .catalog_data import build_normalized
from .test_changes import DATA_CARD, EDITS, NEW, OLD, edited_snapshot


@pytest.fixture(scope="module")
def snapshots(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A normalized folder with snapshot A (OLD) and snapshot B (NEW)."""
    old = build_normalized(tmp_path_factory.mktemp("catalog"))
    edited_snapshot(old, old.parent, NEW, EDITS)
    return old.parent


@pytest.fixture(scope="module")
def compared(snapshots: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The release of NEW, compared with OLD."""
    dest = tmp_path_factory.mktemp("compared")
    return export_release(snapshots, dest, DATA_CARD, previous=snapshots / OLD).folder


def manifest_of(folder: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    return data


def test_notes_name_the_snapshot_and_count_the_rows_of_each_table(
    compared: Path,
) -> None:
    notes = release_notes(compared).splitlines()

    assert notes[0] == (
        "The Código Único de Medicamentos (CUM) of INVIMA, as published on "
        f"datos.gov.co, in the snapshot of {NEW}."
    )
    tables = manifest_of(compared)["tables"]
    for table in tables:
        line = f"| `{table['name']}` | {table['rows']:,} |"
        if table["name"] == "cambios":
            assert line not in notes  # its rows are counted as changes
        else:
            assert line in notes


def test_notes_count_the_changes_since_the_previous_snapshot(compared: Path) -> None:
    notes = release_notes(compared).splitlines()

    start = notes.index(f"Changes since the snapshot of {OLD}:")
    assert notes[start + 2 : start + 7] == [
        "| Table | Added | Removed | Changed |",
        "| --- | ---: | ---: | ---: |",
        "| `registros` | 1 | 1 | 3 |",
        "| `presentaciones` | 2 | 1 | 3 |",
        "| `roles` | 0 | 0 | 1 |",
    ]


def test_notes_say_when_nothing_changed(snapshots: Path, tmp_path: Path) -> None:
    folder = export_release(
        snapshots, tmp_path, DATA_CARD, previous=snapshots / NEW
    ).folder

    notes = release_notes(folder).splitlines()

    assert f"No changes since the snapshot of {NEW}." in notes
    assert not any(line.startswith("| Table | Added") for line in notes)


def test_notes_of_a_release_without_a_previous_snapshot(
    snapshots: Path, tmp_path: Path
) -> None:
    folder = export_release(snapshots, tmp_path, DATA_CARD).folder

    notes = release_notes(folder).splitlines()

    assert "Not compared with a previous snapshot." in notes
    assert not any(line.startswith("Changes since") for line in notes)


def test_notes_carry_an_extra_note_when_given(compared: Path) -> None:
    notes = release_notes(compared, note="The table model changed.").splitlines()

    assert "The table model changed." in notes


def test_notes_list_each_source_with_its_version(compared: Path) -> None:
    notes = release_notes(compared).splitlines()

    for source in manifest_of(compared)["sources"]:
        assert (
            f"| [{source['id']}]({source['url']}) | {source['status']} | "
            f"{source['updated_at']} |"
        ) in notes


def test_notes_end_with_the_license_and_the_attribution(compared: Path) -> None:
    manifest = manifest_of(compared)

    notes = release_notes(compared).splitlines()

    assert notes[-1] == (
        f"License: [{manifest['license']['id']}]({manifest['license']['url']}). "
        f"{manifest['attribution']}"
    )


def test_notes_say_how_to_check_the_files(compared: Path) -> None:
    assert "`sha256sum -c SHA256SUMS`" in release_notes(compared)


def test_cli_release_notes_prints_the_notes(
    compared: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["release-notes", str(compared)]) == 0

    assert capsys.readouterr().out == release_notes(compared) + "\n"


def test_cli_release_notes_passes_the_extra_note(
    compared: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["release-notes", str(compared), "--note", "Not compared on purpose."])

    assert "Not compared on purpose." in capsys.readouterr().out.splitlines()


def test_cli_release_notes_without_a_manifest_exits_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["release-notes", str(tmp_path)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""  # the notes go to a file; errors must not
    assert f"no manifest.json in {tmp_path}" in captured.err

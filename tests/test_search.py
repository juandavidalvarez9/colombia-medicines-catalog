"""Searching a release from the command line.

The release is made of the real test rows, through the real download,
cleaning, normalization and export.
"""

import shutil
from pathlib import Path

import duckdb
import pytest

from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.export import export_release
from colombia_medicines_catalog.search import Match, SearchError, search

from .catalog_data import build_normalized

ROOT = Path(__file__).resolve().parent.parent
DATA_CARD = ROOT / "docs" / "data-card.md"


@pytest.fixture(scope="module")
def release(tmp_path_factory: pytest.TempPathFactory) -> Path:
    normalized = build_normalized(tmp_path_factory.mktemp("catalog")).parent
    dest = tmp_path_factory.mktemp("release")
    return export_release(normalized, dest, DATA_CARD).folder


def codes(found: list[Match]) -> list[str]:
    return [match.cum for match in found]


# What a search finds ------------------------------------------------------------


def test_finds_presentations_by_product_name_in_any_case(release: Path) -> None:
    result = search(release, "aspegic", limit=20)

    assert result.total == 2
    assert result.matches == [
        Match(
            cum=f"1980607-{number}",
            producto="ASPEGIC 500 MG INYECTABLE",
            empaque=f"CAJA POR {package} MAS {package.split()[0]} "
            f"{'AMPOLLA' if number == '1' else 'AMPOLLAS'} CON 5 ML. DE AGUA "
            "ESTERIL PARA INYECCION.",
            principios="ACETIL SALICILATO DE LISINA EQUIVALENTE A 500 MG DE ACIDO "
            "ACETIL SALICILICO.",
            forma="SOLUCION INYECTABLE",
            estadoregistro="Vencido",
            estadocum="Inactivo",
            titulares="SANOFI - SYNTHELABO DE COLOMBIA S.A.",
            registrosanitario=registration,
        )
        for number, registration, package in (
            ("1", "M-008476 R1", "1 FRASCO AMPOLLA"),
            ("2", "INVIMA M-008476-R1", "5 FRASCOS AMPOLLA"),
        )
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The data has the accent, the search does not, and the reverse.
        ("lidocaina", [f"20325287-{n}" for n in "1234"]),
        ("LIDOCAÍNA", [f"20325287-{n}" for n in "1234"]),
        ("oftálmica", ["20146305-1"]),
        # The roles spell the company both ways; both searches find all three.
        ("américas", [f"20158766-{n}" for n in "123"]),
        ("americas", [f"20158766-{n}" for n in "123"]),
    ],
)
def test_accents_and_case_do_not_matter(
    release: Path, text: str, expected: list[str]
) -> None:
    assert codes(search(release, text, limit=20).matches) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("19980406-5", ["19980406-5"]),  # the CUM code uses expedientecum
        ("1191980406", [f"19980406-{n}" for n in "123456"]),  # expediente
        ("INVIMA 2021M-0020448", ["20193113-1", "20193113-2"]),  # registration
        ("eltrombopag", ["20193113-1", "20193113-2"]),  # active ingredient
        ("N02BA01", ["1980607-1", "1980607-2"]),  # ATC code
        ("ropivacaina", ["214286-7"]),
        ("union farma", [f"19980406-{n}" for n in "123456"]),  # holder
        ("haupt pharma", ["20152814-1"]),  # manufacturer, from the roles
    ],
)
def test_finds_presentations_by_each_searched_field(
    release: Path, text: str, expected: list[str]
) -> None:
    assert codes(search(release, text, limit=20).matches) == expected


def test_every_word_must_match(release: Path) -> None:
    assert codes(search(release, "biempag 50mg", limit=20).matches) == ["20193113-2"]
    assert search(release, "biempag aspegic", limit=20).total == 0


def test_package_descriptions_are_not_searched(release: Path) -> None:
    # Every ORILENTA package says "FRASCO EN PET AMBAR"; searching it would
    # make words like "caja" or "frasco" match almost everything.
    assert search(release, "ambar", limit=20).total == 0


def test_ingredients_are_listed_in_a_fixed_order(release: Path, tmp_path: Path) -> None:
    folder = Path(shutil.copytree(release, tmp_path / "release"))
    composition = folder / "composicion.parquet"
    duckdb.execute(
        f"COPY (FROM '{release / 'composicion.parquet'}' ORDER BY ALL DESC) "
        f"TO '{composition}'"
    ).fetchall()

    (match,) = search(folder, "corticol", limit=20).matches

    assert match.principios == (
        "DEXAMETASONA + NEOMICINA COMO SULFATO. EQUIVALENTE A NEOMICINA BASE "
        "+ POLIMIXINA B SULFATO EQUIVALENTE A POLIMIXINA B"
    )


def test_presentations_of_a_registration_are_in_number_order(
    release: Path, tmp_path: Path
) -> None:
    folder = Path(shutil.copytree(release, tmp_path / "release"))
    duckdb.execute(
        f"COPY (SELECT * REPLACE (CASE consecutivocum WHEN '3' THEN '10' "
        f"WHEN '4' THEN '11' ELSE consecutivocum END AS consecutivocum) "
        f"FROM '{release / 'presentaciones.parquet'}') "
        f"TO '{folder / 'presentaciones.parquet'}'"
    ).fetchall()

    assert codes(search(folder, "lidoject", limit=20).matches) == [
        "20325287-1",
        "20325287-2",
        "20325287-10",
        "20325287-11",
    ]


def test_valid_registrations_and_active_codes_come_first(release: Path) -> None:
    found = search(release, "s.a", limit=100).matches

    ranks = [
        (match.estadoregistro != "Vigente", match.estadocum != "Activo")
        for match in found
    ]
    assert ranks == sorted(ranks)
    assert ranks[0] == (False, False)
    assert ranks[-1] == (True, True)


def test_limit_keeps_the_first_matches_and_the_total(release: Path) -> None:
    result = search(release, "lidocaina", limit=2)

    assert result.total == 4
    assert codes(result.matches) == ["20325287-1", "20325287-2"]


def test_text_is_taken_literally(release: Path) -> None:
    assert search(release, "' OR 1=1 --", limit=20).total == 0
    assert search(release, "_", limit=20).total == 0  # not a wildcard
    # "%" is not a wildcard either: it finds the names that contain it.
    assert codes(search(release, "%", limit=20).matches) == [
        *(f"20325287-{n}" for n in "1234"),  # LIDOJECT 2%, valid
        "214286-7",  # NAROPIN 1%, expired
        "20031626-39",  # CIANOCOBALAMINA 0.1%, PHARMATON MATRUELLE
    ]


def test_no_match_is_an_empty_result(release: Path) -> None:
    result = search(release, "medicamentoquenoexiste", limit=20)

    assert (result.total, result.matches) == (0, [])


# When a search cannot run ---------------------------------------------------------


@pytest.mark.parametrize("text", ["", "   "])
def test_empty_text_is_refused(release: Path, text: str) -> None:
    with pytest.raises(SearchError) as raised:
        search(release, text, limit=20)

    assert raised.value.problems == (
        "nothing to search for; write at least one word, such as "
        "`colmed search acetaminofen`",
    )


def test_a_release_without_a_table_is_refused(release: Path, tmp_path: Path) -> None:
    folder = Path(shutil.copytree(release, tmp_path / "release"))
    (folder / "composicion.parquet").unlink()

    with pytest.raises(SearchError) as raised:
        search(folder, "aspegic", limit=20)

    assert raised.value.problems == (f"no composicion.parquet in {folder}",)


# The command -----------------------------------------------------------------------


def test_cli_prints_each_match_on_three_lines(
    release: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["search", "naropin", "--release", str(release)]) == 0

    # The package line tells apart presentations of the same product.
    assert capsys.readouterr().out == (
        '1 presentation matches "naropin":\n'
        "214286-7  NAROPIN 1% (10 MG/ML).\n"
        "    AMPOLLA DE POLIPROPILENO POR 10 ML. EN CAJA POR 30 AMPOLLAS\n"
        "    CLORHIDRATO DE ROPIVACAINA | SOLUCION INYECTABLE | Vencido, Inactivo "
        "| ASTRAZENECA UK LIMITED | INVIMA M- 007105\n"
    )


def test_cli_joins_the_words_and_says_when_it_cuts_the_list(
    release: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["search", "lidoject", "2%", "--release", str(release), "--limit", "1"])

    assert code == 0
    out = capsys.readouterr().out
    assert out.startswith('4 presentations match "lidoject 2%":\n20325287-1  ')
    assert out.endswith("Showing the first 1 of 4; use --limit to see more.\n")


def test_cli_reports_no_match(
    release: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["search", "zzz", "--release", str(release)]) == 0
    assert capsys.readouterr().out == 'No presentation matches "zzz".\n'


def test_cli_refuses_empty_text(
    release: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["search", "--release", str(release)]) == 1
    assert "nothing to search for" in capsys.readouterr().out


def test_cli_reads_the_newest_release_by_default(
    release: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    releases = tmp_path / "data" / "release"
    shutil.copytree(release, releases / "2026-11-16")
    # An older release, a newer folder that is not a release, and an
    # unfinished export: none of them may be read.
    (releases / "2026-10-16").mkdir()
    shutil.copy(release / "manifest.json", releases / "2026-10-16")
    (releases / "2026-12-16").mkdir()
    (releases / "2027-01-16.partial").mkdir()
    monkeypatch.chdir(tmp_path)

    assert main(["search", "naropin"]) == 0
    assert "214286-7  NAROPIN" in capsys.readouterr().out


def test_search_without_a_release_says_what_to_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The command downloads the published release instead: see test_fetch.py.
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SearchError) as error:
        search(None, "naropin", limit=20)

    assert error.value.problems == (
        f"no release in {Path('data', 'release')}; run `colmed export` "
        "first, or pass --release",
    )


def test_cli_limit_must_be_positive(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["search", "naropin", "--limit", "0"])

    assert raised.value.code == 2
    assert "must be 1 or more" in capsys.readouterr().err

"""Which names count as one company, and the rankings made with them.

The names are real ones of the CUM, except where a test says otherwise. The
rankings are counted on a few made-up registrations, small enough to count
by hand. test_overview.py counts them again on the test release.
"""

from collections.abc import Iterator

import duckdb
import pytest

from colombia_medicines_catalog import companies
from colombia_medicines_catalog.companies import company_key, rankings


@pytest.mark.parametrize(
    "names",
    [
        ("GENFAR S.A.", "GENFAR S.A", "GENFAR SA", "GENFAR S. A.", "Genfar S.A.S."),
        ("LABORATORIOS LA SANTE LTDA", "LABORATORIOS LA SANTÉ S.A."),
        ("TECNOQUIMICAS S.A.", "TECNOQUÍMICAS S.A.S", "TECNOQUIMICAS LTDA."),
        ("TECNOQUIMICAS S.A.", "TECNOQUIMICAS S.A. PLANTA JAMUNDI"),
        ("COLOMPACK S.A.", "COLOMPACK S.A. SEDE 4"),
        ("OPHALAC S.A.", "OPHALACS.A."),
        ("BAYER S.A.", "BAYERS.A.."),
        ("HETERO LABS LIMITED", "HETERO LABS LTD", "HETERO LABS LTD."),
        ("DR. REDDY'S LABORATORIES LIMITED", "DR. REDDYS LABORATORIESLIMITED"),
        ("VITALIS S.A.C.I.", "VITALIS S.A.C.I. EN REESTRUCTURACION"),
        ("PROCAPS S.A.", "PROCAPS S.A. EN REORGANIZACIÓN"),
    ],
)
def test_names_of_one_company_have_one_key(names: tuple[str, ...]) -> None:
    assert len({company_key(name) for name in names}) == 1


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("BAYER S.A.", "BAYER A.G."),  # the parent company abroad
        ("EUROFARMA COLOMBIA S.A.S.", "EUROFARMA LABORATORIOS S.A."),
        ("LABORATORIOS SIEGFRIED S.A.S.", "LABRATORIO SIEGFRIED S.A.S."),
        ("HETERO LABS LIMITED", "HETERO LAB LIMITED"),
        ("LABORATORIOS MK S.A.S.", "TECNOQUIMICAS S.A."),
        # The end of a name is not its legal form unless a space or points say so.
        ("GRUNENTHAL", "GRUNENTHALSA"),
        # A plant is dropped only after the legal form.
        ("PLANTA JAMUNDI", "PLANTA CALI"),
    ],
)
def test_other_names_stay_apart(one: str, other: str) -> None:
    assert company_key(one) != company_key(other)


@pytest.fixture
def connection() -> Iterator[duckdb.DuckDBPyConnection]:
    """Four registrations: 1, 2 and 4 are valid; 2, 3 and 4 are recent."""
    with duckdb.connect() as opened:
        opened.execute(
            "CREATE TABLE registros AS SELECT 'd' AS source_dataset, * FROM (VALUES "
            "('1', 'Vigente', DATE '2010-05-01'), "
            "('2', 'Vigente', DATE '2022-01-01'), "
            "('3', 'Vencido', DATE '2023-05-01'), "
            "('4', 'Vigente', DATE '2024-05-01')) "
            "AS t(expediente, estadoregistro, fechaexpedicion)"
        )
        opened.execute(
            "CREATE VIEW validos AS FROM registros WHERE estadoregistro = 'Vigente'"
        )
        # 4 has two holders, one on each of its presentations.
        opened.execute(
            "CREATE TABLE titulares AS SELECT 'd' AS source_dataset, * FROM (VALUES "
            "('1', '1', 'ALFA S.A.'), ('1', '2', 'ALFA S.A.'), "
            "('2', '1', 'ALFA S.A.S.'), "
            "('3', '1', 'ALFA S.A.'), "
            "('4', '1', 'BETA LTDA'), ('4', '1', 'ALFA SA'), ('4', '2', 'BETA LTDA')) "
            "AS t(expediente, consecutivocum, titular)"
        )
        opened.execute(
            "CREATE TABLE roles AS SELECT 'd' AS source_dataset, * FROM (VALUES "
            "('1', '1', 'BETA LTDA', 'FABRICANTE'), "
            "('1', '1', 'BETA S.A.S.', 'FABRICANTE'), "
            "('2', '1', 'GAMMA GMBH', 'FABRICANTE'), "
            "('2', '1', NULL, 'IMPORTADOR'), "
            "('3', '1', 'ALFA S.A.', 'ACONDICIONADOR')) "
            "AS t(expediente, consecutivocum, nombrerol, tiporol)"
        )
        opened.execute(
            "CREATE TABLE atc AS SELECT 'd' AS source_dataset, * FROM (VALUES "
            "('1', 'N02BE01'), ('1', 'N02BE51'), ('2', 'N02BE01'), ('2', 'R05X'), "
            "('3', 'A02BC01'), ('4', NULL)) AS t(expediente, atc)"
        )
        yield opened


def counted(ranking: dict[str, object]) -> tuple[object, ...]:
    return tuple(ranking[key] for key in ("companies", "registrations", "in_top"))


def test_a_registration_counts_once_for_each_of_its_companies(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    found = rankings(connection, 2022)["rankings"]["holder"]

    # ALFA is one company, called as it is written most often.
    assert found["all"]["top"] == [
        {"name": "ALFA S.A.", "count": 4},
        {"name": "BETA LTDA", "count": 1},
    ]
    assert found["valid"]["top"] == [
        {"name": "ALFA S.A.", "count": 3},
        {"name": "BETA LTDA", "count": 1},
    ]
    assert [one["count"] for one in found["recent"]["top"]] == [3, 1]
    # Registration 4 has both holders, and is counted once in the totals.
    assert counted(found["all"]) == (2, 4, 4)
    assert counted(found["valid"]) == (2, 3, 3)
    assert counted(found["recent"]) == (2, 3, 3)


def test_each_role_has_its_ranking(connection: duckdb.DuckDBPyConnection) -> None:
    found = rankings(connection, 2022)["rankings"]

    # The same count: in order of name.
    assert found["manufacturer"]["valid"]["top"] == [
        {"name": "BETA LTDA", "count": 1},
        {"name": "GAMMA GMBH", "count": 1},
    ]
    assert counted(found["manufacturer"]["recent"]) == (1, 1, 1)
    assert found["importer"]["all"] == {
        "companies": 0,
        "registrations": 0,
        "in_top": 0,
        "top": [],
    }


def test_a_ranking_has_only_the_first_companies(
    connection: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(companies, "TOP", 1)

    found = rankings(connection, 2023)["rankings"]["holder"]["recent"]

    assert found["top"] == [{"name": "ALFA S.A.", "count": 2}]
    assert counted(found) == (2, 2, 2)


def test_a_profile_has_what_the_page_shows_of_a_company(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    profiles = rankings(connection, 2022)["profiles"]

    assert sorted(profiles) == ["ALFA S.A.", "BETA LTDA", "GAMMA GMBH"]
    alfa = profiles["ALFA S.A."]
    assert alfa["spellings"] == 3
    assert alfa["counts"] == {
        "holder": {"valid": 3, "recent": 3, "all": 4},
        "manufacturer": {"valid": 0, "recent": 0, "all": 0},
        "importer": {"valid": 0, "recent": 0, "all": 0},
    }
    # Two codes of a group count once, and only of valid registrations.
    assert alfa["groups"] == {
        "holder": [{"letter": "N", "count": 2}, {"letter": "R", "count": 1}],
        "manufacturer": [],
        "importer": [],
    }
    # As the page's filter by holder has them: every holder of a presentation.
    assert alfa["holder_values"] == ["ALFA S.A.", "ALFA S.A.S.", "ALFA SA / BETA LTDA"]
    assert profiles["GAMMA GMBH"]["holder_values"] == []


def test_each_atc_group_has_its_holders(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    assert rankings(connection, 2022)["groups"] == {
        "N": [{"name": "ALFA S.A.", "count": 2}],
        "R": [{"name": "ALFA S.A.", "count": 1}],
    }

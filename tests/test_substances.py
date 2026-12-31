"""The names and the UNII that the search knows, and the words that name them."""

import csv
import re
from pathlib import Path

import duckdb
import pytest

from colombia_medicines_catalog import substances
from colombia_medicines_catalog.substances import mentions

UNII = re.compile(r"[0-9A-Z]{10}")


def rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def named(text: str) -> list[tuple[int, int, list[str]]]:
    """The mentions of a search, with the name of each substance."""
    return [
        (one.start, one.stop, [name.of.name for name in one.names])
        for one in mentions(text.split())
    ]


# The files ------------------------------------------------------------------------


def test_the_files_have_only_what_the_search_needs() -> None:
    """No CAS number, structure or code of another system may get in here."""
    assert list(rows(substances.TEXTS)[0]) == ["text", "substance"]
    assert list(rows(substances.SUBSTANCES)[0]) == [
        "id",
        "name",
        "other_names",
        "unii",
        "unii_reviewed",
    ]
    assert sorted(path.name for path in substances.FOLDER.iterdir()) == [
        "source.json",
        "substances.csv",
        "texts.csv",
    ]


def test_every_text_leads_to_a_substance_and_every_substance_is_used() -> None:
    texts = rows(substances.TEXTS)

    assert {row["substance"] for row in texts} == set(substances.load())
    assert len({row["text"] for row in texts}) == len(texts)


def test_texts_are_written_as_the_search_compares_them() -> None:
    texts = [row["text"] for row in rows(substances.TEXTS)]

    with duckdb.connect() as connection:
        changed = connection.execute(
            f"SELECT text FROM {substances.read(substances.TEXTS)} "
            f"WHERE text IS DISTINCT FROM {substances.key('text')}"
        ).fetchall()
        read = connection.execute(
            f"SELECT count(*) FROM {substances.read(substances.TEXTS)}"
        ).fetchone()
    assert changed == []
    assert read == (len(texts),)


def test_the_codes_are_well_formed() -> None:
    """The last character of a UNII is a check on the other nine."""
    for one in substances.load().values():
        if one.unii is None:
            assert not one.unii_reviewed
            continue
        assert UNII.fullmatch(one.unii), one
        assert sum(int(c, 36) for c in one.unii[:9]) % 36 == int(one.unii[9], 36), one


def test_a_code_is_reviewed_only_when_the_file_says_yes() -> None:
    said = {row["id"]: row["unii_reviewed"] for row in rows(substances.SUBSTANCES)}

    assert set(said.values()) == {"yes", "no", ""}
    for id, one in substances.load().items():
        assert one.unii_reviewed == (said[id] == "yes")


def test_the_source_says_where_and_under_which_license() -> None:
    source = substances.source()

    assert re.fullmatch(r"[0-9a-f]{40}", source["commit"])
    assert source["repository"].endswith("/colombia-medicines-normalizer")
    assert source["license"]["id"] == "CC-BY-SA-4.0"


# The words of a search ------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("paracetamol", [(0, 1, ["Paracetamol"])]),
        ("ACETAMINOFÉN 500", [(0, 1, ["Paracetamol"])]),
        ("aspirina 100", [(0, 1, ["Ácido acetilsalicílico"])]),
        # A name of several words, with other words around it.
        ("tabletas vitamina c 500", [(1, 3, ["Ácido ascórbico"])]),
        # Spaces and hyphens do not tell two names apart.
        ("acido acetil salicilico", [(0, 3, ["Ácido acetilsalicílico"])]),
        ("17 beta-estradiol", [(0, 2, ["Estradiol"])]),
        # The code of the FDA, in any case.
        ("362o9itl9d", [(0, 1, ["Paracetamol"])]),
        ("aspirina paracetamol", [(0, 1, ["Ácido acetilsalicílico"]),
                                  (1, 2, ["Paracetamol"])]),
    ],
)  # fmt: skip
def test_whole_names_are_mentions(
    text: str, expected: list[tuple[int, int, list[str]]]
) -> None:
    assert named(text) == expected


@pytest.mark.parametrize(
    "text",
    ["paraceta", "362o9itl", "500", "c", "%", "' OR 1=1 --", "tecnoquimicas"],
)
def test_a_part_of_a_name_is_not_a_mention(text: str) -> None:
    assert mentions(text.split()) == []


def test_a_name_that_starts_as_another_does_not_mention_it() -> None:
    """Niacin and niacinamide are two substances."""
    assert named("niacina") == [(0, 1, ["Ácido nicotínico"])]


def test_a_name_inside_a_longer_one_does_not_count() -> None:
    assert named("alcohol") == [(0, 1, ["Etanol"])]
    assert named("alcohol isopropilico") == [(0, 2, ["Alcohol isopropílico"])]


def test_a_code_that_several_substances_share_mentions_them_all() -> None:
    """The FDA has one code for dimethicone and simethicone."""
    ((_start, _stop, names),) = named("92RU3N3Y1O")

    assert {"Dimeticona", "Simeticona"} <= set(names)


@pytest.mark.parametrize(
    "text", ["tenofovir disoproxilo", "micofenolato de mofetilo", "isosorbide"]
)
def test_a_name_that_says_more_than_the_substance_is_not_one_of_its_names(
    text: str,
) -> None:
    """Who writes an ester does not look for the other ones."""
    assert all(
        substances.squeezed(name.text) != substances.squeezed(text)
        for one in mentions(text.split())
        for name in one.names
    )


def test_a_name_is_told_with_its_substance() -> None:
    ((aspirin,), (acid,)) = (
        one.names for one in mentions(["aspirina", "Ácido", "acetilsalicílico"])
    )

    assert str(aspirin) == "Aspirina (Ácido acetilsalicílico)"
    assert str(acid) == "Ácido acetilsalicílico"
    assert not aspirin.is_code

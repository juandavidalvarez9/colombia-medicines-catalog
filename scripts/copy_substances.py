"""Copy the names and the UNII of the ingredients from the normalizer.

The Colombian medicines normalizer has the list that leads each ingredient
text of the CUM to a substance. The search needs a small part of it, and this
script writes that part to src/colombia_medicines_catalog/ingredients/. It
reads the lists from GitHub at COMMIT, or from a folder that has them:

    uv run python scripts/copy_substances.py [--from FOLDER]

To take a newer version of the lists, change COMMIT, run it and review what
changes. docs/names-and-unii.md says what is copied and what is not.
"""

import argparse
import csv
import hashlib
import io
import json
import re
import sys
import urllib.request
from collections.abc import Iterable, Sequence
from pathlib import Path

import duckdb

from colombia_medicines_catalog import substances

REPOSITORY = "https://github.com/juandavidalvarez9/colombia-medicines-normalizer"
RAW = (
    "https://raw.githubusercontent.com/juandavidalvarez9/colombia-medicines-normalizer"
)
COMMIT = "da122ea21dbc457e462750d80852cf05d7c2e997"
FOLDER = "src/colombia_medicines_normalizer/data"
VARIANTS = "ingredients/ingredient_variants.csv"
INGREDIENTS = "ingredients/ingredients.csv"
SYNONYMS = "ingredients/synonyms.csv"
NAMES = "ingredients/names.csv"
CODES = "ingredients/ingredient_codes.csv"
SOURCES = "sources/sources.json"
FILES = (VARIANTS, INGREDIENTS, SYNONYMS, NAMES, CODES, SOURCES)

# Names that the normalizer joins to a substance because of what their texts
# say beside them. Alone, they name something else, so nobody who writes one
# is looking for all the texts of that substance.
NOT_A_NAME = {
    "isorbide": "isosorbide alone is another substance, not its mononitrate",
    "isosorbide": "isosorbide alone is another substance, not its mononitrate",
    "isosorbide-5": "isosorbide alone is another substance, not its mononitrate",
    "n-imino-acido-diacetico": "the acid of a whole family, not only of etifenin",
}
# Words that do not make another name: "Ácido mefenámico" and "Mefenámico ácido".
SMALL = {"de", "del", "la"}
# The name that the CUM uses most, when the list shows another one.
CUM_WRITES = re.compile(r"^El CUM escribe más (.+)$")

Rows = list[dict[str, str]]


def fetch(name: str, folder: Path | None) -> bytes:
    if folder is not None:
        return (folder / name).read_bytes()
    with urllib.request.urlopen(f"{RAW}/{COMMIT}/{FOLDER}/{name}") as response:
        content: bytes = response.read()
    return content


def table(content: bytes) -> Rows:
    return list(csv.DictReader(io.StringIO(content.decode("utf-8"), newline="")))


def plain(texts: Iterable[str]) -> dict[str, str]:
    """Each text as the search compares it, by DuckDB, as the search does it."""
    with duckdb.connect() as connection:
        return dict(
            connection.execute(
                f"SELECT text, {substances.key('text')} "
                "FROM (SELECT unnest(?) AS text)",
                [sorted(set(texts))],
            ).fetchall()
        )


def other_names(ingredients: Rows, synonyms: Rows, names: Rows) -> dict[str, list[str]]:
    """The other names of each substance, by its `id`.

    Left out: a misspelling, the names in NOT_A_NAME, and a name with a salt
    or an ester. Who looks for tenofovir disoproxil is not looking for
    tenofovir alafenamide, though both are tenofovir here.
    """
    shown = {row["id"]: row["name"] for row in ingredients}
    found: dict[str, list[str]] = {}
    for row in synonyms:
        if (
            row["basis"] != "spelling"
            and not row["salt"]
            and row["id"] not in NOT_A_NAME
        ):
            found.setdefault(row["same_as"], []).append(shown[row["id"]])
    for row in names:
        written = CUM_WRITES.match(row["note"])
        if written:
            found.setdefault(row["id"], []).append(written.group(1))
    return found


def same_words(name: str) -> list[str]:
    """What two names have alike when only the order or a small word changes."""
    return sorted(set(name.split()) - SMALL)


def build(contents: dict[str, bytes]) -> tuple[Rows, Rows]:
    """The rows of texts.csv and of substances.csv."""
    ingredients = table(contents[INGREDIENTS])
    substance = {row["id"]: row["same_as"] or row["id"] for row in ingredients}
    shown = {row["id"]: row["name"] for row in ingredients}
    codes = {row["id"]: row for row in table(contents[CODES])}
    others = other_names(ingredients, table(contents[SYNONYMS]), table(contents[NAMES]))

    named = {
        row["text"]: substance[row["ingredient"]]
        for row in table(contents[VARIANTS])
        if row["ingredient"]
    }
    keys = plain(named)
    texts: dict[str, str] = {}
    for text, found in named.items():
        if texts.setdefault(keys[text], found) != found:
            raise ValueError(f"{keys[text]!r} leads to two substances")

    used = sorted(set(texts.values()))
    comparable = plain(
        [
            *(shown[id] for id in used),
            *(name for each in others.values() for name in each),
        ]
    )
    rows = []
    for id in used:
        kept = {tuple(same_words(comparable[shown[id]])): shown[id]}
        for name in sorted(others.get(id, [])):
            if substances.JOIN.strip() in name:
                raise ValueError(f"{name!r} has the mark that separates the names")
            kept.setdefault(tuple(same_words(comparable[name])), name)
        rows.append(
            {
                "id": id,
                "name": shown[id],
                "other_names": substances.JOIN.join(list(kept.values())[1:]),
                "unii": codes[id]["unii"],
                "unii_reviewed": codes[id]["reviewed"] if codes[id]["unii"] else "",
            }
        )
    return [{"text": text, "substance": texts[text]} for text in sorted(texts)], rows


def write(path: Path, rows: Rows) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--from", dest="folder", type=Path, help="the data folder of the normalizer"
    )
    parser.add_argument(
        "--dest", type=Path, default=substances.FOLDER, help="where to write"
    )
    args = parser.parse_args(argv)

    contents = {name: fetch(name, args.folder) for name in FILES}
    texts, rows = build(contents)
    args.dest.mkdir(parents=True, exist_ok=True)
    write(args.dest / substances.TEXTS.name, texts)
    write(args.dest / substances.SUBSTANCES.name, rows)
    source = {
        "repository": REPOSITORY,
        "commit": COMMIT,
        "cum": json.loads(contents[SOURCES])["cum"]["release"],
        "license": {
            "id": "CC-BY-SA-4.0",
            "url": "https://creativecommons.org/licenses/by-sa/4.0/",
        },
        "sha256": {
            f"{FOLDER}/{name}": hashlib.sha256(contents[name]).hexdigest()
            for name in FILES
        },
    }
    (args.dest / substances.SOURCE.name).write_text(
        json.dumps(source, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(
        f"{len(texts):,} texts lead to {len(rows):,} substances; "
        f"{sum(bool(row['other_names']) for row in rows):,} have another name and "
        f"{sum(bool(row['unii']) for row in rows):,} a UNII"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

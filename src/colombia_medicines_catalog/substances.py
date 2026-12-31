"""The names and the UNII of the active ingredients, for the search.

INVIMA writes one substance in many ways: `ACETAMINOFEN` in most
registrations, `PARACETAMOL` in others. The folder `ingredients/` has what the
search needs to take them as one:

- `texts.csv`: which substance each ingredient text of the CUM names. A text
  that names several, or none, is not there.
- `substances.csv`: the name of each substance, its other names and its UNII,
  the code that the FDA gives a substance. `unii_reviewed` is `yes` only when
  a person reviewed the code.
- `source.json`: where they come from.

They are a copy, made by `scripts/copy_substances.py` from the lists of the
Colombian medicines normalizer. docs/names-and-unii.md says what they hold
and how good they are. They have their own license: see LICENSE-DATA.md.

A text that INVIMA writes for the first time in a later snapshot is not in the
copy: its registrations are found as they are written, as before, and show
no UNII.
"""

import csv
import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from colombia_medicines_catalog.sql import quote_text

FOLDER = Path(__file__).with_name("ingredients")
TEXTS = FOLDER / "texts.csv"
SUBSTANCES = FOLDER / "substances.csv"
SOURCE = FOLDER / "source.json"
JOIN = "; "  # between the other names of a substance
_NOT_KEPT = re.compile("[^a-z0-9]")


@dataclass(frozen=True)
class Substance:
    """An active ingredient, without the salt that a product declares."""

    id: str
    name: str
    other_names: tuple[str, ...]
    unii: str | None
    unii_reviewed: bool

    @property
    def names(self) -> tuple[str, ...]:
        return (self.name, *self.other_names)


@cache
def load() -> dict[str, Substance]:
    """Every substance, by its `id`."""
    with SUBSTANCES.open(encoding="utf-8", newline="") as file:
        return {
            row["id"]: Substance(
                id=row["id"],
                name=row["name"],
                other_names=tuple(filter(None, row["other_names"].split(JOIN))),
                unii=row["unii"] or None,
                unii_reviewed=row["unii_reviewed"] == "yes",
            )
            for row in csv.DictReader(file)
        }


def source() -> dict[str, Any]:
    """Where the names and the codes come from."""
    data: dict[str, Any] = json.loads(SOURCE.read_text(encoding="utf-8"))
    return data


def key(text: str) -> str:
    """SQL for the ingredient text in `text` as `texts.csv` writes it."""
    return rf"lower(strip_accents(trim(regexp_replace({text}, '\s+', ' ', 'g'))))"


def read(path: Path) -> str:
    """SQL that reads one of the files, every column as text."""
    return (
        f"read_csv({quote_text(str(path))}, header = true, all_varchar = true, "
        "delim = ',', quote = '\"', escape = '\"')"
    )


@dataclass(frozen=True)
class Name:
    """A name of a substance, or its UNII."""

    text: str
    of: Substance

    @property
    def is_code(self) -> bool:
        return self.text == self.of.unii

    def __str__(self) -> str:
        same = self.text == self.of.name
        return self.text if same else f"{self.text} ({self.of.name})"


@dataclass(frozen=True)
class Mention:
    """Some words of a search, from `start` to before `stop`, that are a name."""

    start: int
    stop: int
    names: tuple[Name, ...]  # several when more than one substance has it


def squeezed(text: str) -> str:
    """The letters and numbers of a text, in lower case and without accents."""
    letters = unicodedata.normalize("NFD", text).lower()
    return _NOT_KEPT.sub("", letters)


@cache
def _names() -> dict[str, tuple[Name, ...]]:
    found: dict[str, list[Name]] = {}
    for one in load().values():
        for text in filter(None, (*one.names, one.unii)):
            found.setdefault(squeezed(text), []).append(Name(text, one))
    return {text: tuple(names) for text, names in found.items()}


def mentions(words: Sequence[str]) -> list[Mention]:
    """The names that a search has whole, such as "vitamina c" in "vitamina c 500".

    Only whole names count: "niacina" is not a mention of niacinamida, and
    "vitamina" alone is not one of any vitamin. Spaces and hyphens do not
    matter. A name inside a longer one does not count: "alcohol isopropílico"
    does not mention alcohol.
    """
    found: list[Mention] = []
    for size in range(len(words), 0, -1):
        for start in range(len(words) - size + 1):
            stop = start + size
            if any(one.start <= start and stop <= one.stop for one in found):
                continue
            names = _names().get(squeezed("".join(words[start:stop])))
            if names:
                found.append(Mention(start, stop, names))
    return sorted(found, key=lambda one: one.start)

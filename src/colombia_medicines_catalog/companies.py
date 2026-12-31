"""The companies of the catalog, for the overview of the search page.

INVIMA gives no identifier for a company, only its name, and the same one is
written in many ways: `GENFAR S.A.` and `GENFAR S.A`, or `LABORATORIOS LA
SANTE LTDA` and `LABORATORIOS LA SANTÉ S.A.`. `company_key` gives two names
the same key only when they differ in:

- accents, case, punctuation and spaces;
- the legal form at the end: S.A., S.A.S. or Ltda., which a company can change
  and still be the same one, and `LTD` for `LIMITED`;
- what follows the legal form when it only names a plant (`PLANTA JAMUNDI`,
  `SEDE 4`) or a legal process (`EN REESTRUCTURACION`).

Everything else keeps two names apart. A subsidiary, a parent company abroad
(`BAYER S.A.` and `BAYER A.G.`) and a name with a spelling mistake are not
joined: the name alone cannot tell whether they are the same company.
"""

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any

import duckdb

TOP = 10  # companies in each ranking
GROUPS = 5  # ATC groups of a company, and companies of an ATC group
ROLES = {"holder": "TITULAR", "manufacturer": "FABRICANTE", "importer": "IMPORTADOR"}

# "OPHALACS.A." lost the space before its legal form; the points show it.
_GLUED = re.compile(r"(?<=[A-Z])(?=S\. ?A\.( ?S\.?)?\.*$)")
_DROPPED = re.compile(r"[.,'`\u2019\u00b4]")  # and curly apostrophes
_SPACES = re.compile(r"[^A-Z0-9&+]+")
_LEGAL = r"(?:S ?A ?S|S ?A ?C ?I|S ?A|LTDA|LIMITADA)"
_AFTER = re.compile(rf"(?<= )({_LEGAL}) (?:(?:PLANTA|SEDE)\b|EN (?:RE|LIQ)[A-Z]+\b).*$")
_ENDING = re.compile(r"(?: (?:S ?A ?S|S ?A|LIMITADA)| ?LTDA)$")


def company_key(name: str) -> str:
    """The same text for the names that count as one company."""
    plain = unicodedata.normalize("NFD", name.upper())
    plain = "".join(letter for letter in plain if not unicodedata.combining(letter))
    plain = _GLUED.sub(" ", plain.strip())
    plain = _SPACES.sub(" ", _DROPPED.sub("", plain)).strip()
    plain = _ENDING.sub("", _AFTER.sub(r"\1", plain))
    return re.sub(r"LIMITED$", "LTD", plain.replace(" ", ""))


Registration = tuple[str, str]  # source_dataset, expediente
Found = dict[str, set[Registration]]


def rankings(connection: duckdb.DuckDBPyConnection, since: int) -> dict[str, Any]:
    """The companies with most registrations, by what they do in them.

    `connection` has the tables of a release and `validos`, its valid
    registrations. For each role there are three rankings: the valid
    registrations, those issued since the year `since` in any status, and all.
    A registration with two companies in a role counts for both. `profiles`
    has more about every company in a ranking, and `groups` the holders with
    most valid registrations in each ATC group.
    """
    rows = connection.execute(
        "SELECT DISTINCT 'TITULAR', source_dataset, expediente, titular "
        "FROM titulares WHERE titular IS NOT NULL UNION ALL "
        "SELECT DISTINCT tiporol, source_dataset, expediente, nombrerol "
        "FROM roles WHERE nombrerol IS NOT NULL "
        "AND tiporol IN ('FABRICANTE', 'IMPORTADOR')"  # a new role is left out
    ).fetchall()
    keys = {name: company_key(name) for name in {row[3] for row in rows}}
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    found: dict[str, Found] = {role: defaultdict(set) for role in ROLES.values()}
    for role, dataset, expediente, name in rows:
        spellings[keys[name]][name] += 1
        found[role][keys[name]].add((dataset, expediente))
    # A company is called as it is written most often.
    names = {
        key: min((-count, name) for name, count in counts.items())[1]
        for key, counts in spellings.items()
    }

    def registrations(query: str) -> set[Registration]:
        return {(row[0], row[1]) for row in connection.execute(query).fetchall()}

    views = {
        "valid": registrations("SELECT source_dataset, expediente FROM validos"),
        "recent": registrations(
            "SELECT source_dataset, expediente FROM registros "
            f"WHERE year(fechaexpedicion) >= {since}"
        ),
        "all": registrations("SELECT source_dataset, expediente FROM registros"),
    }
    ranked: dict[str, dict[str, Any]] = {}
    shown: set[str] = set()
    for label, role in ROLES.items():
        ranked[label] = {}
        for view, wanted in views.items():
            counts = _count(found[role], wanted)
            top = sorted(counts, key=lambda key: (-counts[key], names[key]))[:TOP]
            shown.update(top)
            ranked[label][view] = {
                "companies": len(counts),
                "registrations": len(set().union(*found[role].values()) & wanted),
                "in_top": len(set().union(*(found[role][key] for key in top)) & wanted),
                "top": [{"name": names[key], "count": counts[key]} for key in top],
            }

    letters: dict[Registration, set[str]] = defaultdict(set)
    for dataset, expediente, letter in connection.execute(
        "SELECT DISTINCT source_dataset, expediente, atc[1] FROM atc "
        "JOIN validos USING (source_dataset, expediente) WHERE atc IS NOT NULL"
    ).fetchall():
        letters[dataset, expediente].add(letter)
    by_letter: dict[str, Counter[str]] = defaultdict(Counter)
    for key, some in found[ROLES["holder"]].items():
        for one in some & views["valid"]:
            for letter in letters[one]:
                by_letter[letter][key] += 1
    holders = _holders(connection, keys)
    return {
        "since": since,
        "rankings": ranked,
        "profiles": {
            names[key]: {
                "spellings": len(spellings[key]),
                "counts": {
                    label: {
                        view: len(found[role].get(key, set()) & wanted)
                        for view, wanted in views.items()
                    }
                    for label, role in ROLES.items()
                },
                "groups": {
                    label: _groups(
                        letters[one]
                        for one in found[role].get(key, set()) & views["valid"]
                    )
                    for label, role in ROLES.items()
                },
                "holder_values": sorted(holders[key]),
            }
            for key in sorted(shown, key=lambda key: names[key])
        },
        "groups": {
            letter: [
                {"name": name, "count": -count}
                for count, name in sorted(
                    (-count, names[key]) for key, count in counts.items()
                )[:GROUPS]
            ]
            for letter, counts in sorted(by_letter.items())
        },
    }


def _count(found: Found, wanted: set[Registration]) -> dict[str, int]:
    counts = {key: len(some & wanted) for key, some in found.items()}
    return {key: count for key, count in counts.items() if count}


def _groups(letters: Iterable[set[str]]) -> list[dict[str, Any]]:
    counts = Counter(letter for some in letters for letter in some)
    return [
        {"letter": letter, "count": count}
        for letter, count in sorted(
            counts.items(), key=lambda item: (-item[1], item[0])
        )
    ][:GROUPS]


def _holders(
    connection: duckdb.DuckDBPyConnection, keys: dict[str, str]
) -> dict[str, set[str]]:
    """What the page's filter by holder has for each company, in the valid
    registrations: the names of a presentation, joined as the search does."""
    values: dict[str, set[str]] = defaultdict(set)
    for (names,) in connection.execute(
        "SELECT DISTINCT names FROM (SELECT list(DISTINCT titular ORDER BY titular) "
        "AS names FROM titulares JOIN validos USING (source_dataset, expediente) "
        "WHERE titular IS NOT NULL "
        "GROUP BY source_dataset, expediente, consecutivocum)"
    ).fetchall():
        for name in names:
            values[keys[name]].add(" / ".join(names))
    return values

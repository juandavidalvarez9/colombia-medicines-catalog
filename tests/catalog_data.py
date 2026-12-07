"""Real CUM rows taken through the real download, cleaning and normalization.

The vigentes rows are every row of five real registrations
(data/socrata/normalize_cases.json), each picked for one shape the model must
handle. The other three datasets use the recorded cases of the cleaning tests,
plus two real registrations from vencidos and otros estados that the
full-data run showed the model must handle.
"""

import dataclasses
import json
import re
from pathlib import Path

from colombia_medicines_catalog import download as download_module
from colombia_medicines_catalog.clean import clean_copy
from colombia_medicines_catalog.normalize import normalize
from colombia_medicines_catalog.source import DATASETS
from colombia_medicines_catalog.source_contract import load_contract

from .fake_socrata import PAGE_ROWS, Run, serve

DATA = Path(__file__).parent / "data" / "socrata"
VIGENTES = json.loads((DATA / "normalize_cases.json").read_text(encoding="utf-8"))
CASES = json.loads((DATA / "cases.json").read_text(encoding="utf-8"))["cases"]

Rows = list[dict[str, str]]


def source_rows() -> dict[str, Rows]:
    rows: dict[str, Rows] = {"i7cb-raxc": [dict(row) for row in VIGENTES["rows"]]}
    for case in [*CASES.values(), *VIGENTES["other_datasets"]]:
        if case["dataset"] != "i7cb-raxc":
            rows.setdefault(case["dataset"], []).extend(dict(r) for r in case["rows"])
    return rows


def build_clean(base: Path, rows: dict[str, Rows], version: int = 1794831203) -> Path:
    """Download, check and clean a copy of each dataset made of `rows`."""
    contract = dataclasses.replace(load_contract(), small_dataset_rows=10**9)
    with serve() as socrata:
        socrata.rows_for.update(rows)
        socrata.versions = [version]
        for dataset in DATASETS:
            folder = download_module.download(
                dataset,
                base / "raw",
                base_url=socrata.url,
                page_rows=PAGE_ROWS,
                sleep=Run().sleeps.append,
            ).folder
            clean_copy(folder, dataset.id, contract, base / "clean")
    return base / "clean"


def build_normalized(base: Path) -> Path:
    """The folder of a normalized snapshot made of `source_rows()`."""
    return normalize(build_clean(base, source_rows()), base / "normalized").folder


def card_columns(card: str, table: str) -> list[tuple[str, str]]:
    """The (column, type) rows the data card lists for `table`.

    Fails when the card has no section for the table, or a column without a
    meaning.
    """
    section = re.search(rf"^### `{table}`\n(.*?)(?=^#)", card, re.MULTILINE | re.DOTALL)
    assert section, f"the card has no section for {table}"
    rows = re.findall(
        r"^\| `([a-z_]+)` \| ([A-Z]+) \| (.+?) \|$", section.group(1), re.MULTILINE
    )
    assert all(meaning.strip() for _name, _kind, meaning in rows)
    return [(name, kind) for name, kind, _meaning in rows]

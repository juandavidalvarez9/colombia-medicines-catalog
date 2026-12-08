"""What each CUM dataset is expected to look like: the source contract.

The contract lives in `source_contract.json`, next to this file. For each of
the four datasets it lists:

- the 29 columns, each with the type that datos.gov.co declares for it. The
  types differ between datasets: some dates are text in one and
  calendar_date in another, so each dataset has its own list;
- the version (`rowsUpdatedAt`) and row count of the last copy that was
  accepted.

A dataset breaks the contract when:

- a column is missing, a new column appears, or a column's declared type
  changes. A fix by INVIMA, such as turning a text date into a date, is a
  change too: the cleaning has to be adapted before it is accepted;
- a row has a field that is not one of the columns;
- its row count differs from the accepted count by more than
  `max_row_change` (10%), up or down. A dataset with fewer accepted rows than
  `small_dataset_rows` (1,000) only needs at least one row: a 10% change
  there is a handful of registrations.

When the source changes on purpose, the change is accepted by editing
`source_contract.json` in a pull request, where it can be reviewed.
"""

import datetime
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

CONTRACT_FILE = Path(__file__).with_name("source_contract.json")


@dataclass(frozen=True)
class DatasetContract:
    """The columns of one dataset and the last copy of it that was accepted."""

    columns: Mapping[str, str]
    accepted_version: int
    accepted_rows: int

    @property
    def accepted_on(self) -> datetime.date:
        return datetime.datetime.fromtimestamp(
            self.accepted_version, datetime.UTC
        ).date()


@dataclass(frozen=True)
class SourceContract:
    """The contract of the four datasets, by dataset id."""

    max_row_change: float
    small_dataset_rows: int
    datasets: Mapping[str, DatasetContract]

    def column_problems(self, dataset_id: str, metadata: object) -> list[str]:
        """Compare the columns declared in `metadata` with the contract."""
        declared = _declared_columns(metadata)
        if declared is None:
            return ["the metadata has no list of columns"]
        expected = self.datasets[dataset_id].columns
        problems = []
        for name, kind in expected.items():
            if name not in declared:
                problems.append(f"column {name!r} is missing")
            elif declared[name] != kind:
                problems.append(
                    f"column {name!r} changed type from {kind} to {declared[name]}"
                )
        problems += [
            f"new column {name!r} ({kind})"
            for name, kind in declared.items()
            if name not in expected
        ]
        return problems

    def field_problems(
        self, dataset_id: str, rows: Iterable[Mapping[str, object]]
    ) -> list[str]:
        """Report fields of `rows` that are not columns, most frequent first."""
        columns = self.datasets[dataset_id].columns
        unknown: Counter[str] = Counter()
        for row in rows:
            unknown.update(name for name in row if name not in columns)
        ordered = sorted(unknown.items(), key=lambda item: (-item[1], item[0]))
        return [
            f"{count} {'row has' if count == 1 else 'rows have'} field {name!r}, "
            "which is not a column"
            for name, count in ordered
        ]

    def row_problems(self, dataset_id: str, rows: int) -> list[str]:
        """Compare a row count with the count of the accepted copy."""
        dataset = self.datasets[dataset_id]
        accepted = dataset.accepted_rows
        if accepted < self.small_dataset_rows:
            return [] if rows > 0 else ["the dataset has no rows"]
        change = rows / accepted - 1
        if abs(change) <= self.max_row_change:
            return []
        return [
            f"{rows} rows, {change:+.1%} against the {accepted} rows accepted on "
            f"{dataset.accepted_on}; the limit is {self.max_row_change:.0%}"
        ]


def accept(path: Path, copies: Mapping[str, tuple[int, int]]) -> None:
    """Record copies as the accepted ones in the contract file at `path`.

    `copies` maps a dataset id to the version and row count of its copy.
    Everything else in the file stays as it is, and the file keeps the
    layout it has in the repository, so a pull request shows only the
    numbers that changed.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    for dataset_id, (version, rows) in copies.items():
        data["datasets"][dataset_id]["accepted"] = {"version": version, "rows": rows}
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def load_contract(path: Path = CONTRACT_FILE) -> SourceContract:
    """Read the source contract from `path`."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return SourceContract(
        max_row_change=float(data["max_row_change"]),
        small_dataset_rows=int(data["small_dataset_rows"]),
        datasets={
            dataset_id: DatasetContract(
                columns=dict(dataset["columns"]),
                accepted_version=int(dataset["accepted"]["version"]),
                accepted_rows=int(dataset["accepted"]["rows"]),
            )
            for dataset_id, dataset in data["datasets"].items()
        },
    )


def _declared_columns(metadata: object) -> dict[str, str] | None:
    """The columns that Socrata metadata declares, as {name: type}."""
    if not isinstance(metadata, dict):
        return None
    columns = metadata.get("columns")
    if not isinstance(columns, list):
        return None
    declared = {}
    for column in columns:
        if not isinstance(column, dict):
            return None
        name, kind = column.get("fieldName"), column.get("dataTypeName")
        if not isinstance(name, str) or not isinstance(kind, str):
            return None
        declared[name] = kind
    return declared

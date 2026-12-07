"""Command-line entry point."""

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from colombia_medicines_catalog import (
    __version__,
    clean,
    download,
    source,
    source_contract,
)
from colombia_medicines_catalog.contract import ContractError
from colombia_medicines_catalog.pipeline import EXAMPLE_CONTRACT, run

PROG = "colmed"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Starting point for small, tested data products.",
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")

    commands = parser.add_subparsers(dest="command", title="commands")
    run_parser = commands.add_parser(
        "run",
        help="check a CSV file and write it as Parquet",
        description="Check a CSV file against the contract and write it as Parquet.",
    )
    run_parser.add_argument("source", type=Path, help="CSV file to read")
    run_parser.add_argument("dest", type=Path, help="Parquet file to write")

    commands.add_parser(
        "check-source",
        help="check that the CUM datasets on datos.gov.co can be read",
        description=(
            "Read the metadata and a first page of rows of each CUM dataset on "
            "datos.gov.co, and report what looks wrong. Set SOCRATA_APP_TOKEN "
            "to send an app token."
        ),
    )

    download_parser = commands.add_parser(
        "download",
        help="download a full copy of the CUM datasets",
        description=(
            "Download every row of each CUM dataset on datos.gov.co, as the "
            "source sends it, with a manifest of what was saved. A download "
            "that stops can be resumed by running the same command again. "
            "Set SOCRATA_APP_TOKEN to send an app token."
        ),
    )
    download_parser.add_argument(
        "--dest",
        type=Path,
        default=download.DEFAULT_DEST,
        help=f"folder to save the copy in (default: {download.DEFAULT_DEST})",
    )

    check_copy_parser = commands.add_parser(
        "check-copy",
        help="check the downloaded copy against the source contract",
        description=(
            "Check the newest finished copy of each CUM dataset against the "
            "source contract: its files are unchanged, its columns and their "
            "types are the expected ones, its rows have no other fields, and "
            "its row count is within the allowed change. Needs no network."
        ),
    )
    check_copy_parser.add_argument(
        "--dest",
        type=Path,
        default=download.DEFAULT_DEST,
        help=f"folder the copy was saved in (default: {download.DEFAULT_DEST})",
    )

    clean_parser = commands.add_parser(
        "clean",
        help="clean the downloaded copy: dates, fill values and SIN DATO",
        description=(
            "Clean the newest finished copy of each CUM dataset: read the "
            "dates, empty the fill values with a note that says why, and "
            "remove SIN DATO. Writes a Parquet file and a quality report per "
            "dataset. A copy that breaks the source contract is not cleaned."
        ),
    )
    clean_parser.add_argument(
        "--raw",
        type=Path,
        default=download.DEFAULT_DEST,
        help=f"folder the copy was saved in (default: {download.DEFAULT_DEST})",
    )
    clean_parser.add_argument(
        "--dest",
        type=Path,
        default=clean.DEFAULT_DEST,
        help=f"folder to write the clean data in (default: {clean.DEFAULT_DEST})",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the process exit code.

    0 means success, 1 means the input was rejected, and argparse exits with 2
    when the command itself is wrong. A bare call prints the help text.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "check-source":
        return _check_source()
    if args.command == "download":
        return _download(args.dest)
    if args.command == "check-copy":
        return _check_copy(args.dest)
    if args.command == "clean":
        return _clean(args.raw, args.dest)
    return _run(args.source, args.dest)


def _token() -> str | None:
    """Read the app token from the environment and say whether there is one."""
    token = os.environ.get("SOCRATA_APP_TOKEN")
    if token:
        print("Using the app token in SOCRATA_APP_TOKEN.")
    else:
        print("No app token: requests share the anonymous limit.")
    return token


def _check_source() -> int:
    checks = source.check_source(token=_token())
    for check in checks:
        label = f"{check.dataset.id}  {check.dataset.status}"
        if check.ok:
            print(
                f"{label}  updated {check.updated_on}  {check.columns} columns  "
                f"{check.license}  sample of {check.sample_rows} rows  ok"
            )
        else:
            print(f"{label}  PROBLEM")
            for problem in check.problems:
                print(f"  - {problem}")

    failed = sum(not check.ok for check in checks)
    if failed:
        print(f"{failed} of {len(checks)} datasets have problems.")
        return 1
    print(f"All {len(checks)} datasets can be read.")
    return 0


def _download(dest: Path) -> int:
    token = _token()
    failed = 0
    for dataset in source.DATASETS:
        label = f"{dataset.id}  {dataset.status}"
        try:
            report = download.download(dataset, dest, token=token, log=print)
        except source.SourceError as error:
            failed += 1
            print(f"{label}  PROBLEM")
            print(f"  - {error}")
            continue
        print(
            f"{label}  version of {report.updated_at.date()}  "
            f"{report.rows} rows in {report.pages} pages "
            f"({report.pages - report.reused_pages} downloaded, "
            f"{report.reused_pages} reused)  {report.folder}"
        )

    total = len(source.DATASETS)
    if failed:
        print(
            f"{failed} of {total} datasets could not be downloaded. "
            "Run the same command again to resume."
        )
        return 1
    print(f"All {total} datasets downloaded.")
    return 0


def _check_copy(dest: Path) -> int:
    contract = source_contract.load_contract()
    failed = 0
    for dataset in source.DATASETS:
        label = f"{dataset.id}  {dataset.status}"
        folder = download.latest_copy(dest, dataset.id)
        if folder is None:
            failed += 1
            print(f"{label}  PROBLEM")
            missing = dest / dataset.id
            print(f"  - no finished copy in {missing}; run `colmed download` first")
            continue
        check = download.check_copy(folder, dataset.id, contract)
        if not check.ok:
            failed += 1
            print(f"{label}  PROBLEM")
            for problem in check.problems:
                print(f"  - {problem}")
            continue
        print(f"{label}  version of {check.updated_at.date()}  {check.rows} rows  ok")

    total = len(source.DATASETS)
    if failed:
        print(f"{failed} of {total} copies break the source contract.")
        return 1
    print(f"All {total} copies meet the source contract.")
    return 0


def _clean(raw: Path, dest: Path) -> int:
    contract = source_contract.load_contract()
    failed = 0
    for dataset in source.DATASETS:
        label = f"{dataset.id}  {dataset.status}"
        folder = download.latest_copy(raw, dataset.id)
        if folder is None:
            failed += 1
            print(f"{label}  PROBLEM")
            missing = raw / dataset.id
            print(f"  - no finished copy in {missing}; run `colmed download` first")
            continue
        try:
            report = clean.clean_copy(folder, dataset.id, contract, dest)
        except clean.CleanError as error:
            failed += 1
            print(f"{label}  PROBLEM")
            print(f"  - {error}")
            continue
        updated_on = report.updated_at.date()
        print(
            f"{label}  version of {updated_on}  {report.rows_in} rows in, "
            f"{report.rows_out} rows out  {report.output.parent}"
        )
        for column, rule, rows in report.quality:
            print(f"  {column}: {rule}  {rows}")

    total = len(source.DATASETS)
    if failed:
        print(f"{failed} of {total} datasets could not be cleaned.")
        return 1
    print(f"All {total} datasets cleaned.")
    return 0


def _run(source: Path, dest: Path) -> int:
    try:
        report = run(source, dest, EXAMPLE_CONTRACT)
    except FileNotFoundError as error:
        print(error, file=sys.stderr)
        return 1
    except ContractError as error:
        print(f"{source} does not meet the contract:", file=sys.stderr)
        for violation in error.violations:
            print(f"- {violation}", file=sys.stderr)
        return 1
    print(f"Wrote {report.rows_out} rows to {report.output}")
    return 0

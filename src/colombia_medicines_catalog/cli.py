"""Command-line entry point."""

import argparse
import datetime
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from colombia_medicines_catalog import (
    __version__,
    clean,
    demo,
    download,
    export,
    fetch,
    normalize,
    notes,
    search,
    source,
    source_contract,
)

PROG = "colmed"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "The CUM of INVIMA, Colombia's register of medicines, as checked "
            "tables: download, clean, publish and search it."
        ),
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")

    commands = parser.add_subparsers(dest="command", title="commands")
    check_source_parser = commands.add_parser(
        "check-source",
        help="check that the CUM datasets on datos.gov.co can be read",
        description=(
            "Read the metadata and a first page of rows of each CUM dataset on "
            "datos.gov.co, and report what looks wrong. Set SOCRATA_APP_TOKEN "
            "to send an app token."
        ),
    )
    check_source_parser.add_argument(
        "--json",
        type=Path,
        metavar="PATH",
        help=(
            "when every dataset can be read, also write the source version "
            "(the snapshot it would make and each dataset's version) to PATH"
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

    accept_parser = commands.add_parser(
        "accept",
        help="record the downloaded copy as the accepted one in the contract",
        description=(
            "Check the newest finished copy of each CUM dataset against the "
            "source contract and, when all four meet it, record their versions "
            "and row counts as the accepted ones. The next copies are compared "
            "with these. A copy that breaks the contract, or is older than the "
            "accepted one, is not accepted, and the contract is not changed."
        ),
    )
    accept_parser.add_argument(
        "--raw",
        type=Path,
        default=download.DEFAULT_DEST,
        help=f"folder the copy was saved in (default: {download.DEFAULT_DEST})",
    )
    accept_parser.add_argument(
        "--contract",
        type=Path,
        default=source_contract.CONTRACT_FILE,
        help="contract file to update (default: the one in the package)",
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

    normalize_parser = commands.add_parser(
        "normalize",
        help="split the clean data into one table per entity",
        description=(
            "Split the newest clean copy of the four CUM datasets into tables: "
            "registrations, presentations, holders, composition, routes, ATC "
            "codes and roles. Checks that the tables rebuild every clean row, "
            "and writes nothing when the data does not fit the model."
        ),
    )
    normalize_parser.add_argument(
        "--clean",
        type=Path,
        default=normalize.DEFAULT_SOURCE,
        help=f"folder of the clean data (default: {normalize.DEFAULT_SOURCE})",
    )
    normalize_parser.add_argument(
        "--dest",
        type=Path,
        default=normalize.DEFAULT_DEST,
        help=f"folder to write the tables in (default: {normalize.DEFAULT_DEST})",
    )

    export_parser = commands.add_parser(
        "export",
        help="write the newest snapshot as DuckDB, Parquet and CSV",
        description=(
            "Write the newest normalized snapshot as a release: one DuckDB "
            "database, a Parquet and a CSV file per table, the data card, and a "
            "manifest with every file's SHA-256. Checks the release before "
            "keeping it, and keeps nothing when the check fails."
        ),
    )
    export_parser.add_argument(
        "--normalized",
        type=Path,
        default=export.DEFAULT_SOURCE,
        help=f"folder of the normalized tables (default: {export.DEFAULT_SOURCE})",
    )
    export_parser.add_argument(
        "--dest",
        type=Path,
        default=export.DEFAULT_DEST,
        help=f"folder to write the release in (default: {export.DEFAULT_DEST})",
    )
    export_parser.add_argument(
        "--card",
        type=Path,
        default=export.DEFAULT_CARD,
        help=f"data card to ship with the release (default: {export.DEFAULT_CARD})",
    )
    export_parser.add_argument(
        "--previous",
        type=Path,
        default=None,
        help=(
            "previous snapshot, a normalized snapshot or a release folder: the "
            "release then lists what changed since it"
        ),
    )

    check_release_parser = commands.add_parser(
        "check-release",
        help="check a release folder against its manifest",
        description=(
            "Check that every file of a release matches its size and SHA-256 in "
            "manifest.json, that each table has the same rows in DuckDB, Parquet "
            "and CSV, and that SHA256SUMS agrees with the manifest."
        ),
    )
    check_release_parser.add_argument(
        "folder", type=Path, help="release folder, such as data/release/2026-11-16"
    )

    demo_parser = commands.add_parser(
        "demo",
        help="build the search demo, a static site, from a release",
        description=(
            "Build the search demo from a release: a page that searches the "
            "release in the browser, as `colmed search` does, and its data."
        ),
    )
    demo_parser.add_argument(
        "--release",
        type=Path,
        help=f"release folder (default: the newest in {search.DEFAULT_RELEASES})",
    )
    demo_parser.add_argument(
        "--dest",
        type=Path,
        default=demo.DEFAULT_DEST,
        help=f"folder to write the site to (default: {demo.DEFAULT_DEST})",
    )

    notes_parser = commands.add_parser(
        "release-notes",
        help="print the release notes of a release folder",
        description=(
            "Print, as Markdown, the notes that the release workflow puts on a "
            "GitHub release: the snapshot, the rows of each table, the changes "
            "since the previous snapshot, the source versions and the license."
        ),
    )
    notes_parser.add_argument("folder", type=Path, help="release folder")
    notes_parser.add_argument(
        "--note", help="an extra paragraph, printed after the changes"
    )

    search_parser = commands.add_parser(
        "search",
        help="find presentations by name, ingredient, code or company",
        description=(
            "Find the presentations whose product name, registration number, "
            "CUM code, expediente, active ingredients, ATC codes, holders or "
            "companies contain every word you give. Another name of an active "
            "ingredient, or its UNII, finds it too. Case and accents do not "
            "matter. Valid registrations and active CUM codes come first."
        ),
    )
    search_parser.add_argument(
        "words", nargs="*", help="words to look for; every word must match"
    )
    search_parser.add_argument(
        "--release",
        type=Path,
        default=None,
        help=(
            "release folder to search "
            f"(default: the newest in {search.DEFAULT_RELEASES})"
        ),
    )
    search_parser.add_argument(
        "--limit",
        type=_positive,
        default=20,
        help="most presentations to show (default: 20)",
    )
    search_parser.add_argument(
        "--as-written",
        action="store_true",
        help="find only the words that INVIMA writes, without other names",
    )
    return parser


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be 1 or more, not {number}")
    return number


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
        return _check_source(args.json)
    if args.command == "download":
        return _download(args.dest)
    if args.command == "check-copy":
        return _check_copy(args.dest)
    if args.command == "accept":
        return _accept(args.raw, args.contract)
    if args.command == "clean":
        return _clean(args.raw, args.dest)
    if args.command == "normalize":
        return _normalize(args.clean, args.dest)
    if args.command == "export":
        return _export(args.normalized, args.dest, args.card, args.previous)
    if args.command == "check-release":
        return _check_release(args.folder)
    if args.command == "demo":
        return _demo(args.release, args.dest)
    if args.command == "release-notes":
        return _release_notes(args.folder, args.note)
    # The only command left.
    return _search(" ".join(args.words), args.release, args.limit, args.as_written)


def _token() -> str | None:
    """Read the app token from the environment and say whether there is one."""
    token = os.environ.get("SOCRATA_APP_TOKEN")
    if token:
        print("Using the app token in SOCRATA_APP_TOKEN.")
    else:
        print("No app token: requests share the anonymous limit.")
    return token


def _check_source(version_file: Path | None) -> int:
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
    if version_file is not None:
        snapshot = source.snapshot_of(checks)
        version = {
            "snapshot": snapshot,
            "versions": {check.dataset.id: check.version for check in checks},
        }
        version_file.parent.mkdir(parents=True, exist_ok=True)
        version_file.write_text(json.dumps(version, indent=2) + "\n", encoding="utf-8")
        print(f"Source version of {snapshot} written to {version_file}")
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


def _accept(raw: Path, contract_file: Path) -> int:
    contract = source_contract.load_contract(contract_file)
    copies: dict[str, tuple[int, int]] = {}
    lines = []
    failed = 0
    for dataset in source.DATASETS:
        label = f"{dataset.id}  {dataset.status}"
        folder = download.latest_copy(raw, dataset.id)
        if folder is None:
            failed += 1
            missing = raw / dataset.id
            lines += [
                f"{label}  PROBLEM",
                f"  - no finished copy in {missing}; run `colmed download` first",
            ]
            continue
        check = download.check_copy(folder, dataset.id, contract)
        accepted = contract.datasets[dataset.id]
        problems = list(check.problems)
        if check.version < accepted.accepted_version:
            problems.append(
                f"the copy (version of {_moment(check.version)}) is older than "
                f"the accepted version ({_moment(accepted.accepted_version)})"
            )
        if problems:
            failed += 1
            lines += [f"{label}  PROBLEM", *(f"  - {problem}" for problem in problems)]
            continue
        copies[dataset.id] = (check.version, check.rows)
        copy = f"{label}  version of {check.updated_at.date()}  {check.rows} rows"
        if (check.version, check.rows) == (
            accepted.accepted_version,
            accepted.accepted_rows,
        ):
            lines.append(f"{copy}  already accepted")
        else:
            lines.append(
                f"{copy}  accepted (was version of {accepted.accepted_on}, "
                f"{accepted.accepted_rows} rows)"
            )

    for line in lines:
        print(line)
    if failed:
        print(
            f"{failed} of {len(source.DATASETS)} copies cannot be accepted; the "
            "contract was not changed. To accept a change on purpose, edit the "
            "contract by hand."
        )
        return 1
    if all(
        copies[dataset_id] == (dataset.accepted_version, dataset.accepted_rows)
        for dataset_id, dataset in contract.datasets.items()
    ):
        print("The contract already accepts these copies.")
        return 0
    source_contract.accept(contract_file, copies)
    print(f"Contract updated: {contract_file}")
    return 0


def _moment(version: int) -> str:
    """A source version as a UTC time, to the second."""
    moment = datetime.datetime.fromtimestamp(version, datetime.UTC)
    return moment.strftime("%Y-%m-%d %H:%M:%S UTC")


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


def _normalize(clean_dir: Path, dest: Path) -> int:
    try:
        report = normalize.normalize(clean_dir, dest)
    except normalize.NormalizeError as error:
        print("The clean data does not fit the table model:")
        for problem in error.problems:
            print(f"  - {problem}")
        return 1
    print(f"Snapshot {report.snapshot} written to {report.folder}")
    for name, rows in report.tables.items():
        print(f"  {name}  {rows} rows")
    for dataset in source.DATASETS:
        print(
            f"  {dataset.id}  {dataset.status}  "
            f"{report.registrations[dataset.id]} registrations, "
            f"{report.presentations[dataset.id]} presentations"
        )
    print(f"{report.rows_clean} clean rows rebuilt exactly from the tables.")
    several = report.presentations_with_several_holders
    if several:
        print(
            f"{several} {'presentation has' if several == 1 else 'presentations have'} "
            "more than one holder name; the tables keep the names, not which row "
            "carried each."
        )
    shared = report.registrations_in_several_datasets
    if shared:
        verb = "registration appears" if shared == 1 else "registrations appear"
        print(f"{shared} {verb} in more than one dataset.")
    return 0


RELEASE_OK = (
    "Every file matches manifest.json, and the three formats hold the same rows."
)


CHANGE_WORDS = {"alta": "added", "baja": "removed", "modificacion": "modified"}


def _export(normalized_dir: Path, dest: Path, card: Path, previous: Path | None) -> int:
    try:
        report = export.export_release(normalized_dir, dest, card, previous)
    except export.ExportError as error:
        print("The release could not be written:")
        for problem in error.problems:
            print(f"  - {problem}")
        return 1
    print(f"Release {report.snapshot} written to {report.folder}")
    for name, size in report.files.items():
        print(f"  {name}  {size:,} bytes")
    if report.previous is not None and not report.changes:
        print(f"No changes since {report.previous}.")
    elif report.previous is not None:
        print(f"Changes since {report.previous}:")
        for table, counts in report.changes.items():
            listed = ", ".join(
                f"{n} {CHANGE_WORDS[kind]}" for kind, n in counts.items()
            )
            print(f"  {table}  {listed}")
    print(RELEASE_OK)
    return 0


def _check_release(folder: Path) -> int:
    problems = export.check_release(folder)
    if problems:
        print("The release does not match its manifest:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(RELEASE_OK)
    return 0


def _demo(release: Path | None, dest: Path) -> int:
    if release is None:
        release = search.latest_release(search.DEFAULT_RELEASES)
    if release is None:
        print(
            f"No release in {search.DEFAULT_RELEASES}; run `colmed export` first, "
            "or pass --release"
        )
        return 1
    try:
        report = demo.build_site(release, dest)
    except demo.DemoError as error:
        print("The search demo could not be built:")
        for problem in error.problems:
            print(f"  - {problem}")
        return 1
    print(f"Search demo for the snapshot of {report.snapshot} written to {dest}")
    print(
        f"  {report.presentations:,} presentations, "
        f"data {report.data_bytes / 1e6:.1f} MB"
    )
    print(f"  {report.named:.1%} of them with an ingredient of the list of names")
    print(f"  Try it: uv run python -m http.server --directory {dest}")
    return 0


def _release_notes(folder: Path, note: str | None) -> int:
    try:
        text = notes.release_notes(folder, note)
    except FileNotFoundError:
        # The notes usually go to a file, so the problem goes to stderr.
        print(f"no {export.MANIFEST} in {folder}", file=sys.stderr)
        return 1
    print(text)
    return 0


def _search(text: str, release: Path | None, limit: int, as_written: bool) -> int:
    # A search with no words fails before anything is downloaded for it.
    needs_download = text.split() and release is None
    if needs_download and search.latest_release(search.DEFAULT_RELEASES) is None:
        try:
            release = _published_release()
        except fetch.FetchError as error:
            print("The search could not run:")
            for problem in error.problems:
                print(f"  - {problem}")
            return 1
    try:
        result = search.search_registrations(
            release, text, limit, as_written=as_written
        )
    except search.SearchError as error:
        print("The search could not run:")
        for problem in error.problems:
            print(f"  - {problem}")
        return 1
    if not result.presentations:
        print(f'No presentation matches "{text}".')
        return 0
    print(f'{_counted(result)} "{text}":')
    if result.by_name:
        print(
            f"{result.by_name} of {result.registrations} registrations found by "
            "another name of an ingredient; use --as-written to leave them out."
        )
    for group in result.groups:
        print()
        _print_registration(group)
    shown = len(result.groups)
    if result.registrations > shown:
        print()
        print(
            f"Showing the first {shown} of {result.registrations} registrations; "
            "use --limit to see more."
        )
    return 0


def _counted(result: search.GroupedResult) -> str:
    """How many presentations and registrations match, in words."""
    presentations = "presentation" if result.presentations == 1 else "presentations"
    registrations = "registration" if result.registrations == 1 else "registrations"
    verb = "matches" if result.presentations == 1 else "match"
    return (
        f"{result.presentations} {presentations} in "
        f"{result.registrations} {registrations} {verb}"
    )


def _print_registration(group: search.Registration) -> None:
    """The registration once, then one line per presentation.

    A field goes on the registration's lines only when all its presentations
    have it alike; otherwise each presentation line ends with its own value.
    """
    shared = group.shared()
    first = group.presentations[0]
    expediente = first.cum.split("-")[0]
    print(shared.get("producto") or f"Expediente {expediente}")
    for names in (
        ("registrosanitario", "estadoregistro", "forma"),
        ("principios", "titulares"),
    ):
        values = [shared[name] or "-" for name in names if name in shared]
        if values:
            print("    " + " | ".join(values))
    codes = [f"{one.name} {one.unii}" for one in group.substances() if one.unii]
    if codes:
        print(f"    UNII: {', '.join(codes)}")
    if group.found_by:
        print(f"    Found by another name: {', '.join(map(str, group.found_by))}")
    own = group.own()
    # Codes and statuses are padded so that the packages line up.
    code_width = max(len(match.cum) for match in group.presentations)
    status_width = max(len(match.estadocum or "-") for match in group.presentations)
    for match in group.presentations:
        code = match.cum.ljust(code_width)
        status = (match.estadocum or "-").ljust(status_width)
        line = f"    {code}  {status}  {match.empaque or '-'}"
        extra = [getattr(match, name) or "-" for name in own]
        print(" | ".join([line, *extra]))


def _published_release() -> Path:
    """A copy of the newest published release, saying on stderr which one."""
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    fetched = fetch.latest_published(fetch.cache_dir(), token=token)
    if fetched.note:
        print(fetched.note, file=sys.stderr)
    if fetched.downloaded:
        size = sum(path.stat().st_size for path in fetched.folder.iterdir())
        print(
            f"Downloaded the published release {fetched.tag} ({size / 1e6:.1f} MB) "
            f"to {fetched.folder}",
            file=sys.stderr,
        )
    else:
        print(
            f"Searching the published release {fetched.tag}, from {fetched.folder}",
            file=sys.stderr,
        )
    return fetched.folder

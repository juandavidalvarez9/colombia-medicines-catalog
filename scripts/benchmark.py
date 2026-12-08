"""Measure how the pipeline scales on the real data and write the result as Markdown.

Run `uv run colmed download` once, then `uv run poe bench`. The script takes
the raw copy of the four CUM datasets (1x) and builds one ten times larger
(10x), then runs each stage of the pipeline on both and writes the time and
the peak memory to `docs/benchmarks.md`:

- clean: check each raw copy against the source contract and clean it;
- normalize: split the clean rows into tables and check they rebuild them;
- export: write the release with the snapshot as its own previous one, so
  the comparison runs at full cost, and check the release;
- search: search the release once per run.

Each stage at each scale runs in a new Python process. The operating system
keeps one peak memory figure per process and never lowers it, so stages that
shared a process would hide each other's memory use.
"""

import argparse
import dataclasses
import datetime
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from colombia_medicines_catalog import download, export, normalize, search, source
from colombia_medicines_catalog.clean import clean_copy
from colombia_medicines_catalog.source_contract import load_contract

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "docs" / "benchmarks.md"
DEFAULT_RAW = download.DEFAULT_DEST
CARD = ROOT / "docs" / "data-card.md"
STAGES = ("clean", "normalize", "export", "search")
SEARCH_TEXT = "acetaminofen 500"
RENAMED = ("expediente", "expedientecum")
MEGABYTE = 1024 * 1024


@dataclass(frozen=True)
class Measurement:
    """One stage at one scale: the median time and the peak memory."""

    stage: str
    scale: str
    seconds: float
    peak_bytes: int


@dataclass(frozen=True)
class Scale:
    """The raw copy one scale starts from."""

    name: str
    rows: int
    raw_bytes: int


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.measure is not None:
        result = measure(args.measure, args.raw, args.work, args.repeats, args.factor)
        print(json.dumps(result))
        return 0

    for dataset in source.DATASETS:
        if download.latest_copy(args.raw, dataset.id) is None:
            print(
                f"no raw copy of {dataset.id} in {args.raw}; "
                "run `uv run colmed download` first",
                file=sys.stderr,
            )
            return 1

    with tempfile.TemporaryDirectory() as work_dir:
        work = Path(work_dir)
        larger = scale_copy(args.raw, work / "raw", args.factor)
        scales = []
        measurements = []
        for name, raw in (("1x", args.raw), (f"{args.factor}x", larger)):
            rows, raw_bytes = raw_size(raw)
            scales.append(Scale(name, rows, raw_bytes))
            measurements += [
                measure_in_new_process(
                    stage, name, raw, work / name, args.repeats, args.factor
                )
                for stage in STAGES
            ]
        snapshot = source_date(args.raw)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        render_report(scales, measurements, args.factor, args.repeats, snapshot),
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")
    return 0


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--raw",
        type=Path,
        default=DEFAULT_RAW,
        help=f"folder of the raw copy (default: {DEFAULT_RAW})",
    )
    parser.add_argument(
        "--factor",
        type=at_least(2),
        default=10,
        help="how many times bigger the second copy is (default: 10)",
    )
    parser.add_argument(
        "--repeats",
        type=at_least(1),
        default=3,
        help="runs per stage; the report shows the median time (default: 3)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Markdown file to write (default: docs/benchmarks.md)",
    )
    # Used by the script itself to measure one stage in a new process.
    parser.add_argument("--measure", choices=STAGES, help=argparse.SUPPRESS)
    parser.add_argument("--work", type=Path, help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def at_least(minimum: int) -> Callable[[str], int]:
    """Return an argparse type that accepts whole numbers from `minimum` up."""

    def whole_number(text: str) -> int:
        value = int(text)
        if value < minimum:
            raise argparse.ArgumentTypeError(f"must be {minimum} or more")
        return value

    return whole_number


def scale_copy(raw: Path, dest: Path, factor: int) -> Path:
    """Write the raw copy `factor` times over to `dest`, as the download would.

    Copy 0 keeps every row as it is. Copy k renames each registration: its
    expediente and expedientecum become `k` followed by the value padded with
    zeros to 15 characters. No renamed number can equal a real one, which has
    at most 11 digits, or one of another copy, so every copy adds its own
    registrations and the tables keep their shape.
    """
    for dataset in source.DATASETS:
        original = download.latest_copy(raw, dataset.id)
        assert original is not None, f"no raw copy of {dataset.id} in {raw}"
        manifest = download.read_copy(original)
        folder = dest / dataset.id / original.name
        folder.mkdir(parents=True)
        shutil.copyfile(original / download.METADATA, folder / download.METADATA)
        pages: list[dict[str, Any]] = []
        for k in range(factor):
            for page in manifest["pages"]:
                rows = json.loads((original / page["file"]).read_bytes())
                if k:
                    rows = [renamed(row, k) for row in rows]
                body = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
                name = f"page-{len(pages):05d}.json"
                (folder / name).write_bytes(body.encode())
                pages.append(
                    {
                        "file": name,
                        "bytes": len(body.encode()),
                        "sha256": hashlib.sha256(body.encode()).hexdigest(),
                        "rows": len(rows),
                    }
                )
        scaled = {**manifest, "rows": manifest["rows"] * factor, "pages": pages}
        (folder / download.MANIFEST).write_text(
            json.dumps(scaled, indent=2) + "\n", encoding="utf-8"
        )
    return dest


def renamed(row: dict[str, Any], k: int) -> dict[str, Any]:
    return {
        name: f"{k}{str(value).rjust(15, '0')}" if name in RENAMED else value
        for name, value in row.items()
    }


def raw_size(raw: Path) -> tuple[int, int]:
    """Rows and bytes of the newest raw copy of each dataset."""
    rows = size = 0
    for dataset in source.DATASETS:
        copy = download.latest_copy(raw, dataset.id)
        assert copy is not None
        manifest = download.read_copy(copy)
        rows += manifest["rows"]
        size += manifest["metadata"]["bytes"]
        size += sum(page["bytes"] for page in manifest["pages"])
    return rows, size


def source_date(raw: Path) -> str:
    """The date of the newest source version in the raw copy."""
    dates = []
    for dataset in source.DATASETS:
        copy = download.latest_copy(raw, dataset.id)
        assert copy is not None
        updated: str = download.read_copy(copy)["updated_at"]
        dates.append(updated[:10])
    return max(dates)


def measure_in_new_process(
    stage: str, scale: str, raw: Path, work: Path, repeats: int, factor: int
) -> Measurement:
    child = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--measure",
            stage,
            "--raw",
            str(raw),
            "--work",
            str(work),
            "--repeats",
            str(repeats),
            "--factor",
            str(factor),
        ],
        stdout=subprocess.PIPE,  # the child's errors go straight to the terminal
        text=True,
        check=True,
    )
    result = json.loads(child.stdout)
    return Measurement(
        stage=stage,
        scale=scale,
        seconds=statistics.median(result["seconds"]),
        peak_bytes=result["peak_bytes"],
    )


def measure(
    stage: str, raw: Path, work: Path, repeats: int, factor: int
) -> dict[str, Any]:
    """Run one stage `repeats` times and return its times and peak memory.

    Each stage reads what the stage before it wrote in `work`. The source
    contract allows the row counts to change by up to `factor` times, which a
    larger copy does on purpose.
    """
    contract = dataclasses.replace(load_contract(), max_row_change=float(factor))

    def clean() -> None:
        for dataset in source.DATASETS:
            copy = download.latest_copy(raw, dataset.id)
            assert copy is not None
            clean_copy(copy, dataset.id, contract, work / "clean")

    def tables() -> None:
        normalize.normalize(work / "clean", work / "normalized")

    def release() -> None:
        previous = export.latest_snapshot(work / "normalized")
        export.export_release(
            work / "normalized", work / "release", CARD, previous=previous
        )

    def find() -> None:
        search.search(search.latest_release(work / "release"), SEARCH_TEXT, limit=20)

    run = {"clean": clean, "normalize": tables, "export": release, "search": find}
    seconds = []
    for _ in range(repeats):
        started = time.perf_counter()
        run[stage]()
        seconds.append(time.perf_counter() - started)
    return {"seconds": seconds, "peak_bytes": peak_memory_bytes()}


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _MemoryCounters(ctypes.Structure):
        """PROCESS_MEMORY_COUNTERS, as the Windows API defines it."""

        _fields_ = (
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        )

    def peak_memory_bytes() -> int:
        """Return the most memory this process has held, as Windows reports it."""
        counters = _MemoryCounters()
        counters.cb = ctypes.sizeof(_MemoryCounters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_MemoryCounters),
            wintypes.DWORD,
        )
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if not psapi.GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return int(counters.PeakWorkingSetSize)

    def memory_installed() -> str:
        return ""

elif sys.platform == "linux":

    def peak_memory_bytes() -> int:
        """Return the most memory this process has held, as Linux reports it.

        VmHWM counts only this program. The peak in getrusage survives the
        start of a new program, so a stage would report the peak of the
        process that started it.
        """
        status = Path("/proc/self/status").read_text(encoding="utf-8")
        line = next(line for line in status.splitlines() if line.startswith("VmHWM:"))
        return int(line.split()[1]) * 1024  # in kilobytes

    def memory_installed() -> str:
        """The machine's memory, as `, 16.0 GB of memory`."""
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        return f", {total / 1024**3:.1f} GB of memory"

else:
    import resource

    def peak_memory_bytes() -> int:
        """Return the most memory this process has held, as macOS reports it.

        Not checked by the tests in CI, which run on Linux and Windows only.
        """
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # in bytes

    def memory_installed() -> str:
        """The machine's memory, as `, 16.0 GB of memory`, where it can be read."""
        try:
            total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        except (ValueError, OSError):
            return ""
        return f", {total / 1024**3:.1f} GB of memory"


def render_report(
    scales: Sequence[Scale],
    measurements: Sequence[Measurement],
    factor: int,
    repeats: int,
    snapshot: str,
) -> str:
    small, large = scales
    seconds = {(m.stage, m.scale): m.seconds for m in measurements}
    peaks = {(m.stage, m.scale): m.peak_bytes for m in measurements}
    totals = {
        scale.name: sum(seconds[stage, scale.name] for stage in STAGES)
        for scale in scales
    }
    head = f"| Stage | {small.name} | {large.name} | {large.name} / {small.name} |"
    rule = "| --- | --- | --- | --- |"

    def row(label: str, one: float, other: float, show: Callable[[float], str]) -> str:
        return f"| {label} | {show(one)} | {show(other)} | {other / one:.1f} |"

    times = [
        row(s, seconds[s, small.name], seconds[s, large.name], duration) for s in STAGES
    ]
    times.append(row("total", totals[small.name], totals[large.name], duration))
    memory = [
        row(s, peaks[s, small.name], peaks[s, large.name], megabytes) for s in STAGES
    ]
    largest = {
        scale.name: max(peaks[stage, scale.name] for stage in STAGES)
        for scale in scales
    }
    sizes = "\n".join(
        f"| {scale.name} | {scale.rows:,} | {file_size(scale.raw_bytes)} |"
        for scale in scales
    )
    time_lines = "\n".join(times)
    memory_lines = "\n".join(memory)
    return f"""\
# Scale measurements

This file is written by `uv run poe bench`, from the raw copy that
`uv run colmed download` saves. Do not edit it by hand.

| Scale | Source rows | Raw copy |
| --- | --- | --- |
{sizes}

{factor} times the rows took {totals[large.name] / totals[small.name]:.1f} times the \
time. The largest peak memory of a stage went from
{megabytes(largest[small.name])} to {megabytes(largest[large.name])}.

## Time

Median of {repeats} {"run" if repeats == 1 else "runs"} per stage.

{head}
{rule}
{time_lines}

## Peak memory

{head}
{rule}
{memory_lines}

## What each stage does

- **clean**: checks each raw copy against the source contract and cleans it,
  as `colmed clean` does.
- **normalize**: splits the clean rows into the seven tables and checks that
  they rebuild every row, as `colmed normalize` does.
- **export**: writes the release in DuckDB, Parquet and CSV, compares the
  snapshot with itself as the previous one, so the comparison runs at full
  cost, and checks the release, as `colmed export --previous` does.
- **search**: searches "{SEARCH_TEXT}" in the release, as `colmed search` does.

## How it was measured

- Date: {datetime.date.today().isoformat()}
- Machine: {platform.system()} {platform.release()}, {platform.machine()}, \
{os.cpu_count()} CPU cores{memory_installed()}
- Software: Python {platform.python_version()}, DuckDB {duckdb.__version__}
- Source: the four CUM datasets as published on {snapshot}.
- {large.name} is the real raw copy {factor} times over. Each copy after the first
  renames every registration, so it adds its own registrations and the tables
  keep their shape. Building it is not counted.
- Downloading is not measured: it depends on the network and on datos.gov.co.
- The source contract stops a run when the rows change by more than 10%. The
  benchmark allows up to {factor} times, which the larger copy needs.
- Each stage at each scale runs in a new Python process. Peak memory is the
  highest figure the operating system recorded for that process, with Python
  and DuckDB included.

## Limits

- The larger copy repeats the same products, so the search finds {factor} times
  the matches and the data compresses as well as the real data. A catalog
  {factor} times larger would have more variety.
- These are a few runs on one machine. Expect the numbers to move between
  runs and between machines. Compare the ratios, not the exact values.
- DuckDB gets no memory limit here, so it may use up to 80% of the machine's
  memory; peak memory depends on the machine as much as on the data.
"""


def duration(seconds: float) -> str:
    return f"{seconds:,.2f} s"


def file_size(size: float) -> str:
    return megabytes(size) if size >= MEGABYTE else f"{size / 1024:.1f} KB"


def megabytes(size: float) -> str:
    return f"{size / MEGABYTE:,.1f} MB"


if __name__ == "__main__":
    raise SystemExit(main())

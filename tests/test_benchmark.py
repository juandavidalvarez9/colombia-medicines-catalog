"""The scale benchmark: it must run on any raw copy and write a complete report.

The tests run it on a raw copy made of the real test rows, through the real
download, and check the shape of the report, never how fast the machine is.
The committed report must come from the real data.
"""

import dataclasses
import importlib.util
import json
import platform
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from colombia_medicines_catalog import download
from colombia_medicines_catalog.clean import clean_copy
from colombia_medicines_catalog.normalize import normalize
from colombia_medicines_catalog.source import DATASETS
from colombia_medicines_catalog.source_contract import load_contract

from .catalog_data import build_clean, source_rows

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "benchmark.py"
COMMITTED_REPORT = ROOT / "docs" / "benchmarks.md"
STAGES = ["clean", "normalize", "export", "search"]
SOURCE_ROWS = 69  # the rows of the test raw copy, in the four datasets
MEGABYTE = 1024 * 1024


def run_benchmark(*args: str, output: Path) -> subprocess.CompletedProcess[str]:
    """Run the script, always writing to `output`.

    Every run names its output, so a test can never overwrite the committed
    report, even when the code under test is broken.
    """
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args, "--output", str(output)],
        capture_output=True,
        text=True,
        check=False,
    )


def load_script() -> ModuleType:
    """Import scripts/benchmark.py, which is not part of the package."""
    spec = importlib.util.spec_from_file_location("benchmark_script", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse_table(markdown: str, heading: str) -> dict[str, dict[str, str]]:
    """The rows of the first table under `heading`, keyed by their first cell."""
    section = re.search(
        rf"^#+ {heading}\n(.*?)(?=^#|\Z)", markdown, re.MULTILINE | re.DOTALL
    )
    assert section, f"no section {heading!r}"
    lines = [line for line in section.group(1).splitlines() if line.startswith("|")]
    header, _separator, *rows = [
        [cell.strip() for cell in line.strip("|").split("|")] for line in lines
    ]
    return {row[0]: dict(zip(header, row, strict=True)) for row in rows}


def number(cell: str, unit: str) -> float:
    return float(cell.removesuffix(f" {unit}").replace(",", ""))


@pytest.fixture(scope="module")
def raw(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("catalog")
    build_clean(base, source_rows())
    return base / "raw"


@pytest.fixture(scope="module")
def output(raw: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("benchmark") / "docs" / "benchmarks.md"
    result = run_benchmark(
        "--raw", str(raw), "--factor", "2", "--repeats", "1", output=path
    )
    assert result.returncode == 0, result.stderr
    return path


@pytest.fixture(scope="module")
def report(output: Path) -> str:
    return output.read_text(encoding="utf-8")


# The report --------------------------------------------------------------------


def raw_bytes(raw: Path) -> int:
    """Pages and metadata of the newest copy of each dataset."""
    total = 0
    for dataset in DATASETS:
        copy = download.latest_copy(raw, dataset.id)
        assert copy is not None
        manifest = json.loads((copy / download.MANIFEST).read_text(encoding="utf-8"))
        total += manifest["metadata"]["bytes"]
        total += sum(page["bytes"] for page in manifest["pages"])
    return total


def test_report_counts_the_source_rows_at_both_scales(raw: Path, report: str) -> None:
    scales = parse_table(report, "Scale measurements")

    assert list(scales) == ["1x", "2x"]
    assert scales["1x"]["Source rows"] == f"{SOURCE_ROWS}"
    assert scales["2x"]["Source rows"] == f"{2 * SOURCE_ROWS}"
    assert scales["1x"]["Raw copy"] == f"{raw_bytes(raw) / 1024:.1f} KB"
    assert number(scales["2x"]["Raw copy"], "KB") > number(
        scales["1x"]["Raw copy"], "KB"
    )


def test_report_times_every_stage_at_both_scales(report: str) -> None:
    times = parse_table(report, "Time")

    assert list(times) == [*STAGES, "total"]
    for stage, row in times.items():
        assert number(row["1x"], "s") > 0, stage
        assert number(row["2x"], "s") > 0, stage
        assert number(row["2x / 1x"], "") > 0, stage
    total = sum(number(times[stage]["1x"], "s") for stage in STAGES)
    assert number(times["total"]["1x"], "s") == pytest.approx(total, abs=0.03)


def test_report_shows_the_peak_memory_of_every_stage(report: str) -> None:
    memory = parse_table(report, "Peak memory")

    assert list(memory) == STAGES
    for stage, row in memory.items():
        one, two = number(row["1x"], "MB"), number(row["2x"], "MB")
        assert one > 0, stage
        assert number(row["2x / 1x"], "") == pytest.approx(two / one, abs=0.06)


def test_report_compares_the_two_scales(report: str) -> None:
    assert re.search(r"2 times the rows took [\d.]+ times the time", report)


def test_report_says_how_it_was_measured(report: str) -> None:
    assert f"Python {platform.python_version()}" in report
    assert "DuckDB" in report
    assert platform.system() in report
    assert "new Python process" in report
    assert "2026-11-16" in report  # the source version measured
    assert "acetaminofen 500" in report


def test_benchmark_leaves_only_the_report(output: Path) -> None:
    assert [path.name for path in output.parent.iterdir()] == ["benchmarks.md"]


# Bad input --------------------------------------------------------------------


@pytest.mark.parametrize(
    "arguments",
    [("--factor", "1"), ("--repeats", "0"), ("--factor", "many")],
    ids=["factor of one", "zero repeats", "factor not a number"],
)
def test_benchmark_rejects_bad_arguments(
    arguments: tuple[str, ...], tmp_path: Path
) -> None:
    report = tmp_path / "benchmarks.md"

    result = run_benchmark(*arguments, output=report)

    assert result.returncode == 2
    assert arguments[0] in result.stderr
    assert not report.exists()


def test_without_a_raw_copy_it_says_what_to_run(tmp_path: Path) -> None:
    report = tmp_path / "benchmarks.md"

    result = run_benchmark("--raw", str(tmp_path / "raw"), output=report)

    assert result.returncode == 1
    assert (
        f"no raw copy of i7cb-raxc in {tmp_path / 'raw'}; "
        "run `uv run colmed download` first"
    ) in result.stderr
    assert not report.exists()


# The larger copy -----------------------------------------------------------------


def relaxed_contract(factor: int) -> object:
    return dataclasses.replace(load_contract(), max_row_change=float(factor))


def test_scaled_copy_holds_factor_times_the_rows(raw: Path, tmp_path: Path) -> None:
    scaled = load_script().scale_copy(raw, tmp_path / "raw", 3)

    contract = dataclasses.replace(load_contract(), max_row_change=3.0)
    for dataset in DATASETS:
        original = download.latest_copy(raw, dataset.id)
        copy = download.latest_copy(scaled, dataset.id)
        assert original is not None and copy is not None
        assert copy.name == original.name  # the same source version
        check = download.check_copy(copy, dataset.id, contract)
        assert check.ok, check.problems
        assert (
            check.rows == 3 * download.check_copy(original, dataset.id, contract).rows
        )


def rows_of(copy: Path) -> list[dict[str, str]]:
    manifest = json.loads((copy / download.MANIFEST).read_text(encoding="utf-8"))
    return [
        row
        for page in manifest["pages"]
        for row in json.loads((copy / page["file"]).read_text(encoding="utf-8"))
    ]


def test_each_copy_has_its_own_registrations(raw: Path, tmp_path: Path) -> None:
    scaled = load_script().scale_copy(raw, tmp_path / "raw", 3)
    original_copy = download.latest_copy(raw, "spzp-dfuc")
    scaled_copy = download.latest_copy(scaled, "spzp-dfuc")
    assert original_copy is not None and scaled_copy is not None
    original = rows_of(original_copy)
    rows = rows_of(scaled_copy)

    # Copy 0 is the original; copies 1 and 2 rename every registration.
    assert rows[: len(original)] == original
    numbers = {row["expediente"] for row in original}
    for k in (1, 2):
        copy = rows[k * len(original) : (k + 1) * len(original)]
        assert {row["expediente"] for row in copy} == {
            f"{k}{value.rjust(15, '0')}" for value in numbers
        }
        # expedientecum follows expediente, even where the two differ.
        assert [row["expedientecum"] for row in copy] == [
            f"{k}{row['expedientecum'].rjust(15, '0')}" for row in original
        ]
        assert [dict(row, expediente="", expedientecum="") for row in copy] == [
            dict(row, expediente="", expedientecum="") for row in original
        ]


def test_scaled_copy_fits_the_table_model(raw: Path, tmp_path: Path) -> None:
    scaled = load_script().scale_copy(raw, tmp_path / "raw", 2)
    contract = dataclasses.replace(
        load_contract(), max_row_change=2.0, small_dataset_rows=10**9
    )
    for dataset in DATASETS:
        copy = download.latest_copy(scaled, dataset.id)
        assert copy is not None
        clean_copy(copy, dataset.id, contract, tmp_path / "clean")

    report = normalize(tmp_path / "clean", tmp_path / "normalized")

    assert report.rows_clean == 2 * SOURCE_ROWS
    assert report.registrations == {
        "i7cb-raxc": 10,
        "vgr4-gemg": 2,
        "vwwf-4ftk": 6,
        "spzp-dfuc": 4,
    }
    assert report.registrations_in_several_datasets == 0


PRINT_PEAK = """\
import importlib.util, sys
spec = importlib.util.spec_from_file_location("benchmark_script", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
print(module.peak_memory_bytes())
"""


def test_peak_memory_leaves_out_the_process_that_started_the_stage() -> None:
    """A stage runs in a new process; the peak of the process that started it
    must not count. On Linux the peak in getrusage survives the start of a new
    program, so a child would report the parent's peak as its own."""
    ballast = b"x" * (400 * MEGABYTE)  # raise this process's peak above 400 MB
    child = subprocess.run(
        [sys.executable, "-c", PRINT_PEAK, str(SCRIPT)],
        capture_output=True,
        text=True,
        check=True,
    )
    del ballast

    assert int(child.stdout) < 300 * MEGABYTE


def test_time_comes_from_the_clock(
    raw: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    benchmark = load_script()
    ticks = iter([10.0, 10.5, 20.0, 22.0])
    monkeypatch.setattr(
        benchmark, "time", SimpleNamespace(perf_counter=lambda: next(ticks))
    )

    result = benchmark.measure("clean", raw, tmp_path, repeats=2, factor=1)

    assert result["seconds"] == [0.5, 2.0]
    assert result["peak_bytes"] > 0


# The committed report ---------------------------------------------------------------


def test_committed_report_measures_the_real_data_at_1x_and_10x() -> None:
    scales = parse_table(
        COMMITTED_REPORT.read_text(encoding="utf-8"), "Scale measurements"
    )
    rows = {
        scale: int(row["Source rows"].replace(",", "")) for scale, row in scales.items()
    }

    assert list(rows) == ["1x", "10x"]
    assert rows["1x"] > 400_000, "the report must come from the real raw copy"
    assert rows["10x"] == 10 * rows["1x"]

"""The full download: every page, kept as sent, resumable, and checked.

The tests run against the fake datos.gov.co in fake_socrata.py. Only the
"Source download" workflow talks to datos.gov.co itself.
"""

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from colombia_medicines_catalog import download as download_module
from colombia_medicines_catalog import source
from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.source import SourceError, TemporaryError

from .fake_socrata import (
    DATASET,
    PAGE_ROWS,
    ROWS,
    FakeSocrata,
    Fault,
    Run,
    all_rows,
    make_rows,
    page_files,
    run,
    serve,
)


@pytest.fixture
def socrata() -> Iterator[FakeSocrata]:
    with serve() as fake:
        yield fake


# The happy path ------------------------------------------------------------


def test_download_keeps_every_page_as_sent_and_rows_add_up_to_the_count(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    report = run(socrata, tmp_path)

    folder = tmp_path / DATASET.id / "1794831203"
    assert report.folder == folder
    assert report.version == 1794831203
    assert (report.rows, report.pages, report.reused_pages) == (23, 5, 0)
    assert page_files(folder) == [f"page-{n:05d}.json" for n in range(5)]
    for n in range(5):
        sent = socrata.page_bytes(n * PAGE_ROWS)
        assert (folder / f"page-{n:05d}.json").read_bytes() == sent
    assert all_rows(folder) == ROWS
    metadata = (folder / "metadata.json").read_bytes()
    assert metadata == socrata.metadata_bytes(DATASET.id, 1794831203)

    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["metadata"] == {
        "file": "metadata.json",
        "bytes": len(metadata),
        "sha256": hashlib.sha256(metadata).hexdigest(),
    }
    assert manifest["dataset"] == DATASET.id
    assert manifest["status"] == "vigentes"
    assert manifest["version"] == 1794831203
    assert manifest["updated_at"] == "2026-11-16T12:13:23Z"
    assert manifest["rows"] == 23
    assert sum(page["rows"] for page in manifest["pages"]) == 23
    for page in manifest["pages"]:
        body = (folder / page["file"]).read_bytes()
        assert page["bytes"] == len(body)
        assert page["sha256"] == hashlib.sha256(body).hexdigest()


def test_pages_follow_the_row_id_order_without_gaps_or_overlaps(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    run(socrata, tmp_path)

    pages = [query for kind, _, query, _ in socrata.requests if kind == "page"]
    assert [page["$offset"] for page in pages] == ["0", "5", "10", "15", "20"]
    assert all(page["$limit"] == "5" for page in pages)
    assert all(page["$order"] == ":id" for page in pages)


def test_token_goes_in_the_header_of_every_request(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    run(socrata, tmp_path, token="secret-token")

    assert socrata.requests
    for _, _, query, headers in socrata.requests:
        assert headers.get("X-App-Token") == "secret-token"
        assert "secret-token" not in json.dumps(query)


def test_empty_dataset_downloads_as_zero_pages(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.rows = []

    report = run(socrata, tmp_path)

    assert (report.rows, report.pages) == (0, 0)
    manifest = json.loads((report.folder / "manifest.json").read_text())
    assert manifest["rows"] == 0
    assert manifest["pages"] == []


# Failures that are retried -------------------------------------------------


def test_server_errors_are_retried_with_growing_waits(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.faults[("page", 10)] = [Fault(500), Fault(502), Fault(503), Fault(504)]
    record = Run()

    report = run(socrata, tmp_path, record)

    assert record.sleeps == [1, 2, 4, 8]
    assert socrata.requested("page").count(10) == 5
    assert all_rows(report.folder) == ROWS
    assert any("HTTP 500" in line and "retrying in 1 s" in line for line in record.log)


def test_rate_limit_waits_as_long_as_the_server_asks(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.faults[("count", None)] = [Fault(429, retry_after="7")]
    record = Run()

    run(socrata, tmp_path, record)

    assert record.sleeps == [7]


def test_rate_limit_wait_has_a_ceiling(socrata: FakeSocrata, tmp_path: Path) -> None:
    socrata.faults[("metadata", None)] = [Fault(429, retry_after="86400")]
    record = Run()

    run(socrata, tmp_path, record)

    assert record.sleeps == [download_module.MAX_WAIT_SECONDS]


def test_retry_after_that_is_not_seconds_falls_back_to_growing_waits(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.faults[("page", 0)] = [
        Fault(429, retry_after="Wed, 21 Oct 2026 07:28:00 GMT"),
        Fault(429, retry_after="-3"),
    ]
    record = Run()

    run(socrata, tmp_path, record)

    assert record.sleeps == [1, 2]


def test_cut_connection_is_retried(socrata: FakeSocrata, tmp_path: Path) -> None:
    socrata.faults[("page", 5)] = [Fault(cut=True)]
    record = Run()

    report = run(socrata, tmp_path, record)

    assert record.sleeps == [1]
    assert all_rows(report.folder) == ROWS


def test_slow_answer_is_retried(socrata: FakeSocrata, tmp_path: Path) -> None:
    socrata.faults[("page", 20)] = [Fault(delay=1.0)]
    record = Run()

    report = run(socrata, tmp_path, record, timeout=0.2)

    assert record.sleeps == [1]
    assert all_rows(report.folder) == ROWS


def test_fetch_reports_a_cut_connection_as_temporary(socrata: FakeSocrata) -> None:
    socrata.faults[("page", 0)] = [Fault(cut=True)]
    url = f"{socrata.url}/resource/{DATASET.id}.json?$limit=5&$offset=0"

    with pytest.raises(TemporaryError, match="connection was cut"):
        source.fetch_bytes(url)


# Failures that stop the download -------------------------------------------


def test_client_error_is_not_retried(socrata: FakeSocrata, tmp_path: Path) -> None:
    socrata.faults[("page", 0)] = [Fault(404)]
    record = Run()

    with pytest.raises(SourceError, match="HTTP 404"):
        run(socrata, tmp_path, record)

    assert record.sleeps == []
    assert socrata.requested("page") == [0]


def test_gives_up_after_the_last_attempt_and_keeps_finished_pages(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.faults[("page", 10)] = [Fault(503)] * 5
    record = Run()

    with pytest.raises(SourceError, match=r"HTTP 503.*gave up after 5 attempts"):
        run(socrata, tmp_path, record)

    folder = tmp_path / DATASET.id / "1794831203"
    assert record.sleeps == [1, 2, 4, 8]
    assert page_files(folder) == ["page-00000.json", "page-00001.json"]
    assert not (folder / "manifest.json").exists()
    assert not list(folder.glob("*.partial"))


def test_second_run_resumes_where_the_first_stopped(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.faults[("page", 10)] = [Fault(503)] * 5
    with pytest.raises(SourceError):
        run(socrata, tmp_path)
    socrata.requests.clear()

    report = run(socrata, tmp_path)

    assert socrata.requested("page") == [10, 15, 20]
    assert (report.rows, report.pages, report.reused_pages) == (23, 5, 2)
    assert all_rows(report.folder) == ROWS
    assert (report.folder / "manifest.json").exists()


def test_page_left_half_written_by_a_crash_is_downloaded_again(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    folder = tmp_path / DATASET.id / "1794831203"
    folder.mkdir(parents=True)
    (folder / "page-00000.json.partial").write_bytes(b'[{"expedientecum": "10')

    report = run(socrata, tmp_path)

    assert socrata.requested("page") == [0, 5, 10, 15, 20]
    assert not list(folder.glob("*.partial"))
    assert all_rows(report.folder) == ROWS


def test_failure_while_writing_a_page_leaves_no_half_page(
    socrata: FakeSocrata, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_bytes = Path.write_bytes

    def disk_fills_up_on_page_2(path: Path, data: bytes) -> int:
        if path.name.startswith("page-00002"):
            write_bytes(path, data[: len(data) // 2])
            raise OSError(28, "No space left on device")
        return write_bytes(path, data)

    monkeypatch.setattr(Path, "write_bytes", disk_fills_up_on_page_2)
    with pytest.raises(OSError, match="No space left"):
        run(socrata, tmp_path)
    monkeypatch.undo()

    report = run(socrata, tmp_path)

    assert all_rows(report.folder) == ROWS


def test_pages_saved_with_another_page_size_are_refused(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.faults[("page", 10)] = [Fault(404)]
    with pytest.raises(SourceError):
        run(socrata, tmp_path)

    with pytest.raises(SourceError, match=r"page-00000\.json has 5 rows, expected 4"):
        run(socrata, tmp_path, page_rows=4)


def test_finished_copy_is_not_downloaded_again(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    run(socrata, tmp_path)
    socrata.requests.clear()

    report = run(socrata, tmp_path)

    assert socrata.requested("page") == []
    assert socrata.requested("count") == []
    assert (report.rows, report.pages, report.reused_pages) == (23, 5, 5)


def test_finished_copy_that_was_changed_is_refused_and_left_alone(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    report = run(socrata, tmp_path)
    edited = report.folder / "page-00001.json"
    edited.write_bytes(b"[]")

    with pytest.raises(SourceError, match=r"page-00001\.json .*manifest\.json"):
        run(socrata, tmp_path)

    assert edited.read_bytes() == b"[]"


def test_finished_copy_with_edited_metadata_is_refused(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    report = run(socrata, tmp_path)
    (report.folder / "metadata.json").write_bytes(b"{}")

    with pytest.raises(SourceError, match=r"metadata\.json no longer matches"):
        run(socrata, tmp_path)


def test_finished_copy_made_before_metadata_was_saved_is_refused(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    report = run(socrata, tmp_path)
    manifest_path = report.folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["metadata"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(SourceError, match="made before the metadata was saved"):
        run(socrata, tmp_path)


def test_finished_copy_with_a_missing_page_is_refused(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    report = run(socrata, tmp_path)
    (report.folder / "page-00003.json").unlink()

    with pytest.raises(SourceError, match=r"page-00003\.json is missing"):
        run(socrata, tmp_path)


def test_source_that_changes_during_the_download_is_discarded(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.versions = [1794831203, 1797423203]

    with pytest.raises(SourceError, match="changed during the download"):
        run(socrata, tmp_path)

    assert not (tmp_path / DATASET.id / "1794831203").exists()

    report = run(socrata, tmp_path)
    assert report.folder == tmp_path / DATASET.id / "1797423203"
    assert all_rows(report.folder) == ROWS


def test_new_source_version_goes_to_a_new_folder_and_keeps_the_old_one(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    old = run(socrata, tmp_path)
    socrata.versions = [1797423203]
    socrata.rows = make_rows(12)
    socrata.requests.clear()

    new = run(socrata, tmp_path)

    assert new.folder != old.folder
    assert (new.rows, new.pages) == (12, 3)
    assert all_rows(old.folder) == ROWS
    assert run(socrata, tmp_path).reused_pages == 3  # the new copy checks out
    socrata.versions = [1794831203]
    assert run(socrata, tmp_path).reused_pages == 5  # and so does the old one


def test_page_with_fewer_rows_than_the_count_predicts_is_refused(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.count = 24  # one row more than the pages hold

    with pytest.raises(SourceError, match=r"page-00004\.json has 3 rows, expected 4"):
        run(socrata, tmp_path)

    folder = tmp_path / DATASET.id / "1794831203"
    assert not (folder / "page-00004.json").exists()
    assert not (folder / "manifest.json").exists()


def test_page_with_more_rows_than_the_count_predicts_is_refused(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.count = 21  # the last page should hold 1 row but holds 3

    with pytest.raises(SourceError, match=r"page-00004\.json has 3 rows, expected 1"):
        run(socrata, tmp_path)


def test_metadata_for_another_dataset_is_refused(
    socrata: FakeSocrata, tmp_path: Path
) -> None:
    socrata.metadata_id = "zzzz-9999"

    with pytest.raises(SourceError, match="'zzzz-9999'"):
        run(socrata, tmp_path)


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (b"<html>busy</html>", "did not return valid JSON"),
        (b"[]", "is not a JSON object"),
        (b'{"id": "abcd-1234"}', "has no rowsUpdatedAt"),
        (b'{"id": "abcd-1234", "rowsUpdatedAt": "1794831203"}', "has no rowsUpdatedAt"),
        (b'{"id": "abcd-1234", "rowsUpdatedAt": true}', "has no rowsUpdatedAt"),
    ],
)
def test_metadata_without_a_usable_version_is_refused(
    socrata: FakeSocrata, tmp_path: Path, body: bytes, problem: str
) -> None:
    socrata.metadata_body = body

    with pytest.raises(SourceError, match=problem):
        run(socrata, tmp_path)

    assert not (tmp_path / DATASET.id).exists()


@pytest.mark.parametrize(
    "body",
    [
        b"<html>busy</html>",
        b'{"count": "23"}',
        b"[]",
        b'[{"count": "many"}]',
        b'[{"total": 23}]',
    ],
)
def test_count_with_an_unexpected_shape_is_refused(
    socrata: FakeSocrata, tmp_path: Path, body: bytes
) -> None:
    socrata.count_body = body

    with pytest.raises(SourceError, match="row count"):
        run(socrata, tmp_path)


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (b'{"rows": []}', "is not a list of rows"),
        (b"[1, 2, 3, 4, 5]", "is not a list of rows"),
        # A JSON string as long as the page: only the shape check stops it.
        (b'"abcde"', "is not a list of rows"),
        (b"not json", "is not valid JSON"),
    ],
)
def test_page_that_is_not_a_list_of_rows_is_refused(
    socrata: FakeSocrata, tmp_path: Path, body: bytes, problem: str
) -> None:
    socrata.page_body = body

    with pytest.raises(SourceError, match=rf"page-00000\.json {problem}"):
        run(socrata, tmp_path)

    assert not list((tmp_path / DATASET.id).rglob("page-*"))


# The command ---------------------------------------------------------------


@pytest.fixture
def cli(socrata: FakeSocrata, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSocrata]:
    """Point the command at the fake server, with small pages and no token."""
    monkeypatch.setattr(source, "BASE_URL", socrata.url)
    monkeypatch.setattr(download_module, "PAGE_ROWS", PAGE_ROWS)
    monkeypatch.delenv("SOCRATA_APP_TOKEN", raising=False)
    yield socrata


def test_cli_download_saves_every_dataset_and_exits_0(
    cli: FakeSocrata, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["download", "--dest", str(tmp_path)]) == 0

    out = capsys.readouterr().out.splitlines()
    assert out[0] == "No app token: requests share the anonymous limit."
    assert "i7cb-raxc  page 1 of 5  5 rows" in out
    assert [line for line in out if "downloaded," in line] == [
        f"{dataset.id}  {dataset.status}  version of 2026-11-16  23 rows in 5 pages"
        f" (5 downloaded, 0 reused)  {tmp_path / dataset.id / '1794831203'}"
        for dataset in source.DATASETS
    ]
    assert out[-1] == "All 4 datasets downloaded."


def test_cli_download_rerun_reuses_what_is_there(
    cli: FakeSocrata, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["download", "--dest", str(tmp_path)])
    capsys.readouterr()

    assert main(["download", "--dest", str(tmp_path)]) == 0

    out = capsys.readouterr().out
    assert out.count("(0 downloaded, 5 reused)") == 4
    assert cli.requested("page") == [0, 5, 10, 15, 20] * 4


def test_cli_download_failure_exits_1_and_says_how_to_resume(
    cli: FakeSocrata, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.faults[("page", 10)] = [Fault(404)]  # the first dataset hits it

    assert main(["download", "--dest", str(tmp_path)]) == 1

    out = capsys.readouterr().out.splitlines()
    assert "i7cb-raxc  vigentes  PROBLEM" in out
    assert any(line.startswith("  - ") and "HTTP 404" in line for line in out)
    assert sum("(5 downloaded, 0 reused)" in line for line in out) == 3
    assert out[-1] == (
        "1 of 4 datasets could not be downloaded. Run the same command again to resume."
    )


def test_cli_download_sends_the_token_without_printing_it(
    cli: FakeSocrata,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("SOCRATA_APP_TOKEN", "secret-token")

    main(["download", "--dest", str(tmp_path)])

    out = capsys.readouterr().out
    assert out.startswith("Using the app token in SOCRATA_APP_TOKEN.")
    assert "secret-token" not in out
    assert all(
        headers.get("X-App-Token") == "secret-token"
        for _, _, _, headers in cli.requests
    )


def test_cli_download_writes_to_data_raw_by_default(
    cli: FakeSocrata,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    main(["download"])

    assert (tmp_path / "data" / "raw" / "i7cb-raxc" / "1794831203").is_dir()

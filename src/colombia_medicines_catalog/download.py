"""Download a full copy of each CUM dataset, kept exactly as it was sent.

A dataset is read in pages of `PAGE_ROWS` rows, ordered by the row id that
Socrata keeps (`$order=:id`), so pages neither overlap nor skip rows. Each
page is saved as datos.gov.co sent it, as a JSON list of rows. A field the
source leaves empty is missing from its row, which CSV could not show.

The copy of each version of a dataset gets its own folder:

    <dest>/<dataset id>/<rowsUpdatedAt>/metadata.json
                                        page-00000.json
                                        page-00001.json
                                        ...
                                        manifest.json

`rowsUpdatedAt` is the time, in seconds since 1970 (UTC), when INVIMA last
replaced the rows. `metadata.json` is the dataset's metadata as it was sent
at the start of the download: its columns and their declared types, so the
copy can be checked against the source contract without the network. The
manifest is written last, once every page is saved and checked, with the
size and SHA-256 of the metadata and of each page. After that the folder is
never written again: a later run checks the files against the manifest.

A run that stops halfway keeps the pages it finished, and the next run starts
from the first missing page. A page is written to a `.partial` file and then
renamed, so a page file that exists is complete. A `.partial` file left by a
crash belongs to a page that does not exist yet, so the next run writes over it.

The checks that make the copy trustworthy:

- each page must hold exactly the rows that the row count predicts;
- the version must be the same at the end as at the start. If INVIMA replaced
  the rows during the download, the copy mixes two versions, so it is deleted
  and the run fails, asking to run it again.
"""

import datetime
import hashlib
import json
import math
import shutil
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from colombia_medicines_catalog import source
from colombia_medicines_catalog.source import Dataset, SourceError, TemporaryError
from colombia_medicines_catalog.source_contract import SourceContract

PAGE_ROWS = 10_000
ATTEMPTS = 5
TIMEOUT_SECONDS = 120.0
MAX_WAIT_SECONDS = 300.0
DEFAULT_DEST = Path("data", "raw")
MANIFEST = "manifest.json"
METADATA = "metadata.json"


@dataclass(frozen=True)
class DownloadReport:
    """What a download left on disk for one dataset."""

    dataset: Dataset
    folder: Path
    version: int
    rows: int
    pages: int
    reused_pages: int

    @property
    def updated_at(self) -> datetime.datetime:
        return datetime.datetime.fromtimestamp(self.version, datetime.UTC)


def download(
    dataset: Dataset,
    dest: Path,
    *,
    base_url: str | None = None,
    token: str | None = None,
    page_rows: int | None = None,
    timeout: float = TIMEOUT_SECONDS,
    attempts: int = ATTEMPTS,
    sleep: Callable[[float], None] | None = None,
    log: Callable[[str], None] = lambda line: None,
) -> DownloadReport:
    """Download `dataset` into `dest`, or finish a download that stopped.

    Raises `SourceError` when the dataset cannot be downloaded or the copy
    does not check out. The pages finished before the error are kept.
    """
    client = _Client(
        base=base_url or source.BASE_URL,
        token=token,
        timeout=timeout,
        attempts=attempts,
        sleep=sleep or time.sleep,
        log=log,
    )
    size = page_rows or PAGE_ROWS

    version, metadata = _metadata(client, dataset)
    folder = dest / dataset.id / str(version)
    if (folder / MANIFEST).exists():
        manifest = read_copy(folder)
        pages = len(manifest["pages"])
        return DownloadReport(dataset, folder, version, manifest["rows"], pages, pages)

    rows = _row_count(client, dataset)
    pages = math.ceil(rows / size)
    folder.mkdir(parents=True, exist_ok=True)
    _write(folder / METADATA, metadata)

    saved = []
    reused = 0
    for number in range(pages):
        expected = min(size, rows - number * size)
        path = folder / f"page-{number:05d}.json"
        if path.exists():
            body = path.read_bytes()
            _check_page(path, body, expected)
            reused += 1
            log(f"{dataset.id}  page {number + 1} of {pages}  already downloaded")
        else:
            query = urlencode(
                {"$limit": size, "$offset": number * size, "$order": ":id"}
            )
            body = client.get(f"/resource/{dataset.id}.json?{query}")
            _check_page(path, body, expected)
            _write(path, body)
            log(f"{dataset.id}  page {number + 1} of {pages}  {expected} rows")
        saved.append({**_entry(path.name, body), "rows": expected})

    final, _ = _metadata(client, dataset)
    if final != version:
        shutil.rmtree(folder)
        raise SourceError(
            f"{dataset.id} changed during the download (version {version}, "
            f"now {final}). The partial copy was deleted; run the download again."
        )

    manifest = {
        "dataset": dataset.id,
        "status": dataset.status,
        "source": f"{client.base}/resource/{dataset.id}.json",
        "license": "CC BY-SA 4.0, INVIMA",
        "version": version,
        "updated_at": _iso(version),
        "rows": rows,
        "page_rows": size,
        "metadata": _entry(METADATA, metadata),
        "pages": saved,
    }
    _write(folder / MANIFEST, json.dumps(manifest, indent=2).encode() + b"\n")
    return DownloadReport(dataset, folder, version, rows, pages, reused)


@dataclass(frozen=True)
class _Client:
    """Requests to datos.gov.co, repeated when a failure may pass."""

    base: str
    token: str | None
    timeout: float
    attempts: int
    sleep: Callable[[float], None]
    log: Callable[[str], None]

    def get(self, path: str) -> bytes:
        url = f"{self.base}{path}"
        attempt = 1
        while True:
            try:
                return source.fetch_bytes(url, self.token, self.timeout)
            except TemporaryError as error:
                if attempt >= self.attempts:
                    raise SourceError(
                        f"{error} (gave up after {self.attempts} attempts)"
                    ) from None
                wait = error.retry_after
                if wait is None:
                    wait = 2.0 ** (attempt - 1)
                wait = min(wait, MAX_WAIT_SECONDS)
                self.log(f"  {error}; retrying in {wait:g} s")
                self.sleep(wait)
                attempt += 1


def read_copy(folder: Path) -> dict[str, Any]:
    """Return the manifest of a finished copy, once its files check out.

    Raises `SourceError` when a file is missing or no longer matches the
    manifest: the raw copy must not be edited.
    """
    manifest: dict[str, Any] = json.loads(
        (folder / MANIFEST).read_text(encoding="utf-8")
    )
    if "metadata" not in manifest:
        raise SourceError(
            f"the copy in {folder} was made before the metadata was saved. "
            "Delete the folder and download it again."
        )
    for entry in [manifest["metadata"], *manifest["pages"]]:
        path = folder / entry["file"]
        if not path.exists():
            raise SourceError(f"{path.name} is missing from {folder}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise SourceError(
                f"{path.name} no longer matches {MANIFEST} in {folder}. "
                "The raw copy must not be edited."
            )
    return manifest


def latest_copy(dest: Path, dataset_id: str) -> Path | None:
    """The folder of the newest finished copy of a dataset, if there is one."""
    folders = [
        folder
        for folder in (dest / dataset_id).glob("*")
        if folder.name.isdigit() and (folder / MANIFEST).is_file()
    ]
    return max(folders, key=lambda folder: int(folder.name), default=None)


@dataclass(frozen=True)
class CopyCheck:
    """What checking a finished copy against the source contract found."""

    folder: Path
    version: int
    rows: int
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def updated_at(self) -> datetime.datetime:
        return datetime.datetime.fromtimestamp(self.version, datetime.UTC)


def check_copy(folder: Path, dataset_id: str, contract: SourceContract) -> CopyCheck:
    """Check a finished copy against the source contract, without the network."""
    version = int(folder.name)
    try:
        manifest = read_copy(folder)
    except SourceError as error:
        return CopyCheck(folder, version, 0, (str(error),))
    metadata = json.loads((folder / METADATA).read_bytes())
    # The pages are counted as they are read: the manifest itself has no
    # checksum, so its row count is checked against the rows that are there.
    counted = 0

    def rows() -> Iterator[dict[str, object]]:
        nonlocal counted
        for page in manifest["pages"]:
            for row in json.loads((folder / page["file"]).read_bytes()):
                counted += 1
                yield row

    problems = contract.column_problems(dataset_id, metadata)
    problems += contract.field_problems(dataset_id, rows())
    if counted != manifest["rows"]:
        problems.append(
            f"the pages hold {counted} rows, but {MANIFEST} says {manifest['rows']}"
        )
    problems += contract.row_problems(dataset_id, manifest["rows"])
    return CopyCheck(folder, version, manifest["rows"], tuple(problems))


def _metadata(client: _Client, dataset: Dataset) -> tuple[int, bytes]:
    """The version of a dataset and its metadata, exactly as it was sent."""
    body = client.get(f"/api/views/{dataset.id}.json")
    try:
        metadata = json.loads(body)
    except ValueError:
        raise SourceError(
            f"{client.base}/api/views/{dataset.id}.json did not return valid JSON"
        ) from None
    if not isinstance(metadata, dict):
        raise SourceError(f"the metadata of {dataset.id} is not a JSON object")
    if metadata.get("id") != dataset.id:
        raise SourceError(
            f"asked for the metadata of {dataset.id!r}, "
            f"got the metadata of {metadata.get('id')!r}"
        )
    version = metadata.get("rowsUpdatedAt")
    if not isinstance(version, int) or isinstance(version, bool):
        raise SourceError(f"the metadata of {dataset.id} has no rowsUpdatedAt")
    return version, body


def _row_count(client: _Client, dataset: Dataset) -> int:
    query = urlencode({"$select": "count(*)"})
    body = client.get(f"/resource/{dataset.id}.json?{query}")
    try:
        answer = json.loads(body)
    except ValueError:
        answer = body.decode("utf-8", "replace")
    # datos.gov.co answers [{"count": "156281"}]: one row, the number as text.
    count = None
    if isinstance(answer, list) and len(answer) == 1 and isinstance(answer[0], dict):
        count = answer[0].get("count")
    if not isinstance(count, str) or not count.isdigit():
        raise SourceError(f"the row count of {dataset.id} came back as {answer!r}")
    return int(count)


def _check_page(path: Path, body: bytes, expected: int) -> None:
    try:
        rows = json.loads(body)
    except ValueError:
        raise SourceError(f"{path.name} is not valid JSON") from None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise SourceError(f"{path.name} is not a list of rows")
    if len(rows) != expected:
        raise SourceError(
            f"{path.name} has {len(rows)} rows, expected {expected}. "
            "The source may have changed during the download."
        )


def _entry(name: str, body: bytes) -> dict[str, Any]:
    return {
        "file": name,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }


def _write(path: Path, body: bytes) -> None:
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(body)
    partial.replace(path)


def _iso(version: int) -> str:
    moment = datetime.datetime.fromtimestamp(version, datetime.UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

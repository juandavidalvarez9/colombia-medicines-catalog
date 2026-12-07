"""Download a full copy of each CUM dataset, kept exactly as it was sent.

A dataset is read in pages of `PAGE_ROWS` rows, ordered by the row id that
Socrata keeps (`$order=:id`), so pages neither overlap nor skip rows. Each
page is saved as datos.gov.co sent it, as a JSON list of rows. A field the
source leaves empty is missing from its row, which CSV could not show.

The copy of each version of a dataset gets its own folder:

    <dest>/<dataset id>/<rowsUpdatedAt>/page-00000.json
                                        page-00001.json
                                        ...
                                        manifest.json

`rowsUpdatedAt` is the time, in seconds since 1970 (UTC), when INVIMA last
replaced the rows. The manifest is written last, once every page is saved and
checked, with the size and SHA-256 of each page. After that the folder is
never written again: a later run checks the pages against the manifest.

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
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

from colombia_medicines_catalog import source
from colombia_medicines_catalog.source import Dataset, SourceError, TemporaryError

PAGE_ROWS = 10_000
ATTEMPTS = 5
TIMEOUT_SECONDS = 120.0
MAX_WAIT_SECONDS = 300.0
DEFAULT_DEST = Path("data", "raw")
MANIFEST = "manifest.json"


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

    version = _version(client, dataset)
    folder = dest / dataset.id / str(version)
    if (folder / MANIFEST).exists():
        return _check_finished_copy(dataset, folder, version)

    rows = _row_count(client, dataset)
    pages = math.ceil(rows / size)
    folder.mkdir(parents=True, exist_ok=True)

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
        saved.append(
            {
                "file": path.name,
                "rows": expected,
                "bytes": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
            }
        )

    final = _version(client, dataset)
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

    def get_json(self, path: str) -> object:
        body = self.get(path)
        try:
            return json.loads(body)
        except ValueError:
            raise SourceError(f"{self.base}{path} did not return valid JSON") from None


def _version(client: _Client, dataset: Dataset) -> int:
    metadata = client.get_json(f"/api/views/{dataset.id}.json")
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
    return version


def _row_count(client: _Client, dataset: Dataset) -> int:
    query = urlencode({"$select": "count(*)"})
    answer = client.get_json(f"/resource/{dataset.id}.json?{query}")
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
    if not isinstance(rows, list):
        raise SourceError(f"{path.name} is not a list of rows")
    if len(rows) != expected:
        raise SourceError(
            f"{path.name} has {len(rows)} rows, expected {expected}. "
            "The source may have changed during the download."
        )


def _check_finished_copy(
    dataset: Dataset, folder: Path, version: int
) -> DownloadReport:
    manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    for page in manifest["pages"]:
        path = folder / page["file"]
        if not path.exists():
            raise SourceError(f"{path.name} is missing from {folder}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != page["sha256"]:
            raise SourceError(
                f"{path.name} no longer matches {MANIFEST} in {folder}. "
                "The raw copy must not be edited."
            )
    pages = len(manifest["pages"])
    return DownloadReport(dataset, folder, version, manifest["rows"], pages, pages)


def _write(path: Path, body: bytes) -> None:
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(body)
    partial.replace(path)


def _iso(version: int) -> str:
    moment = datetime.datetime.fromtimestamp(version, datetime.UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

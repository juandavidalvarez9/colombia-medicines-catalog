"""The four CUM datasets that INVIMA publishes on datos.gov.co.

`check_source` makes a quick check that every dataset can be read: it asks
for its metadata and for a first page of five rows, and reports what looks
wrong, including any column that breaks the source contract. It downloads
nothing else: the full download is in `download`.

The data is published under Creative Commons Attribution-ShareAlike 4.0 by
INVIMA (Instituto Nacional de Vigilancia de Medicamentos y Alimentos).
"""

import datetime
import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import urlencode

from colombia_medicines_catalog import __version__, source_contract
from colombia_medicines_catalog.source_contract import SourceContract

BASE_URL = "https://www.datos.gov.co"
SAMPLE_ROWS = 5
TIMEOUT_SECONDS = 30.0
# Together they identify one commercial presentation of a medicine.
KEY_COLUMNS = ("expedientecum", "consecutivocum")
# Answers worth asking again for: rate limit and server-side failures.
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True)
class Dataset:
    """One CUM dataset: its id on datos.gov.co and the registrations it holds."""

    id: str
    status: str


DATASETS = (
    Dataset("i7cb-raxc", "vigentes"),
    Dataset("vgr4-gemg", "en_tramite_renovacion"),
    Dataset("vwwf-4ftk", "vencidos"),
    Dataset("spzp-dfuc", "otros_estados"),
)


class SourceError(Exception):
    """A request to datos.gov.co failed. The message names the URL."""


class TemporaryError(SourceError):
    """A failure that may pass if the same request is made again.

    `retry_after` is how many seconds the server asked to wait, if it said.
    """

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class DatasetCheck:
    """What the check found for one dataset."""

    dataset: Dataset
    name: str = ""
    version: int | None = None
    updated_on: datetime.date | None = None
    license: str = ""
    columns: int = 0
    sample_rows: int = 0
    problems: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.problems


def check_source(
    base_url: str | None = None,
    token: str | None = None,
    timeout: float = TIMEOUT_SECONDS,
    datasets: Sequence[Dataset] = DATASETS,
    contract: SourceContract | None = None,
) -> list[DatasetCheck]:
    """Check every dataset and return one result per dataset, in order.

    A failed request is reported as a problem of its dataset, so one dataset
    that cannot be read does not hide the state of the others.
    """
    base = base_url or BASE_URL
    rules = contract or source_contract.load_contract()
    checks = []
    for dataset in datasets:
        try:
            checks.append(_check_dataset(dataset, base, token, timeout, rules))
        except SourceError as error:
            checks.append(DatasetCheck(dataset=dataset, problems=(str(error),)))
    return checks


def snapshot_name(versions: Iterable[int]) -> str:
    """Name a snapshot after the day of its newest source version, YYYY-MM-DD."""
    newest = max(versions)
    return datetime.datetime.fromtimestamp(newest, datetime.UTC).date().isoformat()


def snapshot_of(checks: Sequence[DatasetCheck]) -> str:
    """The snapshot that a download of the checked datasets would make.

    The release workflow uses it to see, before it downloads anything,
    whether that snapshot is already published.
    """
    versions = [check.version for check in checks]
    known = [version for version in versions if version is not None]
    if not known or len(known) != len(versions):
        raise SourceError("every dataset needs a version to name the snapshot")
    return snapshot_name(known)


def fetch_json(
    url: str, token: str | None = None, timeout: float = TIMEOUT_SECONDS
) -> object:
    """Return the JSON at `url`. The app token, if any, goes in a header."""
    body = fetch_bytes(url, token, timeout)
    try:
        return json.loads(body)
    except ValueError:
        raise SourceError(f"{url} did not return valid JSON") from None


def fetch_bytes(
    url: str, token: str | None = None, timeout: float = TIMEOUT_SECONDS
) -> bytes:
    """Return the body at `url`, exactly as the server sent it.

    Raises `TemporaryError` for failures that may pass if the request is
    repeated, and `SourceError` for the rest.
    """
    headers = {"Accept": "application/json", "User-Agent": f"colmed/{__version__}"}
    if token:
        headers["X-App-Token"] = token
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body: bytes = response.read()
            return body
    except urllib.error.HTTPError as error:
        error.close()  # the error carries the open response
        message = f"{url} answered HTTP {error.code}"
        if error.code in RETRY_STATUSES:
            retry_after = _seconds(error.headers.get("Retry-After"))
            raise TemporaryError(message, retry_after) from None
        raise SourceError(message) from None
    except http.client.HTTPException as error:
        raise TemporaryError(f"the connection was cut while reading {url}") from error
    except (urllib.error.URLError, OSError) as error:
        reason = getattr(error, "reason", error)
        raise TemporaryError(f"could not reach {url}: {reason}") from None


def _seconds(retry_after: str | None) -> float | None:
    """Read a Retry-After header given in seconds. Dates are ignored."""
    try:
        seconds = float(retry_after or "")
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _check_dataset(
    dataset: Dataset,
    base: str,
    token: str | None,
    timeout: float,
    contract: SourceContract,
) -> DatasetCheck:
    metadata_url = f"{base}/api/views/{dataset.id}.json"
    metadata = fetch_json(metadata_url, token, timeout)
    if not isinstance(metadata, dict) or not isinstance(metadata.get("columns"), list):
        raise SourceError(
            f"{metadata_url} returned something other than dataset metadata"
        )

    query = urlencode({"$limit": SAMPLE_ROWS, "$order": ":id"})
    page_url = f"{base}/resource/{dataset.id}.json?{query}"
    rows = fetch_json(page_url, token, timeout)
    if not isinstance(rows, list):
        raise SourceError(f"{page_url} returned something other than a list of rows")

    problems = []
    if metadata.get("id") != dataset.id:
        problems.append(f"the metadata describes {metadata.get('id')!r}")
    problems += contract.column_problems(dataset.id, metadata)
    if not rows:
        problems.append("the first page has no rows")
    else:
        problems += [
            f"rows have no {name!r} field"
            for name in KEY_COLUMNS
            if not all(isinstance(row, dict) and name in row for row in rows)
        ]

    updated = metadata.get("rowsUpdatedAt")
    version = updated if type(updated) is int else None
    if version is None:
        problems.append("the metadata has no rowsUpdatedAt")
    return DatasetCheck(
        dataset=dataset,
        name=str(metadata.get("name", "")),
        version=version,
        updated_on=(
            datetime.datetime.fromtimestamp(version, datetime.UTC).date()
            if version is not None
            else None
        ),
        license=str(metadata.get("licenseId", "")),
        columns=len(metadata["columns"]),
        sample_rows=len(rows),
        problems=tuple(problems),
    )

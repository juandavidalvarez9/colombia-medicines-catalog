"""Download the newest published release, for a search on a machine with none.

`colmed search` with no release of its own searches the newest data release
published on GitHub. Only the files a search needs are downloaded, about
7.5 MB, and each is checked against the release's SHA256SUMS before it is
kept in a cache folder. A later search checks the copy again and uses it; it
downloads only when a newer snapshot is published. When GitHub cannot be
reached, the newest copy in the cache is used.
"""

import hashlib
import json
import os
import shutil
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from colombia_medicines_catalog import __version__, export, search

NAME = "colombia-medicines-catalog"
API_URL = (
    "https://api.github.com/repos/juandavidalvarez9/colombia-medicines-catalog"
    "/releases?per_page=100"
)
CACHE_ENV = "COLMED_CACHE"
FILES = (
    *(f"{table}.parquet" for table in search.NEEDED),
    export.MANIFEST,
    export.CHECKSUMS,
)
TAG_PREFIX = "data-"
TIMEOUT_SECONDS = 60
OFFLINE = "connect to the internet, or pass --release with a release folder"


class FetchError(Exception):
    """The published release could not be used."""

    def __init__(self, problems: tuple[str, ...]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Fetched:
    """The copy of a published release that a search can read."""

    folder: Path
    tag: str
    downloaded: bool
    note: str | None = None


def cache_dir() -> Path:
    """Where the copies are kept: COLMED_CACHE, or the system's cache folder."""
    chosen = os.environ.get(CACHE_ENV)
    if chosen:
        return Path(chosen)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / NAME


def latest_published(
    cache: Path, api_url: str | None = None, token: str | None = None
) -> Fetched:
    """A checked copy, in `cache`, of the newest published data release.

    `token`, a GitHub token, is sent only to the API, which allows more
    requests with one. Raises `FetchError` when there is no release to use.
    """
    try:
        releases = _get_json(api_url or API_URL, token)
    except (OSError, ValueError) as error:
        cached = _newest_copy(cache)
        if cached is None:
            raise FetchError(
                (f"GitHub could not be reached ({error})", OFFLINE)
            ) from None
        return Fetched(
            cached,
            cached.name,
            downloaded=False,
            note=(
                f"GitHub could not be reached ({error}); "
                f"using the copy of {cached.name}."
            ),
        )

    published = [
        release
        for release in releases
        if not release.get("draft") and str(release["tag_name"]).startswith(TAG_PREFIX)
    ]
    if not published:
        raise FetchError(("no data release is published yet",))
    newest = max(published, key=lambda release: str(release["tag_name"]))
    tag = str(newest["tag_name"])
    folder = cache / tag
    if _checked(folder):
        return Fetched(folder, tag, downloaded=False)

    addresses = {
        str(asset["name"]): str(asset["browser_download_url"])
        for asset in newest["assets"]
    }
    missing = tuple(f"{tag} has no {name}" for name in FILES if name not in addresses)
    if missing:
        raise FetchError(missing)

    work = cache / f"{tag}.partial"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        for name in FILES:
            _download(addresses[name], work / name, f"{name} of {tag}")
        wrong = _wrong_files(work)
        if wrong:
            raise FetchError(
                tuple(
                    f"{name} of {tag} does not match its SHA-256 in {export.CHECKSUMS}"
                    for name in wrong
                )
            )
    except FetchError:
        shutil.rmtree(work)
        raise

    for old in cache.iterdir():
        if old != work:
            shutil.rmtree(old, ignore_errors=True)
    work.rename(folder)
    return Fetched(folder, tag, downloaded=True)


def read_checksums(text: str) -> dict[str, str]:
    """The SHA-256 of each file in a SHA256SUMS file, by file name."""
    sums = {}
    for line in text.splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            sums[name.strip()] = digest
    return sums


def _get_json(url: str, token: str | None) -> list[dict[str, Any]]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"colmed/{__version__}",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            data: list[dict[str, Any]] = json.loads(response.read())
    except urllib.error.HTTPError as error:
        error.close()  # it holds the answer open
        raise
    return data


def _download(url: str, dest: Path, what: str) -> None:
    # No token here: the files are public, and the address sends the
    # request on to another host.
    request = urllib.request.Request(
        url, headers={"User-Agent": f"colmed/{__version__}"}
    )
    try:
        with (
            urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response,
            dest.open("wb") as file,
        ):
            shutil.copyfileobj(response, file)
    except OSError as error:
        if isinstance(error, urllib.error.HTTPError):
            error.close()  # it holds the answer open
        raise FetchError((f"{what} could not be downloaded ({error})",)) from None


def _wrong_files(folder: Path) -> list[str]:
    """The files in `folder` whose SHA-256 is not the one in SHA256SUMS."""
    sums = read_checksums((folder / export.CHECKSUMS).read_text(encoding="utf-8"))
    return [
        name
        for name in FILES
        if name != export.CHECKSUMS
        and hashlib.sha256((folder / name).read_bytes()).hexdigest() != sums.get(name)
    ]


def _checked(folder: Path) -> bool:
    """Whether `folder` holds every file a search needs, as the release has it."""
    return all((folder / name).is_file() for name in FILES) and not _wrong_files(folder)


def _newest_copy(cache: Path) -> Path | None:
    if not cache.is_dir():
        return None
    copies = [
        folder
        for folder in cache.iterdir()
        if folder.name.startswith(TAG_PREFIX) and _checked(folder)
    ]
    return max(copies, key=lambda folder: folder.name, default=None)

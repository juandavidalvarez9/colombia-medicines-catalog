"""Downloading the newest published release, for a search with no release.

The releases are written by the real export from the test rows, and
published on the fake GitHub in fake_github.py.
"""

import hashlib
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from colombia_medicines_catalog import fetch
from colombia_medicines_catalog.cli import main
from colombia_medicines_catalog.export import export_release

from .catalog_data import build_normalized
from .fake_github import FakeGitHub, Published, serve

ROOT = Path(__file__).resolve().parent.parent
DATA_CARD = ROOT / "docs" / "data-card.md"


@pytest.fixture(scope="module")
def release(tmp_path_factory: pytest.TempPathFactory) -> Path:
    normalized = build_normalized(tmp_path_factory.mktemp("catalog")).parent
    return export_release(
        normalized, tmp_path_factory.mktemp("release"), DATA_CARD
    ).folder


@pytest.fixture
def github(release: Path) -> Iterator[FakeGitHub]:
    with serve() as fake:
        fake.releases = [Published("data-2026-11-16", release)]
        yield fake


def latest(github: FakeGitHub, cache: Path, token: str | None = None) -> fetch.Fetched:
    return fetch.latest_published(cache, api_url=github.api_url, token=token)


def test_downloads_only_what_a_search_needs_and_checks_it(
    github: FakeGitHub, release: Path, tmp_path: Path
) -> None:
    fetched = latest(github, tmp_path)

    assert fetched == fetch.Fetched(
        folder=tmp_path / "data-2026-11-16", tag="data-2026-11-16", downloaded=True
    )
    assert sorted(p.name for p in fetched.folder.iterdir()) == sorted(fetch.FILES)
    for name in fetch.FILES:
        assert (fetched.folder / name).read_bytes() == (release / name).read_bytes()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["data-2026-11-16"]


def test_takes_the_newest_data_release_and_skips_drafts_and_code_releases(
    github: FakeGitHub, release: Path, tmp_path: Path
) -> None:
    github.releases = [
        Published("data-2026-10-16", release),
        Published("v1.0.0", release),
        Published("data-2026-12-16", release, draft=True),
        Published("data-2026-11-16", release),
    ]

    assert latest(github, tmp_path).tag == "data-2026-11-16"


def test_a_second_search_uses_the_copy(github: FakeGitHub, tmp_path: Path) -> None:
    latest(github, tmp_path)
    downloads = len(github.file_requests())

    fetched = latest(github, tmp_path)

    assert fetched.downloaded is False
    assert len(github.file_requests()) == downloads


def test_a_newer_release_replaces_the_copy(
    github: FakeGitHub, release: Path, tmp_path: Path
) -> None:
    latest(github, tmp_path)
    github.releases.append(Published("data-2026-12-16", release))

    fetched = latest(github, tmp_path)

    assert (fetched.tag, fetched.downloaded) == ("data-2026-12-16", True)
    assert [p.name for p in tmp_path.iterdir()] == ["data-2026-12-16"]


def test_a_file_that_does_not_match_its_checksum_is_refused(
    github: FakeGitHub, tmp_path: Path
) -> None:
    github.releases[0].tampered = {"presentaciones.parquet"}

    with pytest.raises(fetch.FetchError) as error:
        latest(github, tmp_path)

    assert error.value.problems == (
        "presentaciones.parquet of data-2026-11-16 does not match its SHA-256 "
        "in SHA256SUMS",
    )
    assert list(tmp_path.iterdir()) == []  # nothing half-downloaded is kept


def test_a_file_that_cannot_be_downloaded_is_an_error(
    github: FakeGitHub, tmp_path: Path
) -> None:
    github.releases[0].failing = {"atc.parquet"}

    with pytest.raises(fetch.FetchError) as error:
        latest(github, tmp_path)

    assert error.value.problems == (
        "atc.parquet of data-2026-11-16 could not be downloaded "
        "(HTTP Error 500: Internal Server Error)",
    )
    assert list(tmp_path.iterdir()) == []


def test_a_cut_download_is_an_error(github: FakeGitHub, tmp_path: Path) -> None:
    github.releases[0].cut = {"manifest.json"}

    with pytest.raises(fetch.FetchError) as error:
        latest(github, tmp_path)

    (problem,) = error.value.problems
    assert problem.startswith(
        "manifest.json of data-2026-11-16 could not be downloaded"
    )
    assert list(tmp_path.iterdir()) == []


def test_a_damaged_copy_is_downloaded_again(github: FakeGitHub, tmp_path: Path) -> None:
    folder = latest(github, tmp_path).folder
    (folder / "registros.parquet").write_bytes(b"damaged")

    fetched = latest(github, tmp_path)

    assert fetched.downloaded is True
    assert (folder / "registros.parquet").read_bytes() != b"damaged"


def test_a_release_without_a_needed_file_is_refused(
    github: FakeGitHub, tmp_path: Path
) -> None:
    github.releases[0].left_out = {"roles.parquet"}

    with pytest.raises(fetch.FetchError) as error:
        latest(github, tmp_path)

    assert error.value.problems == ("data-2026-11-16 has no roles.parquet",)


def test_no_data_release_is_an_error(github: FakeGitHub, tmp_path: Path) -> None:
    github.releases = [Published("v1.0.0", github.releases[0].folder)]

    with pytest.raises(fetch.FetchError) as error:
        latest(github, tmp_path)

    assert error.value.problems == ("no data release is published yet",)


def test_without_github_the_copy_is_used(github: FakeGitHub, tmp_path: Path) -> None:
    latest(github, tmp_path)
    github.list_status = 503

    fetched = latest(github, tmp_path)

    assert (fetched.tag, fetched.downloaded) == ("data-2026-11-16", False)
    assert fetched.note is not None
    assert fetched.note.startswith("GitHub could not be reached (HTTP Error 503")
    assert fetched.note.endswith("using the copy of data-2026-11-16.")


def test_without_github_or_a_copy_the_search_cannot_run(
    github: FakeGitHub, tmp_path: Path
) -> None:
    github.list_status = 503

    with pytest.raises(fetch.FetchError) as error:
        latest(github, tmp_path)

    assert error.value.problems[0].startswith("GitHub could not be reached")
    assert error.value.problems[1] == (
        "connect to the internet, or pass --release with a release folder"
    )


def test_the_token_goes_to_the_api_and_not_to_the_files(
    github: FakeGitHub, tmp_path: Path
) -> None:
    latest(github, tmp_path, token="secret")

    for path, headers in github.requests:
        sent = headers.get("Authorization")
        assert sent == ("Bearer secret" if path.startswith("/repos/") else None), path


def test_cache_folder_follows_the_operating_system(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    for name in ("COLMED_CACHE", "XDG_CACHE_HOME", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)

    monkeypatch.setattr(sys, "platform", "linux")
    assert fetch.cache_dir() == home / ".cache" / "colombia-medicines-catalog"
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert fetch.cache_dir() == tmp_path / "xdg" / "colombia-medicines-catalog"

    monkeypatch.setattr(sys, "platform", "darwin")
    assert fetch.cache_dir() == (
        home / "Library" / "Caches" / "colombia-medicines-catalog"
    )

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert fetch.cache_dir() == tmp_path / "local" / "colombia-medicines-catalog"

    monkeypatch.setenv("COLMED_CACHE", str(tmp_path / "chosen"))
    assert fetch.cache_dir() == tmp_path / "chosen"


# The search command -------------------------------------------------------------


@pytest.fixture
def stranger(
    github: FakeGitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Someone with no release of their own, in an empty folder."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COLMED_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(fetch, "API_URL", github.api_url)
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "cache"


def test_search_with_no_release_downloads_the_published_one(
    stranger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["search", "naropin"]) == 0

    captured = capsys.readouterr()
    assert "\n    214286-7  Inactivo  AMPOLLA" in captured.out
    size = sum(path.stat().st_size for path in (stranger / "data-2026-11-16").iterdir())
    assert captured.err == (
        f"Downloaded the published release data-2026-11-16 ({size / 1e6:.1f} MB) "
        f"to {stranger / 'data-2026-11-16'}\n"
    )


def test_search_says_which_copy_it_uses(
    stranger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["search", "naropin"])
    capsys.readouterr()

    assert main(["search", "naropin"]) == 0

    assert capsys.readouterr().err == (
        "Searching the published release data-2026-11-16, "
        f"from {stranger / 'data-2026-11-16'}\n"
    )


def test_search_prefers_a_release_of_your_own(
    stranger: Path, release: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copytree(release, Path("data") / "release" / "2026-11-16")

    assert main(["search", "naropin"]) == 0

    assert capsys.readouterr().err == ""
    assert not stranger.exists()


def test_search_without_github_says_it_uses_the_copy(
    github: FakeGitHub, stranger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["search", "naropin"])
    github.list_status = 503
    capsys.readouterr()

    assert main(["search", "naropin"]) == 0

    err = capsys.readouterr().err.splitlines()
    assert err[0].startswith("GitHub could not be reached (HTTP Error 503")
    assert err[1] == (
        "Searching the published release data-2026-11-16, "
        f"from {stranger / 'data-2026-11-16'}"
    )


def test_search_with_no_release_and_no_github_says_what_to_do(
    github: FakeGitHub, stranger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    github.list_status = 503

    assert main(["search", "naropin"]) == 1

    out = capsys.readouterr().out.splitlines()
    assert out[0] == "The search could not run:"
    assert out[-1] == (
        "  - connect to the internet, or pass --release with a release folder"
    )


def test_search_sends_the_token_from_the_environment(
    github: FakeGitHub, stranger: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "from-ci")

    main(["search", "naropin"])

    api = [headers for path, headers in github.requests if path.startswith("/repos/")]
    assert api[0]["Authorization"] == "Bearer from-ci"


def test_checksums_are_read_as_sha256sum_writes_them(tmp_path: Path) -> None:
    (tmp_path / "a.parquet").write_bytes(b"a")
    digest = hashlib.sha256(b"a").hexdigest()

    assert fetch.read_checksums(f"{digest}  a.parquet\n\n") == {"a.parquet": digest}


def test_search_with_no_words_downloads_nothing(
    github: FakeGitHub, stranger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["search", "  "]) == 1

    assert github.requests == []
    assert "nothing to search for" in capsys.readouterr().out

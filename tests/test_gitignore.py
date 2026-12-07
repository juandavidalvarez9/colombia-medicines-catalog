"""What git keeps out of the repository, and what it must not.

A bare `data/` rule once hid every new test fixture under tests/data, and a
commit went out without one. These tests ask git itself.
"""

import shutil
import subprocess

import pytest

from .conftest import ROOT

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None or not (ROOT / ".git").exists(),
    reason="needs git and a git checkout",
)


def ignored(path: str) -> bool:
    # --no-index: judge the path by the rules alone, even if it is tracked.
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--quiet", path],
        cwd=ROOT,
        check=False,
    )
    return result.returncode == 0


@pytest.mark.parametrize(
    "path",
    [
        "data/raw/i7cb-raxc/1794831203/page-00000.json",
        "data/clean/i7cb-raxc/1794831203/clean.parquet",
    ],
)
def test_downloaded_and_cleaned_data_is_ignored(path: str) -> None:
    assert ignored(path)


@pytest.mark.parametrize(
    "path",
    ["tests/data/socrata/cases.json", "tests/data/socrata/a-new-fixture.json"],
)
def test_test_fixtures_are_not_ignored(path: str) -> None:
    assert not ignored(path)

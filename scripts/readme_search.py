"""Run the README's search with one command, as a stranger would, and check it.

The README shows one line that starts with `uvx `. This script runs that
exact line and passes when it ends well and finds presentations. `--from`
replaces the package it is installed from: the workflows pass the wheel
built from a pull request, or the version just published on PyPI.

Like a stranger, the search runs in an empty folder with an empty cache, so
it cannot use a release that is already on this machine.

A package just published can take a minute to show up on PyPI, so a failed
attempt is tried again, after a pause, asking uv to read the index again.

    uv run python scripts/readme_search.py [--from SPEC] [--attempts N]
"""

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path

README = Path(__file__).resolve().parent.parent / "README.md"
FOUND = re.compile(r'^[\d,]+ presentations? in [\d,]+ registrations? (match|matches) "')
PAUSE_SECONDS = 30


def command(readme: str, spec: str | None) -> list[str]:
    """The README's search, with its package replaced by `spec` if given."""
    lines = [line for line in readme.splitlines() if line.startswith("uvx ")]
    if len(lines) != 1:
        raise ValueError(
            "the README needs exactly one line that starts with `uvx `, "
            f"not {len(lines)}"
        )
    words = shlex.split(lines[0])
    if spec is not None:
        # A wheel given by path must still be found from another folder.
        found = Path(spec)
        words[words.index("--from") + 1] = (
            str(found.resolve()) if found.exists() else spec
        )
    return words


def uvx() -> list[str]:
    """How to start uvx on this machine; on Windows it is uvx.exe."""
    found = shutil.which("uvx")
    if found is None:
        raise SystemExit("uvx is not installed")
    return [found]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="spec", help="install the package from here")
    parser.add_argument("--attempts", type=int, default=1, help="tries before failing")
    args = parser.parse_args(argv)

    words = command(README.read_text(encoding="utf-8"), args.spec)
    print("$ " + shlex.join(words), flush=True)
    for attempt in range(1, args.attempts + 1):
        refresh = ["--refresh"] if attempt > 1 else []
        with tempfile.TemporaryDirectory() as empty:
            env = {
                **os.environ,
                "COLMED_CACHE": str(Path(empty) / "cache"),
                # Windows writes to a pipe in its own encoding, and the names
                # with accents would not be read back as UTF-8.
                "PYTHONIOENCODING": "utf-8",
            }
            result = subprocess.run(
                [*uvx(), *refresh, *words[1:]],
                cwd=empty,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        print(result.stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
        first = result.stdout.splitlines()[0] if result.stdout else ""
        if result.returncode == 0 and FOUND.match(first):
            return 0
        if result.returncode == 0:
            print("the search found nothing")
        if attempt < args.attempts:
            time.sleep(PAUSE_SECONDS)
    print(f"the search did not work after {args.attempts} attempts")
    return 1


if __name__ == "__main__":
    sys.exit(main())

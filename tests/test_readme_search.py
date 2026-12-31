"""The script that runs the README's search with one command, as a stranger would.

The workflows run it on Linux, macOS and Windows: on pull requests with the
package built from the change, and after a release with the package on PyPI.
Here, a fake `uvx` stands in for the real one.
"""

import importlib.util
import shlex
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "readme_search.py"
README = """# A product

```console
uvx --from colombia-medicines-catalog colmed search acetaminofen 500 --limit 2
```
"""
GOOD = (
    '796 presentations in 122 registrations match "acetaminofen 500":\n'
    "\n"
    "ACETAMINOFEN 500 MG\n"
)


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("readme_search", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


readme_search = load()


@pytest.fixture
def fake_uvx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A `uvx` that logs its arguments and prints what `answers` says, in turn."""
    log = tmp_path / "calls.txt"
    answers = tmp_path / "answers"
    answers.mkdir()
    program = tmp_path / "fake_uvx.py"
    program.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        f"log, answers = Path({str(log)!r}), Path({str(answers)!r})\n"
        "with log.open('a', encoding='utf-8') as file:\n"
        "    file.write(' '.join(sys.argv[1:]) + '\\n')\n"
        "turn = len(log.read_text(encoding='utf-8').splitlines())\n"
        "answer = answers / str(turn)\n"
        "if not answer.exists():\n"
        "    answer = answers / 'last'\n"
        "code, _, out = answer.read_text(encoding='utf-8').partition('\\n')\n"
        "sys.stdout.write(out)\n"
        "sys.exit(int(code))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(readme_search, "uvx", lambda: [sys.executable, str(program)])
    monkeypatch.setattr(readme_search.time, "sleep", lambda _seconds: None)
    (tmp_path / "README.md").write_text(README, encoding="utf-8")
    monkeypatch.setattr(readme_search, "README", tmp_path / "README.md")
    return answers


def answer(answers: Path, turn: str, code: int, out: str) -> None:
    (answers / turn).write_text(f"{code}\n{out}", encoding="utf-8")


def calls(answers: Path) -> list[str]:
    return (answers.parent / "calls.txt").read_text(encoding="utf-8").splitlines()


def test_command_is_the_readme_line() -> None:
    words = readme_search.command(README, spec=None)

    assert words == shlex.split(
        "uvx --from colombia-medicines-catalog colmed search acetaminofen 500 --limit 2"
    )


def test_command_can_take_the_package_from_elsewhere() -> None:
    words = readme_search.command(README, spec="dist/colmed.whl")

    assert words[:3] == ["uvx", "--from", "dist/colmed.whl"]
    assert words[3:] == ["colmed", "search", "acetaminofen", "500", "--limit", "2"]


def test_a_package_path_is_made_absolute(tmp_path: Path) -> None:
    wheel = tmp_path / "colmed.whl"
    wheel.write_bytes(b"")

    words = readme_search.command(README, spec=str(wheel))

    assert words[2] == str(wheel.resolve())


def test_the_search_runs_like_a_stranger(
    fake_uvx: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """In an empty folder, with an empty cache: nothing of this machine's."""
    seen: dict[str, object] = {}
    real_run = readme_search.subprocess.run

    def run(args: list[str], **kwargs: object) -> object:
        cwd = Path(str(kwargs["cwd"]))
        env = kwargs["env"]
        assert isinstance(env, dict)
        seen.update(files=list(cwd.iterdir()), cache=env["COLMED_CACHE"], cwd=cwd)
        return real_run(args, **kwargs)

    monkeypatch.setattr(readme_search.subprocess, "run", run)
    answer(fake_uvx, "last", 0, GOOD)

    readme_search.main([])

    assert seen["files"] == []
    assert seen["cache"] == str(Path(str(seen["cwd"])) / "cache")


def test_readme_must_have_one_such_line() -> None:
    with pytest.raises(ValueError, match="exactly one line that starts with `uvx `"):
        readme_search.command(README + README, spec=None)


def test_a_search_that_finds_presentations_passes(
    fake_uvx: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answer(fake_uvx, "last", 0, GOOD)

    assert readme_search.main([]) == 0

    assert calls(fake_uvx) == [
        "--from colombia-medicines-catalog colmed search acetaminofen 500 --limit 2"
    ]
    assert GOOD in capsys.readouterr().out


def test_names_with_accents_are_read_as_written(
    fake_uvx: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Windows writes to a pipe in its own encoding, unless it is told not to."""
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    answer(fake_uvx, "last", 0, GOOD + "    UNII: Acetaminofén 362O9ITL9D\n")

    assert readme_search.main([]) == 0

    assert "Acetaminofén 362O9ITL9D" in capsys.readouterr().out


def test_a_failed_search_is_tried_again_and_then_fails(
    fake_uvx: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answer(fake_uvx, "last", 1, "No solution found\n")

    assert readme_search.main(["--attempts", "3"]) == 1

    # A later try asks uv to read the package index again: a package just
    # published can take a minute to show up.
    assert calls(fake_uvx) == [
        "--from colombia-medicines-catalog colmed search acetaminofen 500 --limit 2",
        "--refresh --from colombia-medicines-catalog colmed search acetaminofen 500"
        " --limit 2",
        "--refresh --from colombia-medicines-catalog colmed search acetaminofen 500"
        " --limit 2",
    ]
    assert "the search did not work after 3 attempts" in capsys.readouterr().out


def test_a_later_attempt_can_pass(fake_uvx: Path) -> None:
    answer(fake_uvx, "1", 2, "")
    answer(fake_uvx, "last", 0, GOOD)

    assert readme_search.main(["--attempts", "2"]) == 0


def test_one_match_is_found_too(fake_uvx: Path) -> None:
    answer(
        fake_uvx,
        "last",
        0,
        '1 presentation in 1 registration matches "acetaminofen 500":\n',
    )

    assert readme_search.main([]) == 0


def test_an_answer_without_matches_fails(
    fake_uvx: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answer(fake_uvx, "last", 0, 'No presentation matches "acetaminofen 500".\n')

    assert readme_search.main(["--attempts", "1"]) == 1

    assert "the search found nothing" in capsys.readouterr().out


def test_the_package_can_be_given(fake_uvx: Path) -> None:
    answer(fake_uvx, "last", 0, GOOD)

    readme_search.main(["--from", "colombia-medicines-catalog==1.0.0"])

    assert calls(fake_uvx)[0].startswith("--from colombia-medicines-catalog==1.0.0 ")

"""The script that copies the names and the UNII from the normalizer.

It reads a small folder with the shape of the normalizer's. Its rows are real,
except the ones of the tests of what cannot be copied.
"""

import csv
import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

from colombia_medicines_catalog import substances

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "copy_substances.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("copy_substances", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load()

FILES = {
    script.VARIANTS: """text,ingredient,flag
ACETAMINOFEN,acetaminofen,
"PARACETAMOL,  90%",paracetamol,
KETONAZOL,ketonazol,typo
KETOCONAZOL,ketoconazol,
TENOFOVIR ALAFENAMIDA,tenofovir,
TENOFOVIR DISOPROXILO,tenofovir-disoproxilo,
Metimazol,metimazol,
MONONITRATO DE ISOSORBIDE,isosorbide,
ACIDO MEFENAMICO,acido-mefenamico,
MEFENAMICO ACIDO,mefenamico-acido,
CAFEINA + PARACETAMOL,,groups
""",
    script.INGREDIENTS: """id,name,same_as
acetaminofen,Acetaminofén,paracetamol
paracetamol,Paracetamol,
ketonazol,Ketonazol,ketoconazol
ketoconazol,Ketoconazol,
tenofovir,Tenofovir,
tenofovir-disoproxilo,Tenofovir disoproxilo,tenofovir
metimazol,Tiamazol,
isosorbida,Mononitrato de isosorbida,
isosorbide,Isosorbide,isosorbida
acido-mefenamico,Ácido mefenámico,
mefenamico-acido,Mefenámico ácido,acido-mefenamico
sin-textos,Sin textos,
""",
    script.SYNONYMS: """id,same_as,basis,salt
acetaminofen,paracetamol,structure,
ketonazol,ketoconazol,spelling,
tenofovir-disoproxilo,tenofovir,ester,DISOPROXILO FUMARATO
isosorbide,isosorbida,structure,
mefenamico-acido,acido-mefenamico,same_words,
""",
    script.NAMES: """id,name,source,note
metimazol,Tiamazol,chembl,El CUM escribe más Metimazol
paracetamol,Paracetamol,chembl,
""",
    script.CODES: """id,unii,evidence,reviewed
paracetamol,362O9ITL9D,CHEMBL112,no
ketoconazol,R9400W927I,,yes
tenofovir,,,no
metimazol,554Z48XN5E,,no
isosorbida,LX1OH63030,,no
acido-mefenamico,367589PJ2C,,yes
""",
    script.SOURCES: '{"cum": {"release": "data-2026-12-16"}}',
}


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    for name, content in FILES.items():
        path = tmp_path / "normalizer" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return tmp_path / "normalizer"


def copied(folder: Path, dest: Path) -> tuple[dict[str, str], dict[str, list[str]]]:
    """The texts, and the other columns of each substance."""
    assert script.main(["--from", str(folder), "--dest", str(dest)]) == 0
    with (dest / "texts.csv").open(encoding="utf-8", newline="") as file:
        texts = {row["text"]: row["substance"] for row in csv.DictReader(file)}
    with (dest / "substances.csv").open(encoding="utf-8", newline="") as file:
        return texts, {row[0]: row[1:] for row in list(csv.reader(file))[1:]}


def test_each_text_leads_to_its_substance_and_not_to_a_synonym(
    folder: Path, tmp_path: Path
) -> None:
    texts, _ = copied(folder, tmp_path / "copy")

    # In lower case, without accents or double spaces; the text that names two
    # substances is left out.
    assert texts == {
        "acetaminofen": "paracetamol",
        "acido mefenamico": "acido-mefenamico",
        "ketoconazol": "ketoconazol",
        "ketonazol": "ketoconazol",
        "mefenamico acido": "acido-mefenamico",
        "metimazol": "metimazol",
        "mononitrato de isosorbide": "isosorbida",
        "paracetamol, 90%": "paracetamol",
        "tenofovir alafenamida": "tenofovir",
        "tenofovir disoproxilo": "tenofovir",
    }


def test_only_other_names_of_the_same_substance_are_copied(
    folder: Path, tmp_path: Path
) -> None:
    _, rows = copied(folder, tmp_path / "copy")

    assert rows == {
        "acido-mefenamico": ["Ácido mefenámico", "", "367589PJ2C", "yes"],
        "isosorbida": ["Mononitrato de isosorbida", "", "LX1OH63030", "no"],
        "ketoconazol": ["Ketoconazol", "", "R9400W927I", "yes"],
        "metimazol": ["Tiamazol", "Metimazol", "554Z48XN5E", "no"],
        "paracetamol": ["Paracetamol", "Acetaminofén", "362O9ITL9D", "no"],
        "tenofovir": ["Tenofovir", "", "", ""],
    }


def test_the_copy_says_where_it_comes_from(
    folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    copied(folder, tmp_path / "copy")

    source = json.loads((tmp_path / "copy" / "source.json").read_text("utf-8"))
    assert source["commit"] == script.COMMIT
    assert source["cum"] == "data-2026-12-16"
    assert len(source["sha256"]) == len(script.FILES)
    assert capsys.readouterr().out == (
        "10 texts lead to 6 substances; 2 have another name and 5 a UNII\n"
    )


def test_the_files_of_the_package_come_from_this_version_of_the_lists() -> None:
    assert substances.source()["commit"] == script.COMMIT


@pytest.mark.parametrize(
    ("name", "row", "problem"),
    [
        (script.VARIANTS, "Acetaminofén,ketoconazol,\n", "leads to two substances"),
        (
            script.NAMES,
            "metimazol,Tiamazol,chembl,El CUM escribe más Uno; dos\n",
            "the mark that separates the names",
        ),
    ],
)
def test_what_the_copy_cannot_hold_stops_it(
    folder: Path, tmp_path: Path, name: str, row: str, problem: str
) -> None:
    with (folder / name).open("a", encoding="utf-8") as file:
        file.write(row)

    with pytest.raises(ValueError, match=problem):
        script.main(["--from", str(folder), "--dest", str(tmp_path / "copy")])
    assert not (tmp_path / "copy").exists()


def test_without_a_folder_the_lists_come_from_github(
    folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []

    def urlopen(url: str) -> object:
        asked.append(url)
        return (folder / url.split(f"{script.FOLDER}/")[1]).open("rb")

    monkeypatch.setattr(script.urllib.request, "urlopen", urlopen)

    assert script.main(["--dest", str(tmp_path / "copy")]) == 0
    assert asked[0] == f"{script.RAW}/{script.COMMIT}/{script.FOLDER}/{script.VARIANTS}"
    assert (tmp_path / "copy" / "texts.csv").is_file()

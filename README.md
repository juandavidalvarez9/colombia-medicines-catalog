# Colombian medicines catalog

[![CI](https://github.com/juandavidalvarez9/colombia-medicines-catalog/actions/workflows/ci.yml/badge.svg)](https://github.com/juandavidalvarez9/colombia-medicines-catalog/actions/workflows/ci.yml)
[![Data release](https://github.com/juandavidalvarez9/colombia-medicines-catalog/actions/workflows/data-release.yml/badge.svg)](https://github.com/juandavidalvarez9/colombia-medicines-catalog/actions/workflows/data-release.yml)

Every medicine with a code in Colombia's register, the Código Único de
Medicamentos (CUM) of INVIMA, as checked tables that you can search with one
command, download, or [search in your browser](https://juandavidalvarez9.github.io/colombia-medicines-catalog/).

## Problem

INVIMA publishes the CUM on [datos.gov.co](https://www.datos.gov.co/) as four
datasets, one for each state of a registration: valid, in renewal, expired
and other. Together they have 427,645 rows of 29 text columns: one row for
each package of a product and each of its active ingredients, dates in
several formats, and placeholder values such as "SIN DATO".

Pharmacists, developers of health software, researchers and journalists who
need the register have to clean that themselves, and they cannot see what
changed from one month to the next. This project does it once, in the open,
and publishes the result:

- 36,180 registrations and 163,756 presentations (one per CUM code), in seven
  related tables, with dates in ISO 8601.
- A new snapshot each time INVIMA updates the source, checked against a
  contract and compared with the previous one.
- A search that needs one command, and a search page.

## Search the catalog

You need only [uv](https://docs.astral.sh/uv/getting-started/installation/).
Then this one command searches the newest published snapshot:

```console
uvx --from colombia-medicines-catalog colmed search acetaminofen 500 --limit 1
```

It prints:

```text
Downloaded the published release data-2026-11-16 (7.0 MB) to ~/.cache/colombia-medicines-catalog/data-2026-11-16
796 presentations in 122 registrations match "acetaminofen 500":

ACETAMINOFEN 500 MG
    INVIMA 2023M-0002317-R3 | Vigente | TABLETA
    ACETAMINOFEN | AMERICAN GENERICS S.A.S.
    19935303-1  Activo    CAJA POR 2 TABLETAS EN 1 BLISTER PVC NCOLORO MAS PAPEL ALUMINIO POR 2 TABLETAS CADA UNO
    19935303-2  Activo    CAJA POR 20 TABLETAS EN 2 BLISTER PVC INCOLORO MAS PAPEL ALUMINIO POR 10 TABLETAS CADA UNO
    19935303-3  Activo    CAJA POR 50 TABLETAS EN 5 BLISTER PVC INCOLORO MAS PAPEL ALUMINIO POR 10 TABLETAS CADA UNO
    19935303-4  Activo    CAJA POR 100 TABLETAS EN 10 BLISTER PVC INCOLORO MAS PAPEL ALUMINIO POR 10 TABLETAS CADA UNO
    19935303-5  Activo    CAJA POR 300 TABLETAS EN 30 BLISTER PVC INCOLORO MAS PAPEL ALUMINIO POR 10 TABLETAS CADA UNO
    19935303-6  Inactivo  CAJA CON BLISTER TRANSPARENTE PVC/ALUMINIO POR 30 TABLETAS.
    19935303-7  Inactivo  CAJA CON BLISTER TRANSPARENTE PVC/ALUMINIO POR 10 TABLETAS.

Showing the first 1 of 122 registrations; use --limit to see more.
```

- The first search downloads the files a search needs, about 7 MB, checks
  each one against its SHA-256, and keeps them in your cache folder. Later
  searches use that copy, and download again only when a newer snapshot is
  published. Set `COLMED_CACHE` to keep the copy somewhere else.
- A presentation matches when it has every word, in any order. Case and
  accents do not matter. The search reads the product name, the registration
  number, the CUM code, the expediente, the active ingredients, the ATC codes
  and the companies.
- From version 1.2.0, and on the search page, a whole name of an active
  ingredient finds the registrations that write another one: `aspirina` finds
  "ACIDO ACETIL SALICILICO". So does its UNII, the code that the FDA gives a
  substance, which each registration shows. The result says which name found
  it, and `--as-written` leaves the other names out.
  [Other names and UNII](https://github.com/juandavidalvarez9/colombia-medicines-catalog/blob/main/docs/names-and-unii.md)
  says where they come from and how good they are: most are not reviewed.
- The matches are grouped by registration. Each registration shows once its
  product, registration number, status, form, active ingredients and holder;
  below them come its presentations that match, each with its CUM code, its
  status and its package. If the presentations of a registration differ in
  one of those fields, each presentation shows its own value.
- Valid registrations come first, then active CUM codes. `--limit` counts
  registrations.

### The catalog in numbers

Before a search, the [search page](https://juandavidalvarez9.github.io/colombia-medicines-catalog/)
shows charts of the same snapshot: registrations by status, what changed
since the previous one, the companies with most registrations, what the valid
ones are for and when they were issued. The bars of a status or a code open
the registrations they count. Every number is in the page's
`data/overview.json`.

INVIMA gives no identifier for a company, so the same one can be written in
many ways. The page counts as one the names that differ only in accents,
punctuation, spaces, legal form (S.A., S.A.S., Ltda.) or plant. The rule is in
[`companies.py`](https://github.com/juandavidalvarez9/colombia-medicines-catalog/blob/main/src/colombia_medicines_catalog/companies.py).

## Data releases

Each snapshot is a [GitHub release](https://github.com/juandavidalvarez9/colombia-medicines-catalog/releases)
named `data-<snapshot date>`. It holds:

| File | What it is |
| --- | --- |
| `cum.duckdb` | Every table in one DuckDB database; opens in DuckDB 1.0 or newer |
| `<table>.parquet` | Each table as Parquet, for pandas, Polars, R or Spark |
| `<table>.csv` | Each table as CSV in UTF-8, for a spreadsheet |
| `manifest.json` | The snapshot, the source versions, and the rows and SHA-256 of each file |
| `SHA256SUMS` | Check the files with `sha256sum -c SHA256SUMS` |
| `DATA_CARD.md` | Every table and column, the license, and the known problems |

The tables are `registros` (registrations), `presentaciones` (one per CUM
code), `titulares` (holders), `composicion` (active ingredients), `vias`
(routes), `atc` (ATC codes) and `roles` (makers and other companies). From
the second snapshot on, `cambios` lists every registration and presentation
that was added, removed or changed since the previous one. The
[data card](https://github.com/juandavidalvarez9/colombia-medicines-catalog/blob/main/docs/data-card.md)
explains each of them.

Every Monday, the "Data release" workflow reads the version of the source.
When INVIMA has published a new one, it builds, checks and publishes a new
snapshot, and opens a pull request that records the new copy as the accepted
one. When the source changes its columns or types, or its row count by more
than 10%, nothing is published and the workflow fails.

## How it is made

Each step is a `colmed` command, and the workflows run the same commands:

| Step | Command | What it does |
| --- | --- | --- |
| Read the source | `colmed check-source` | Reads the metadata and a first page of each dataset, and checks the columns against the source contract |
| Download | `colmed download` | Saves the four datasets page by page, as datos.gov.co sends them, with the SHA-256 of each page; resumes after a cut |
| Check the copy | `colmed check-copy` | Checks the copy against the contract: columns, types, and rows within 10% of the accepted ones |
| Clean | `colmed clean` | Turns dates into ISO 8601, placeholders into nulls with a note, and reports what each rule changed |
| Normalize | `colmed normalize` | Splits the rows into seven tables, and checks that joining them gives back every row |
| Export | `colmed export` | Writes the release as DuckDB, Parquet and CSV, with the manifest and checksums, and compares it with the previous one |
| Accept | `colmed accept` | Records the new copy in the source contract |
| Describe | `colmed release-notes` | Writes the notes of a release |
| Search page | `colmed demo` | Builds the search page from a release |

## Quick start

To work on the project, clone it and run:

```console
uv sync
uv run poe check
uv run colmed --version
```

The last command prints:

```text
colmed 1.1.0
```

`uv run colmed --help` lists every command.

## How it is tested

- `uv run poe check` runs the format check, the linter, the type checker in
  strict mode and the tests, and fails if branch coverage is under 90%. CI
  runs it on Ubuntu and Windows with Python 3.12, 3.13 and 3.14.
- The tests that download run against a fake datos.gov.co, with the metadata
  recorded from the real one, and against a fake GitHub.
- The "Search with one command" workflow runs the README's search as it is
  written, as a stranger would: on Linux, macOS and Windows, in an empty
  folder, with an empty cache, and with the package built from each change.
  After each release, the "Publish to PyPI" workflow runs it again with the
  package from PyPI.
- `uv run poe test-browser` opens the search page in headless Chrome and
  checks that it finds the same registrations, with the same presentations
  in the same order, as `colmed search`, and that the bars of its charts
  open as many registrations as they say. The page is published only when
  these tests pass, on the test data and on the published snapshot.
- [docs/benchmarks.md](https://github.com/juandavidalvarez9/colombia-medicines-catalog/blob/main/docs/benchmarks.md)
  has the time and peak memory of each step on the full source and on ten
  times its size, measured on a GitHub runner: 23.7 s and 206.8 s in all.
  `uv run poe bench` measures them again.

## Limits

- The data is what INVIMA publishes, with its errors. The cleaning changes
  formats, not content: a registration number written two ways stays that
  way, and some active ingredients carry their whole composition text. The
  data card lists the known problems.
- This is not official INVIMA information and not medical advice. Check a
  medicine with INVIMA before you rely on it.
- A snapshot can be up to a week older than the source, because the source
  is read every Monday.
- The search knows other names of 140 substances, in Spanish. It does not
  know the names in English or fix the spelling of a search. The names and the
  UNII are a proposal: a person has reviewed 86 of the 2,102 codes, and nobody
  which names go together.
- The charts of companies count registrations, not sales. A registration
  counts for the holder it has now, which may not be the one that applied
  for it. Subsidiaries and names with a spelling mistake are counted apart.
- A registration shows every presentation that matches, so one with many
  packages makes a long entry: the largest registration has 301.
- The first search needs the internet, and GitHub allows 60 requests an hour
  without a token; set `GITHUB_TOKEN` to have more.
- The search page downloads about 8 MB and needs a recent browser: Chrome
  80, Firefox 113 or Safari 16.4, or newer.
- `cambios` compares a snapshot only with the one before it. After a change
  to the tables of this project, the first snapshot is not compared.
- GitHub turns off the weekly workflow after 60 days without activity in
  the repository; it must then be turned on again in the Actions tab.

## License

The code is under the [MIT license](https://github.com/juandavidalvarez9/colombia-medicines-catalog/blob/main/LICENSE).
The data comes from INVIMA, Código Único de Medicamentos (datos.gov.co), under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/): if you
publish data made from it, give the same attribution and use the same
license. The names and the UNII of the ingredients, inside the package, are
under the same license, with
[their own credits](https://github.com/juandavidalvarez9/colombia-medicines-catalog/blob/main/LICENSE-DATA.md).
The typeface of the search page, Atkinson Hyperlegible Next, is under the
[SIL Open Font License](https://github.com/juandavidalvarez9/colombia-medicines-catalog/blob/main/src/colombia_medicines_catalog/site/atkinson-license.txt).

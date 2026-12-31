# Changelog

All notable changes to this project are listed here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `colmed search` and the search page find an active ingredient by any of its
  names in Spanish, or by its UNII: `aspirina` also finds "ACIDO ACETIL
  SALICILICO". Only whole names count, and nothing that was found before is
  lost. A registration that only another name found says which one.
  `colmed search --as-written`, and "Only as written" on the page, leave the
  other names out.
- Each registration shows the UNII of its ingredients. The page links each code
  to the FDA's page and says whether a person has reviewed it.
- The package has the names and the codes, a copy of a part of the lists of the
  Colombian medicines normalizer, under CC BY-SA 4.0. See
  `docs/names-and-unii.md` and `LICENSE-DATA.md`.
- `colmed demo` writes `data/substances.json`, and prints the part of the
  presentations that have an ingredient of the list.
- The search page carries the menu that the products of the portfolio share.
- The search page suggests ingredients, companies and products while you type.
- The search page filters the matches by registration status, CUM status,
  dosage form and holder, and can order them by product or by number of
  presentations. The address keeps the search, the filters and the order.
- The search page copies registration numbers, CUM codes and the link of a
  search, marks the searched words, and says where it found a word that the
  result does not show, such as an ATC code.
- Before a search, the search page shows the catalog in numbers: totals,
  registrations by status, what changed since the previous snapshot, the
  companies with most registrations as holder, manufacturer or importer,
  what the valid registrations are for, by ATC group, and their years of
  issue. The bars of a status or a code open the registrations they count.
  `colmed demo` writes the counts to `data/overview.json`.
- The search page shows how much of the data has arrived, and can try again
  when it does not.

### Changed

- The license of the package is now `MIT AND CC-BY-SA-4.0 AND OFL-1.1`. The code
  is still MIT; the other two are of the names and of the typeface of the page.
- The search page has the style that the products of the portfolio share, and
  is always light. Each registration shows how many of its presentations match
  and opens to list them. What it finds, and its order, is the same.

## [1.1.0] - 2026-12-08

### Changed

- `colmed search` and the search page group the matches by registration.
  Each registration shows once its product, registration number, status,
  form, active ingredients and holder, and below them its presentations
  that match, each with its CUM code, status and package. A field that
  differs between the presentations of a registration is shown on each of
  them. The count says how many presentations and registrations match, and
  `--limit` and the page's Show more count registrations.
- The search page's data has `registro`, a number that the presentations of
  one registration share, and its `meta.json` has the number of
  registrations and the fields a registration shows once.

## [1.0.0] - 2026-12-08

### Added

- Project started from the data product template.
- `colmed check-source` reads the metadata and a first page of each of the
  four CUM datasets on datos.gov.co, and reports what looks wrong, including
  any column that breaks the source contract. The "Source check" workflow
  runs it from GitHub's servers.
- `colmed download` saves a full copy of the four CUM datasets, page by page,
  exactly as datos.gov.co sends them, with the dataset's metadata and a
  manifest of rows and SHA-256 per file. It retries rate limits, server
  errors and cut connections, resumes where a stopped run ended, and fails
  if the rows do not add up to the source's count or the source changes
  during the download. The "Source download" workflow runs it from GitHub's
  servers.
- A source contract, in `source_contract.json`, records for each dataset the
  29 columns with the type datos.gov.co declares for each, and the version
  and row count last accepted. `colmed check-copy` checks the newest
  downloaded copy against it, without the network: unchanged files, a
  manifest whose row count matches the pages, the same columns and types,
  no other fields in the rows, and a row count within 10% of the accepted
  one. The "Source download" workflow runs it.
- `colmed clean` cleans the newest copy of each dataset into Parquet, keeping
  every row. Dates are read with the type the contract declares (text month
  first, or ISO) and come out as dates. A fill value (before 1901 or after
  2199, such as 3000-01-01) becomes empty, and every empty date has a note
  that says why: empty in the source, fill value, or unreadable. Issue dates
  of 1999-01-01 and activation dates of 2006-11-10 are kept with the note
  "possible migration date". "SIN DATO" inside a text becomes a space, since
  it stands where a line break was; as the whole value it becomes empty. A
  quality report counts what each rule changed. A copy that breaks the
  contract is not cleaned. The "Source download" workflow runs it.
- `colmed normalize` splits the newest clean copy of the four datasets into
  seven Parquet tables: registrations (`registros`), presentations
  (`presentaciones`), holders (`titulares`), composition (`composicion`),
  routes (`vias`), ATC codes (`atc`) and roles (`roles`). Every key starts
  with the dataset, so the four share the tables. The product name and the
  registration number belong to the presentation; expedientecum, which
  differs from expediente in a few registrations, is kept beside it. Each
  run checks that a registration or presentation never has two values in
  its own columns, and that joining the tables back gives exactly the clean
  rows; when a check fails it lists the problems and writes nothing. When
  the source gives a presentation two holder names, both are kept, but not
  which row carried each. The tables go to `data/normalized/<date>/`, named after
  the newest source version, with a `snapshot.json`. The "Source download"
  workflow runs it.
- `colmed export` writes the newest normalized snapshot as a release in
  `data/release/<date>/`: one DuckDB database (`cum.duckdb`, readable from
  DuckDB 1.0), a Parquet and a CSV file per table, the data card, a
  `manifest.json` with the snapshot, source versions, license, tables,
  columns, row counts and every file's SHA-256, and a `SHA256SUMS`. It
  checks the release before keeping it, and keeps nothing when the check
  fails. `colmed check-release <folder>` runs the same check on a release
  you downloaded: checksums, row counts, and the same rows in all three
  formats. The "Source download" workflow runs both.
- `colmed export --previous <folder>` compares the snapshot with a previous
  one, a normalized snapshot or a release, and adds a `cambios` table to the
  release: an `alta` or `baja` for each registration and presentation that
  appears or disappears, a `modificacion` for each changed column, and one
  for each presentation whose list (holders, composition, routes, ATC codes,
  roles) changed, with the list before and after as JSON. A registration is
  recognised by its expediente, so moving from vigentes to vencidos is a
  change, not a baja and an alta. It stops before writing anything when the
  previous snapshot is newer, lacks a table, has other columns, or either
  snapshot has two rows for one registration or presentation. The "Source
  download" workflow compares the full snapshot with itself and fails on any
  change.
- `colmed search WORDS...` finds the presentations whose product name,
  registration number, CUM code, expediente, active ingredients, ATC codes,
  holders or companies contain every word. Case and accents do not matter,
  and the words are matched as written. Each result shows the CUM code,
  product, package, ingredients, dosage form, statuses, holders and
  registration number; valid registrations and active codes come first. It
  reads the newest release in `data/release` or the one given with
  `--release`, and shows 20 results unless `--limit` says otherwise.
- `uv run poe bench` measures each pipeline stage (clean, normalize, export
  with the comparison, search) on the raw copy that `colmed download` saves
  (1x) and on one ten times larger built from it (10x), each in a new
  process, and writes the time and the peak memory to `docs/benchmarks.md`.
  The larger copy renames every registration of each extra copy, so the
  tables keep their shape. The "Benchmark" workflow runs it on the full data;
  the committed report comes from that run. It replaces the template's
  benchmark of its sample pipeline.
- A search demo: a page that searches the newest data release in the
  browser, as `colmed search` does, and finds the same presentations in the
  same order. `colmed demo` builds it from a release; the "Search demo"
  workflow tests it in headless Chrome, on the test release and on the
  published one, and publishes it on GitHub Pages only when the tests pass.
  The "Data release" workflow starts it after each new snapshot.
- `uv run poe test-browser` runs the demo's browser tests, which need
  Google Chrome. They are left out of `uv run poe check`.
- The "Data release" workflow publishes each new snapshot as a GitHub
  release named `data-<snapshot>`, with the release files and notes, compared
  with the previous published release. Every Monday it first reads only the
  source version, and stops when that snapshot is already published. It then
  opens a pull request that records the new copy in the source contract. On
  pull requests it is a dry run.
- `colmed check-source --json PATH` also writes the source version: the
  snapshot a download would make and each dataset's version. Metadata
  without `rowsUpdatedAt` is now a problem.
- `colmed accept` records the newest copy of each dataset as the accepted one
  in the source contract, when all four meet it. A copy that breaks the
  contract, or is older than the accepted one, is not accepted.
- `colmed release-notes FOLDER` prints the notes of a release: the rows of
  each table, the changes since the previous snapshot, the source versions,
  how to check the files, and the license.
- The data card (`docs/data-card.md`, shipped in every release) describes
  the release: source, license and attribution, files, how the tables fit
  together, every column with its type and meaning, the date notes, how to
  read each format, and known problems.
- `colmed search` with no release of its own downloads the newest published
  release: only the files a search needs, about 7 MB, each checked against
  its SHA-256, into the user's cache folder (`COLMED_CACHE` chooses another).
  Later searches use the copy and download only a newer snapshot. Without
  GitHub, the copy is used.
- The README of the product: what it is, the search with one command, the
  data releases, how it is made and tested, its limits and its licenses.
- The "Search with one command" workflow runs the README's search as a
  stranger would, on Linux, macOS and Windows, in an empty folder and with an
  empty cache, using the wheel built from each change
  (`scripts/readme_search.py`).
- The "Publish to PyPI" workflow publishes the package when a release named
  `v<version>` is published on GitHub, through PyPI's trusted publishing,
  then runs the README's search again with the package from PyPI.

### Removed

- The template's sample pipeline: `colmed run`, its sample CSV files and its
  CSV contract. The product checks its source with the source contract.

[Unreleased]: https://github.com/juandavidalvarez9/colombia-medicines-catalog/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/juandavidalvarez9/colombia-medicines-catalog/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/juandavidalvarez9/colombia-medicines-catalog/releases/tag/v1.0.0

# Data card

This card describes one release of the Colombian medicines catalog: the
Código Único de Medicamentos (CUM) that INVIMA publishes, split into tables
with one row per entity. Every release ships this card as `DATA_CARD.md`,
next to the data. A test checks that the tables below match the columns and
types of the release, so the card and the data cannot drift apart.

## Source

| | |
| --- | --- |
| Publisher | INVIMA, Instituto Nacional de Vigilancia de Medicamentos y Alimentos |
| Datasets | Four datasets on datos.gov.co, one per registration status: [vigentes](https://www.datos.gov.co/d/i7cb-raxc) (`i7cb-raxc`), [en trámite de renovación](https://www.datos.gov.co/d/vgr4-gemg) (`vgr4-gemg`), [vencidos](https://www.datos.gov.co/d/vwwf-4ftk) (`vwwf-4ftk`) and [otros estados](https://www.datos.gov.co/d/spzp-dfuc) (`spzp-dfuc`) |
| License | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Updated | Monthly. INVIMA replaces each dataset and keeps no history |
| This release | `manifest.json` names the snapshot date and the version of each dataset |

## License and attribution

The source is published under CC BY-SA 4.0, and so is this derived data. If
you share it or data made from it, credit INVIMA and this project, say what
you changed, and use the same license. For example:

> Source: INVIMA, Código Único de Medicamentos (datos.gov.co), CC BY-SA 4.0.
> Tables by colombia-medicines-catalog.

This is a summary, not legal advice: the license text is the reference.

## Files in a release

| File | What it holds |
| --- | --- |
| `cum.duckdb` | The seven tables in one DuckDB database |
| `<table>.parquet` | One Parquet file per table |
| `<table>.csv` | One CSV file per table |
| `cambios.parquet`, `cambios.csv` | What changed since the previous snapshot; also in `cum.duckdb`. Absent from a release without a previous snapshot |
| `manifest.json` | Snapshot date, previous snapshot date (`previous`), source versions, license, tables with their columns and row counts, and every file with its size and SHA-256 |
| `SHA256SUMS` | The checksums in the format `sha256sum -c` reads |
| `DATA_CARD.md` | This card |

The three formats hold the same rows. `colmed check-release <folder>` checks
a downloaded release against its manifest.

## How the tables fit together

INVIMA publishes one flat table per dataset. A row there repeats a
presentation once per combination of its ingredients, routes, ATC codes and
roles. Here each of those lists has its own table.

- A **registration** is one INVIMA file (`expediente`). Its key is
  `source_dataset` + `expediente`.
- A **presentation** is one package of a registration, the unit that gets a
  CUM code. Its key is `source_dataset` + `expediente` + `consecutivocum`.
- `titulares`, `composicion`, `vias`, `atc` and `roles` have one row per item
  of a presentation's list, under the presentation's key.

Every key starts with `source_dataset`, the id of the dataset the row comes
from, so the four datasets share the tables. In the snapshot of 2026-11-16 no
registration appears in more than one dataset.

To get the flat rows back, join the tables on their keys:

```sql
SELECT *
FROM presentaciones
JOIN registros USING (source_dataset, expediente)
JOIN composicion USING (source_dataset, expediente, consecutivocum)
JOIN vias USING (source_dataset, expediente, consecutivocum)
JOIN atc USING (source_dataset, expediente, consecutivocum)
JOIN roles USING (source_dataset, expediente, consecutivocum);
```

The normalization checks on every run that this join gives back exactly the
clean rows. The holder name is the one exception: see `titulares`.

## Tables

INVIMA documents one of the 29 source columns. The meanings below are this
project's, written from the values and their use; read them as such. Column
names are the source's.

### `registros`

One row per registration.

| Column | Type | Meaning |
| --- | --- | --- |
| `source_dataset` | VARCHAR | Dataset the row comes from: `i7cb-raxc`, `vgr4-gemg`, `vwwf-4ftk` or `spzp-dfuc` |
| `expediente` | VARCHAR | INVIMA file number of the registration |
| `expedientecum` | VARCHAR | File number used in the CUM code. Equal to `expediente` except in a few registrations, where `expediente` has extra digits |
| `fechaexpedicion` | DATE | Date the registration was issued |
| `fechaexpedicion_note` | VARCHAR | Why `fechaexpedicion` is empty or worth a second look; see "Dates and their notes" |
| `fechavencimiento` | DATE | Date the registration expires |
| `fechavencimiento_note` | VARCHAR | Why `fechavencimiento` is empty or worth a second look |
| `estadoregistro` | VARCHAR | Status of the registration, such as `Vigente`, `Vencido` or `En tramite renov` |
| `concentracion` | VARCHAR | One-letter code (A, B, C, D, E, F or S). INVIMA does not publish its meaning |
| `formafarmaceutica` | VARCHAR | Dosage form, such as `TABLETA RECUBIERTA` |
| `modalidad` | VARCHAR | What the registration allows, such as `FABRICAR Y VENDER` or `IMPORTAR Y VENDER` |

### `presentaciones`

One row per presentation.

| Column | Type | Meaning |
| --- | --- | --- |
| `source_dataset` | VARCHAR | Dataset the row comes from |
| `expediente` | VARCHAR | File number of the registration |
| `consecutivocum` | VARCHAR | Number of the presentation within the registration. The CUM code is `expedientecum`-`consecutivocum` |
| `producto` | VARCHAR | Product name. It belongs to the presentation: one registration can cover several strengths |
| `registrosanitario` | VARCHAR | Registration number, such as `INVIMA 2021M-0020448`, written as INVIMA publishes it |
| `cantidadcum` | VARCHAR | Quantity in the package, in `unidad`. Text, as published |
| `descripcioncomercial` | VARCHAR | Description of the package |
| `estadocum` | VARCHAR | Status of the CUM code: `Activo` or `Inactivo` |
| `fechaactivo` | DATE | Date the CUM code became active |
| `fechaactivo_note` | VARCHAR | Why `fechaactivo` is empty or worth a second look |
| `fechainactivo` | DATE | Date the CUM code became inactive |
| `fechainactivo_note` | VARCHAR | Why `fechainactivo` is empty or worth a second look |
| `muestramedica` | VARCHAR | Whether the presentation is a medical sample: `Si` or `No` |
| `unidad` | VARCHAR | Unit of `cantidadcum`, such as `U` or `ml` |
| `ium` | VARCHAR | Identificador Único de Medicamento. Often empty |

### `titulares`

One row per holder name of a presentation.

| Column | Type | Meaning |
| --- | --- | --- |
| `source_dataset` | VARCHAR | Dataset the row comes from |
| `expediente` | VARCHAR | File number of the registration |
| `consecutivocum` | VARCHAR | Number of the presentation |
| `titular` | VARCHAR | Holder of the registration |

A few presentations have two holder names (475 in the snapshot of
2026-11-16). The source pairs them with its rows without a pattern, so this
table keeps both names but not which flat row carried each.

### `composicion`

One row per active ingredient of a presentation.

| Column | Type | Meaning |
| --- | --- | --- |
| `source_dataset` | VARCHAR | Dataset the row comes from |
| `expediente` | VARCHAR | File number of the registration |
| `consecutivocum` | VARCHAR | Number of the presentation |
| `principioactivo` | VARCHAR | Active ingredient, as written by INVIMA |
| `cantidad` | VARCHAR | Amount of the ingredient, in `unidadmedida`. Text, as published |
| `unidadmedida` | VARCHAR | Unit of `cantidad`, such as `mg` |
| `unidadreferencia` | VARCHAR | What the amount refers to, such as `TABLETA` or `100 ML` |

### `vias`

One row per route of administration of a presentation.

| Column | Type | Meaning |
| --- | --- | --- |
| `source_dataset` | VARCHAR | Dataset the row comes from |
| `expediente` | VARCHAR | File number of the registration |
| `consecutivocum` | VARCHAR | Number of the presentation |
| `viaadministracion` | VARCHAR | Route of administration, such as `ORAL` |

### `atc`

One row per ATC code of a presentation.

| Column | Type | Meaning |
| --- | --- | --- |
| `source_dataset` | VARCHAR | Dataset the row comes from |
| `expediente` | VARCHAR | File number of the registration |
| `consecutivocum` | VARCHAR | Number of the presentation |
| `atc` | VARCHAR | ATC code, such as `N02BA01` |
| `descripcionatc` | VARCHAR | Name of the ATC code, as written by INVIMA |

### `roles`

One row per company role in a presentation.

| Column | Type | Meaning |
| --- | --- | --- |
| `source_dataset` | VARCHAR | Dataset the row comes from |
| `expediente` | VARCHAR | File number of the registration |
| `consecutivocum` | VARCHAR | Number of the presentation |
| `nombrerol` | VARCHAR | Company name |
| `tiporol` | VARCHAR | What the company does, such as `FABRICANTE` or `IMPORTADOR` |

### `cambios`

One row per change since the previous snapshot, named in `previous` in
`manifest.json`.

| Column | Type | Meaning |
| --- | --- | --- |
| `tabla` | VARCHAR | Table the change is in |
| `expediente` | VARCHAR | File number of the registration |
| `consecutivocum` | VARCHAR | Number of the presentation; empty for `registros` |
| `cambio` | VARCHAR | `alta` (it appears), `baja` (it disappears) or `modificacion` (it changed) |
| `columna` | VARCHAR | For a `modificacion` in `registros` or `presentaciones`, the column that changed; empty otherwise |
| `antes` | VARCHAR | Value before, as text; for a list, the whole list as a JSON array of its items |
| `despues` | VARCHAR | Value after, written the same way |

How to read it:

- A registration is recognised by `expediente` and a presentation by
  `expediente` + `consecutivocum`, whatever dataset they are in. A
  registration that moves from vigentes to vencidos is a `modificacion` of
  `source_dataset` and of `estadoregistro`, not a `baja` and an `alta`.
- `registros` and `presentaciones` have `alta`, `baja` and one
  `modificacion` row per changed column. The lists (`titulares`,
  `composicion`, `vias`, `atc`, `roles`) have one `modificacion` row per
  presentation, present in both snapshots, whose list changed. The lists of
  a presentation that appears or disappears are not repeated here.
- Dates are written as `2031-01-01`. The `_note` columns are not compared:
  a note that changes while its date does not is not a change of the data.

## Dates and their notes

Dates are written as `2021-10-27`. Next to each date, a `_note` column says
why the date is empty, or why it deserves a second look:

- `empty`: the source has no date.
- `fill value <date>`: the source has a placeholder, such as `3000-01-01` or
  `1900-01-01`. Any date before 1901 or after 2199 counts as one. The date is
  left empty.
- `unreadable: <text>`: the source text is not a date. The date is left
  empty, and the note keeps the text.
- `possible migration date`: `1999-01-01` as the issue date, or `2006-11-10`
  as the activation date. These dates are kept, but they are so frequent that
  they probably mark when records were loaded, not the real event.

An empty note means the date is as published.

## Reading the files

- **DuckDB**: `cum.duckdb` opens in DuckDB 1.0 or newer. It was tested with
  1.0.0, 1.1.3, 1.2.2, 1.3.2, 1.4.1 and 2.0.1. The tables declare no keys:
  the keys are the ones listed above, and the normalization guarantees one
  row per key in `registros` and `presentaciones`.
- **Parquet**: any recent reader (DuckDB, pandas with PyArrow, Polars, R
  arrow).
- **CSV**: UTF-8 without a byte order mark, comma-separated, with a header
  row. Text with a comma, quote or line break is quoted. An empty field is a
  null; `""` is empty text. Excel set to Spanish expects semicolons, so do
  not open the file with a double click: use Data > From Text/CSV, choose
  UTF-8 and comma. Every column but the dates is text, so codes keep their
  leading zeros as long as you import them as text.

## Known problems and bias

- **Only what INVIMA publishes.** A registration absent from the four
  datasets is absent here. History starts with the first snapshot this
  project kept.
- **Values are kept as published.** Spelling variants stay: units such as
  `mg`, `mg.` and `MG`, or `UI`, `IU` and `U.I.`; ingredient names written in
  many ways; leading and trailing spaces in a few descriptions. Unifying
  ingredient names is a separate product.
- **`æg` is almost certainly `µg` damaged at the source.** It appears in
  `unidad` and `unidadmedida` and is kept as published.
- **Numbers are text.** `cantidadcum` and `cantidad` keep the source text, so
  they need converting before arithmetic.
- **`concentracion` is an unexplained code.** It is published as is until
  INVIMA documents it.
- **Registration numbers may be spelled two ways** in one registration (one
  case in vencidos: `M-008476 R1` and `INVIMA M-008476-R1`). That is why
  `registrosanitario` lives in `presentaciones`.
- **Holder names lose their pairing** in the few presentations with two of
  them; see `titulares`.
- **Inactive presentations inside active registrations.** `estadoregistro`
  and `estadocum` are separate: a valid registration can have inactive CUM
  codes.

## How to refresh it

From the project folder:

```sh
uv run colmed download
uv run colmed clean
uv run colmed normalize
uv run colmed export
```

`colmed export` writes the release to `data/release/<snapshot date>/` and
checks it before keeping it. `colmed export --previous <folder>`, given the
previous release or normalized snapshot, also writes `cambios`.

The project's "Data release" workflow does this on GitHub every Monday, and
publishes each new snapshot as a GitHub release named `data-<snapshot date>`.
When the source has not changed since the last published snapshot, it
publishes nothing. Each release is compared with the previous one, so its
`cambios` lists what changed since then.

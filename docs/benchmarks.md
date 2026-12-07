# Scale measurements

This file is written by `uv run poe bench`, from the raw copy that
`uv run colmed download` saves. Do not edit it by hand.

| Scale | Source rows | Raw copy |
| --- | --- | --- |
| 1x | 427,645 | 369.8 MB |
| 10x | 4,276,450 | 3,755.0 MB |

10 times the rows took 8.7 times the time. The largest peak memory of a stage went from
1,781.2 MB to 12,900.4 MB.

## Time

Median of 3 runs per stage.

| Stage | 1x | 10x | 10x / 1x |
| --- | --- | --- | --- |
| clean | 8.98 s | 69.93 s | 7.8 |
| normalize | 5.84 s | 57.09 s | 9.8 |
| export | 7.83 s | 68.17 s | 8.7 |
| search | 1.07 s | 11.63 s | 10.9 |
| total | 23.72 s | 206.83 s | 8.7 |

## Peak memory

| Stage | 1x | 10x | 10x / 1x |
| --- | --- | --- | --- |
| clean | 483.0 MB | 3,224.4 MB | 6.7 |
| normalize | 1,565.2 MB | 12,900.4 MB | 8.2 |
| export | 1,781.2 MB | 12,661.2 MB | 7.1 |
| search | 422.8 MB | 3,000.3 MB | 7.1 |

## What each stage does

- **clean**: checks each raw copy against the source contract and cleans it,
  as `colmed clean` does.
- **normalize**: splits the clean rows into the seven tables and checks that
  they rebuild every row, as `colmed normalize` does.
- **export**: writes the release in DuckDB, Parquet and CSV, compares the
  snapshot with itself as the previous one, so the comparison runs at full
  cost, and checks the release, as `colmed export --previous` does.
- **search**: searches "acetaminofen 500" in the release, as `colmed search` does.

## How it was measured

- Date: 2026-12-07
- Machine: Linux 7.0.0-1020-azure, x86_64, 4 CPU cores, 15.6 GB of memory
- Software: Python 3.12.16, DuckDB 2.0.1
- Source: the four CUM datasets as published on 2026-11-16.
- 10x is the real raw copy 10 times over. Each copy after the first
  renames every registration, so it adds its own registrations and the tables
  keep their shape. Building it is not counted.
- Downloading is not measured: it depends on the network and on datos.gov.co.
- The source contract stops a run when the rows change by more than 10%. The
  benchmark allows up to 10 times, which the larger copy needs.
- Each stage at each scale runs in a new Python process. Peak memory is the
  highest figure the operating system recorded for that process, with Python
  and DuckDB included.

## Limits

- The larger copy repeats the same products, so the search finds 10 times
  the matches and the data compresses as well as the real data. A catalog
  10 times larger would have more variety.
- These are a few runs on one machine. Expect the numbers to move between
  runs and between machines. Compare the ratios, not the exact values.
- DuckDB gets no memory limit here, so it may use up to 80% of the machine's
  memory; peak memory depends on the machine as much as on the data.

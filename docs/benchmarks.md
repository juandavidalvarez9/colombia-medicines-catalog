# Scale measurements

This file is written by `uv run poe bench`, from the raw copy that
`uv run colmed download` saves. Do not edit it by hand.

| Scale | Source rows | Raw copy |
| --- | --- | --- |
| 1x | 427,645 | 369.8 MB |
| 10x | 4,276,450 | 3,755.0 MB |

10 times the rows took 8.4 times the time. The largest peak memory of a stage went from
1,797.9 MB to 12,874.1 MB.

## Time

Median of 3 runs per stage.

| Stage | 1x | 10x | 10x / 1x |
| --- | --- | --- | --- |
| clean | 8.92 s | 64.98 s | 7.3 |
| normalize | 5.71 s | 52.40 s | 9.2 |
| export | 8.35 s | 73.46 s | 8.8 |
| search | 1.02 s | 10.82 s | 10.7 |
| total | 23.99 s | 201.66 s | 8.4 |

## Peak memory

| Stage | 1x | 10x | 10x / 1x |
| --- | --- | --- | --- |
| clean | 462.2 MB | 3,071.2 MB | 6.6 |
| normalize | 1,580.9 MB | 12,874.1 MB | 8.1 |
| export | 1,797.9 MB | 12,675.3 MB | 7.1 |
| search | 425.1 MB | 3,006.1 MB | 7.1 |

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

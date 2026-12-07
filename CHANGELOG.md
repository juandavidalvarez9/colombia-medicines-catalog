# Changelog

All notable changes to this project are listed here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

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
  downloaded copy against it, without the network: unchanged files, the
  same columns and types, no other fields in the rows, and a row count
  within 10% of the accepted one. The "Source download" workflow runs it.

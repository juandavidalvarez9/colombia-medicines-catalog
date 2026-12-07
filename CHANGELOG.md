# Changelog

All notable changes to this project are listed here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Project started from the data product template.
- `colmed check-source` reads the metadata and a first page of each of the
  four CUM datasets on datos.gov.co, and reports what looks wrong. The
  "Source check" workflow runs it from GitHub's servers.
- `colmed download` saves a full copy of the four CUM datasets, page by page,
  exactly as datos.gov.co sends them, with a manifest of rows and SHA-256 per
  page. It retries rate limits, server errors and cut connections, resumes
  where a stopped run ended, and fails if the rows do not add up to the
  source's count or the source changes during the download. The
  "Source download" workflow runs it from GitHub's servers.

### Fixed

- `colmed check-source` reports a connection cut in the middle of an answer
  instead of crashing.

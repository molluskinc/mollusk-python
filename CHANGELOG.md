# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [0.1.0] - unreleased

### Added
- `mollusk.Client`: forward geocode (one line or parts, candidate ids), reverse geocode (with `inside_parcel`),
  bulk forward and reverse (up to 1,000 items), parcel boundary and buildings, batch file jobs (create, upload,
  start, get, list, cancel, delete files, results and download with sha256 check, wait, run), usage, plans and
  version: every operation of API v1.
- Typed dataclass results for every response schema; unknown fields are kept in `raw`.
- One exception class per documented error code; retries with backoff on 429 and 5xx honouring `Retry-After`.
- `mollusk` command: `geocode`, `reverse`, `parcel`, `usage`, `plans`, `version`, `batch` (a CSV through the bulk
  API, chunked to the key's rate, resumable) and `jobs` (batch file jobs). Table or JSON output.
- Contract tests against the vendored API spec, and `scripts/refresh_spec.py` to update it.

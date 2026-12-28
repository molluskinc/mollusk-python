# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- `h3` on `Answer` (forward, candidate and reverse answers with a point): the H3 resolution-15 cell as 15
  lower-case hex digits, `None` without a point. `mollusk batch` writes it as a new last column (`geo_h3`), so an
  output started by an earlier version cannot be continued with `--resume`; the table output shows it too.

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
- `TestKeyNotAllowedError` (400 `test_key_not_allowed`); `source_id` on answers and parcels (some service
  accounts only); a 503 `not_ready` waits its `Retry-After`, a 503 `not_available` is not retried.
- Batch uploads of large files in resumable parts.
- Contract tests against the vendored API spec, and `scripts/refresh_spec.py` to update it.

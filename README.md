# mollusk

The official Python client and command line for [Mollusk Geocoder](https://geocoder.mollusk.io): US addresses to
points, points to addresses, one at a time, up to 1,000 in one call, or in CSV files of millions of rows.

- Typed results (dataclasses), one exception class per error code.
- Retries with backoff on 429 and 5xx, honouring `Retry-After`; timeouts on every call.
- A `mollusk` command for single lookups and for streaming a CSV through the bulk API, resumable.
- One dependency (`httpx`). Python 3.9 to 3.13.

## Quickstart

1. Sign up free at **https://accounts.mollusk.io** and create an API key.
2. Install the package and set the key:

   ```sh
   pip install mollusk
   export MOLLUSK_API_KEY=mgk_live_...
   ```

3. Geocode:

   ```python
   import mollusk

   r = mollusk.Client().geocode("1600 Pennsylvania Ave NW, Washington, DC 20500")
   print(r.result.code, r.result.lat, r.result.lon)
   ```

A test key (`mgk_test_...`) answers from sample data in an invented state, ZZ
(`"10 Main St, Springfield, ZZ 00001"`), and is never counted.

## The client

```python
from mollusk import Client

client = Client()  # key from MOLLUSK_API_KEY, or Client(api_key="mgk_live_...")

# One address: a single line, or its parts
r = client.geocode("10 Main St, Springfield, ZZ 00001")
r = client.geocode(street="10 Main St", city="Springfield", state="ZZ")
a = r.result
a.code  # OK, APPROXIMATE, AMBIGUOUS, NO_MATCH, UNSUPPORTED or BAD_ADDRESS
a.accuracy  # rooftop, address_point, parcel, range, street, zip, city
a.lat, a.lon, a.confidence, a.address.formatted, a.parcel_id, a.notes, a.corrections

# AMBIGUOUS lists candidates; geocode the one you mean
if a.code == "AMBIGUOUS":
    r = client.geocode(candidate_id=a.candidates[0].candidate_id)

# Reverse
r = client.reverse(38.8977, -77.0365)
r = client.reverse(38.8977, -77.0365, inside_parcel=True)

# Up to 1,000 at once; results come back in order, each with your id
bulk = client.geocode_bulk(
    ["10 Main St, Springfield, ZZ 00001", {"id": "row-2", "street": "12 Main St", "state": "ZZ"}]
)
for item in bulk.results:
    print(item.id, item.error or item.result.code)
bulk = client.reverse_bulk([(38.8977, -77.0365), (40.7484, -73.9857)])

# The parcel behind an answer: boundary (GeoJSON) and building outlines
p = client.parcel(a.parcel_id).parcel

# Account and service
client.usage()  # records used and left this month
client.plans()  # the price list (no key needed)
client.version()  # code and data version (no key needed)
```

Every answer carries `data_version`, `code_version` and `attribution`. Show the attribution wherever you show or
resell results. The limit headers of the last counted call are on `response.rate_limit` and `client.last_rate_limit`
(`rate_limit`, `quota_limit`, `quota_remaining`, `quota_reset`).

The client sends addresses in a JSON body, never in the URL.

### Batch files

For large files the API answers a CSV of up to 10,000,000 rows within 24 hours:

```python
batch = client.run_batch("addresses.csv", "results.csv")  # create, upload, start, wait, download
```

or step by step: `create_batch`, `upload_batch_file`, `start_batch`, `get_batch` / `wait_for_batch`,
`batch_results` / `download_batch_results`, `cancel_batch`, `delete_batch_files`, `list_batches` / `iter_batches`.
`upload_batch_file` sends a file of up to 32 MiB in one PUT and a larger one in resumable parts
(`part_size=`), picking up after a failed part from what the upload session received. A batch file may hold only
the location columns (`address`, or `street`, `city`, `state`, `zip`, with `unit`,
`county` and `candidate_id`; for reverse, `lat` and `lon`). Test keys cannot make batches.

### Errors

Every API error raises a subclass of `mollusk.APIError` with `status`, `code`, `message` and `request_id`:

| Status | Code | Exception |
|:--|:--|:--|
| 400 | `bad_request` | `BadRequestError` |
| 400 | `test_key_not_allowed` (a test key on a batch endpoint) | `TestKeyNotAllowedError` (a `BadRequestError`) |
| 401 | `missing_key`, `invalid_key`, `expired_key` | `AuthenticationError` |
| 402 | `quota_exceeded`, `free_network_exhausted`, `payment_required` | `PaymentRequiredError` |
| 403 | `key_revoked` | `PermissionDeniedError` |
| 404 | `not_found` | `NotFoundError` |
| 405 | `method_not_allowed` | `MethodNotAllowedError` |
| 409 | `conflict` | `ConflictError` |
| 410 | `gone` | `GoneError` |
| 413 | `request_too_large` | `RequestTooLargeError` |
| 429 | `rate_limited` | `RateLimitError` (after the retries) |
| 500 | `internal` (also a 502 or 504 from the load balancer) | `InternalServerError` |
| 501 | `not_implemented` | `NotImplementedByServerError` |
| 503 | `not_ready`, `not_available` | `ServiceUnavailableError` |

Network failures raise `APIConnectionError` (`APITimeoutError` for timeouts). All of them derive from
`mollusk.MolluskError`. A NO_MATCH or AMBIGUOUS answer is not an error: it is a normal result with its `code`.

### Retries and timeouts

`Client(timeout=30.0, max_retries=3, max_retry_wait=120.0)`. A 429, and a 503 `not_ready` (the service is starting),
wait the server's `Retry-After`; 500, 502, 504, timeouts and connection errors back off exponentially with jitter.
A 503 `not_available` (test keys cannot be answered just now) is not retried. Creating, starting and cancelling a
batch are retried only when the server says it did not act (429, 503). Pass `http_client=httpx.Client(...)` for
proxies or custom transports.

## The command line

```sh
mollusk geocode "10 Main St, Springfield, ZZ 00001"
mollusk geocode --street "10 Main St" --state ZZ --json
mollusk geocode --candidate-id c1.ZZ.99001.main_20st.10.00001
mollusk reverse 38.8977 -77.0365 [--inside-parcel]
mollusk parcel 99001.12-0034
mollusk usage | plans | version
```

`--format table` (default) or `--format json` / `--json`. The key comes from `--api-key` or `MOLLUSK_API_KEY`.

### A CSV through the bulk API

```sh
mollusk batch in.csv -o out.csv --column address
mollusk batch in.csv -o out.csv --street-column street --city-column city --state-column state --zip-column zip
mollusk batch points.csv -o out.csv --reverse --lat-column lat --lon-column lng
mollusk batch in.csv -o out.csv --resume          # continue after a stop
```

It reads the file in chunks, keeps to the key's rate (from the `X-RateLimit-Limit` header), sends items that
were not answered in time again, and appends each chunk to the output as it is answered. The output has all your
columns plus `geo_code`, `geo_accuracy`, `geo_lat`, `geo_lon`, `geo_confidence`, `geo_formatted`, the address parts,
`geo_county_fips`, `geo_parcel_id`, `geo_notes`, `geo_candidates`, `geo_corrections`, `geo_error` and, last,
`geo_h3` (`--prefix` changes `geo_`). Each answered row is one record of your plan.

### Batch file jobs

```sh
mollusk jobs run addresses.csv -o results.csv          # create, upload, start, wait, download
mollusk jobs list | get ID | cancel ID | delete ID | download ID -o results.csv
mollusk jobs create --operation geocode ; mollusk jobs upload UPLOAD_URL file.csv ; mollusk jobs start ID
```

## Development

```sh
pip install -e '.[dev]'
ruff check . && ruff format --check . && mypy && pytest
python scripts/refresh_spec.py     # update spec/openapi.yaml from the live API, then run the tests
```

The tests never reach the network: every HTTP call goes to an in-process mock, and the mocked answers are
validated against the vendored API spec (`spec/openapi.yaml`) by `tests/test_contract.py`, which also fails when
the spec gains an operation or a field the client does not cover.

## License

MIT. See [LICENSE](LICENSE). API documentation: https://geocoder.mollusk.io/docs

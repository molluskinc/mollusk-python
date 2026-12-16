"""The synchronous client."""

from __future__ import annotations

import hashlib
import os
import random
import time
from pathlib import Path
from typing import (
    IO,
    Any,
    Callable,
    Dict,
    Iterable,
    Iterator,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    Union,
)
from urllib.parse import quote

import httpx

from ._errors import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    BatchFailedError,
    MissingAPIKeyError,
    MolluskError,
    error_for,
    parse_retry_after,
)
from ._models import (
    Batch,
    BatchList,
    BatchResults,
    BulkResponse,
    GeocodeResponse,
    ParcelResponse,
    PriceList,
    RateLimitInfo,
    Usage,
    Version,
)
from ._version import __version__

__all__ = ["Client", "DEFAULT_BASE_URL", "MAX_BULK_ITEMS"]

DEFAULT_BASE_URL = "https://geocoder.mollusk.io"
ENV_API_KEY = "MOLLUSK_API_KEY"
ENV_BASE_URL = "MOLLUSK_BASE_URL"
MAX_BULK_ITEMS = 1000
MAX_BULK_ID_CHARS = 128
UPLOAD_PART_UNIT = 256 * 1024
DEFAULT_UPLOAD_PART = 128 * UPLOAD_PART_UNIT  # 32 MiB

_GEOCODE_FIELDS = ("address", "street", "unit", "city", "county", "state", "zip", "candidate_id")
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
# Statuses that mean the request was not acted on, so even a non-idempotent call may be sent again.
_NOT_PROCESSED = frozenset({429, 503})

PathLike = Union[str, "os.PathLike[str]"]
GeocodeItem = Union[str, Mapping[str, Any]]
ReverseItem = Union[Tuple[float, float], Sequence[float], Mapping[str, Any]]


class Client:
    """A client of the Mollusk Geocoder API.

    >>> from mollusk import Client
    >>> client = Client()  # reads MOLLUSK_API_KEY
    >>> client.geocode("10 Main St, Springfield, ZZ 00001").result.lat

    Arguments:
        api_key: an API key (``mgk_live_...`` or ``mgk_test_...``). Default: the MOLLUSK_API_KEY variable.
        base_url: default https://geocoder.mollusk.io (or MOLLUSK_BASE_URL).
        timeout: seconds for each HTTP request (a float or an ``httpx.Timeout``).
        max_retries: how many times a call is sent again after 429, 5xx, a timeout or a connection error.
            429 waits the server's Retry-After; the others back off exponentially with jitter.
        max_retry_wait: the longest single wait in seconds; a Retry-After above it raises RateLimitError.
        http_client: an ``httpx.Client`` of your own (proxies, transports). Its base URL and headers are
            left as they are; the client adds its own headers to every request.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        timeout: Union[float, httpx.Timeout] = 30.0,
        max_retries: int = 3,
        max_retry_wait: float = 120.0,
        http_client: Optional[httpx.Client] = None,
        user_agent: Optional[str] = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get(ENV_API_KEY) or None
        self.base_url = (base_url or os.environ.get(ENV_BASE_URL) or DEFAULT_BASE_URL).rstrip("/")
        self.max_retries = max(0, int(max_retries))
        self.max_retry_wait = float(max_retry_wait)
        self.timeout = timeout
        self._owns_http = http_client is None
        self._http = http_client or httpx.Client(timeout=timeout)
        self._user_agent = user_agent or f"mollusk-python/{__version__}"
        self._sleep: Callable[[float], None] = time.sleep
        #: The limit headers of the last call that had them.
        self.last_rate_limit: Optional[RateLimitInfo] = None

    # -- lifecycle ---------------------------------------------------------------------------------------

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- forward and reverse -----------------------------------------------------------------------------

    def geocode(
        self,
        address: Optional[str] = None,
        *,
        street: Optional[str] = None,
        unit: Optional[str] = None,
        city: Optional[str] = None,
        county: Optional[str] = None,
        state: Optional[str] = None,
        zip: Optional[str] = None,
        candidate_id: Optional[str] = None,
    ) -> GeocodeResponse:
        """Geocode one address: the whole address in one line, or its parts. One record.

        Send ``address`` or ``street`` (not both), or ``zip``, ``city`` or ``candidate_id`` alone. An AMBIGUOUS
        answer lists candidates; call again with one's ``candidate_id``. The request goes as a JSON body
        (POST), so the address never appears in a URL.
        """
        body = _drop_none(
            address=address,
            street=street,
            unit=unit,
            city=city,
            county=county,
            state=state,
            zip=zip,
            candidate_id=candidate_id,
        )
        if not body:
            raise ValueError("geocode needs address, street, zip, city or candidate_id")
        if "address" in body and "street" in body:
            raise ValueError("send either address or street, not both")
        data, rl = self._request("POST", "/v1/geocode", json=body)
        return GeocodeResponse.from_dict(data, rl)

    def reverse(self, lat: float, lon: float, *, inside_parcel: bool = False) -> GeocodeResponse:
        """The address at a coordinate: the nearest address or street, or with ``inside_parcel`` the parcel's own
        address. One record."""
        body: Dict[str, Any] = {"lat": float(lat), "lon": float(lon)}
        if inside_parcel:
            body["inside_parcel"] = True
        data, rl = self._request("POST", "/v1/reverse", json=body)
        return GeocodeResponse.from_dict(data, rl)

    def geocode_bulk(self, items: Sequence[GeocodeItem]) -> BulkResponse:
        """Geocode up to 1,000 addresses in one call; results come back in the order sent.

        Each item is a one-line address string, or a mapping with the fields of :meth:`geocode` and an optional
        ``id`` (a string or a number) that comes back with its result. An item the single call would refuse
        gets its own ``bad_request`` error; ``not_answered`` and ``internal`` items can be sent again. Each item
        spends one call of the key's rate.
        """
        payload = [_geocode_item(i) for i in items]
        _check_bulk_size(len(payload))
        data, rl = self._request("POST", "/v1/geocode/bulk", json={"addresses": payload})
        return BulkResponse.from_dict(data, rl)

    def reverse_bulk(self, points: Sequence[ReverseItem], *, inside_parcel: Optional[bool] = None) -> BulkResponse:
        """Find the addresses at up to 1,000 points: (lat, lon) pairs, or mappings with lat, lon, an optional
        id and an optional inside_parcel. ``inside_parcel`` here applies to every point."""
        payload = [_reverse_item(p) for p in points]
        _check_bulk_size(len(payload))
        body: Dict[str, Any] = {"points": payload}
        if inside_parcel is not None:
            body["inside_parcel"] = bool(inside_parcel)
        data, rl = self._request("POST", "/v1/reverse/bulk", json=body)
        return BulkResponse.from_dict(data, rl)

    def parcel(self, parcel_id: str) -> ParcelResponse:
        """The boundary and the buildings of a parcel, by the parcel_id of an answer. One record."""
        data, rl = self._request("GET", "/v1/parcels/" + quote(parcel_id, safe=""))
        return ParcelResponse.from_dict(data, rl)

    # -- batch files -------------------------------------------------------------------------------------

    def create_batch(
        self,
        operation: str = "geocode",
        *,
        filename: Optional[str] = None,
        rows: Optional[int] = None,
        webhook_url: Optional[str] = None,
    ) -> Batch:
        """Create a batch (operation ``geocode`` or ``reverse``). The answer holds ``upload_url``: upload the CSV
        there with :meth:`upload_batch_file`, then :meth:`start_batch`. Test keys cannot make batches."""
        if operation not in ("geocode", "reverse"):
            raise ValueError("operation is geocode or reverse")
        body = _drop_none(operation=operation, filename=filename, rows=rows, webhook_url=webhook_url)
        data, _ = self._request("POST", "/v1/batches", json=body, idempotent=False)
        return Batch.from_dict(data)

    def upload_batch_file(
        self,
        upload: Union[Batch, str],
        file: Union[PathLike, IO[bytes]],
        *,
        part_size: int = DEFAULT_UPLOAD_PART,
    ) -> None:
        """Upload a CSV file to a batch's upload URL (no key is sent there). ``file`` is a path or a binary file.

        The upload URL is a resumable upload session. A file of at most ``part_size`` bytes goes up in one PUT; a
        larger file (from a path or a seekable file) goes up in parts of ``part_size`` (a multiple of 256 KiB),
        and a part that fails is resumed from what the session says arrived. The upload does not check the 5 GB
        limit: start_batch refuses a larger file.

        The input CSV may hold only the location columns: for geocode ``address``, or ``street``, ``city``,
        ``state``, ``zip``, with ``unit``, ``county`` and ``candidate_id``; for reverse ``lat`` and ``lon``.
        A file with any other column is refused when the batch starts.
        """
        url = upload.upload_url if isinstance(upload, Batch) else upload
        if not url:
            raise MolluskError("no upload_url: it is only in the answer to create_batch")
        if part_size <= 0 or part_size % UPLOAD_PART_UNIT:
            raise ValueError("part_size must be a positive multiple of 256 KiB")
        if isinstance(file, (str, os.PathLike)):
            with Path(file).open("rb") as fh:
                self._upload(url, fh, part_size)
        else:
            self._upload(url, file, part_size)

    def _upload(self, url: str, fh: IO[bytes], part_size: int) -> None:
        size: Optional[int] = None
        try:
            start = fh.tell()
            size = fh.seek(0, os.SEEK_END) - start
            fh.seek(start)
        except (OSError, AttributeError, ValueError):
            start = 0
        headers = {"Content-Type": "text/csv", "User-Agent": self._user_agent}
        if size is None or size <= part_size:
            data = fh.read()
            r = self._upload_put(url, data, headers)
            if r.status_code not in (200, 201):
                raise _upload_error(r)
            return
        sent = 0
        failures = 0
        while True:
            fh.seek(start + sent)
            data = fh.read(min(part_size, size - sent))
            end = sent + len(data) - 1
            h = dict(headers, **{"Content-Range": f"bytes {sent}-{end}/{size}"})
            try:
                r = self._upload_put(url, data, h)
            except APIConnectionError:
                failures += 1
                if failures > self.max_retries:
                    raise
                self._sleep(self._backoff(failures - 1))
                sent = self._upload_offset(url, size)
                continue
            if r.status_code in (200, 201):
                return
            if r.status_code == 308:
                sent = _range_end(r.headers.get("range"))
                failures = 0
                continue
            if r.status_code in (429, 500, 502, 503, 504) and failures < self.max_retries:
                failures += 1
                self._sleep(self._backoff(failures - 1))
                sent = self._upload_offset(url, size)
                continue
            raise _upload_error(r)

    def _upload_put(self, url: str, data: bytes, headers: Dict[str, str]) -> httpx.Response:
        try:
            return self._http.put(url, content=data, headers=headers)
        except httpx.TimeoutException as e:
            raise APITimeoutError(f"upload timed out: {e}") from e
        except httpx.TransportError as e:
            raise APIConnectionError(f"upload failed: {e}") from e

    def _upload_offset(self, url: str, size: int) -> int:
        """Ask the upload session how many bytes arrived (an empty PUT with Content-Range: bytes */SIZE)."""
        r = self._upload_put(url, b"", {"Content-Range": f"bytes */{size}", "User-Agent": self._user_agent})
        if r.status_code in (200, 201):
            return size
        if r.status_code == 308:
            return _range_end(r.headers.get("range"))
        raise _upload_error(r)

    def start_batch(self, batch_id: str) -> Batch:
        """The upload is complete: count the rows, check the quota and start. The 24 hours start now."""
        data, _ = self._request("POST", f"/v1/batches/{_seg(batch_id)}/start", idempotent=False)
        return Batch.from_dict(data)

    def get_batch(self, batch_id: str) -> Batch:
        data, _ = self._request("GET", f"/v1/batches/{_seg(batch_id)}")
        return Batch.from_dict(data)

    def list_batches(self, *, limit: Optional[int] = None, cursor: Optional[str] = None) -> BatchList:
        """One page of batches, newest first (limit 1 to 100, default 20)."""
        params = _drop_none(limit=limit, cursor=cursor)
        data, _ = self._request("GET", "/v1/batches", params=params)
        return BatchList.from_dict(data)

    def iter_batches(self, *, page_size: Optional[int] = None) -> Iterator[Batch]:
        """Every batch, newest first, page by page."""
        cursor: Optional[str] = None
        while True:
            page = self.list_batches(limit=page_size, cursor=cursor)
            yield from page.batches
            if not page.next_cursor:
                return
            cursor = page.next_cursor

    def cancel_batch(self, batch_id: str) -> Batch:
        """Stop a batch; it leaves no result file and counts nothing. A finished batch answers 409."""
        data, _ = self._request("POST", f"/v1/batches/{_seg(batch_id)}/cancel", idempotent=False)
        return Batch.from_dict(data)

    def delete_batch_files(self, batch_id: str) -> Batch:
        """Delete a finished batch's input and result files now (otherwise 7 days after they were written)."""
        data, _ = self._request("DELETE", f"/v1/batches/{_seg(batch_id)}")
        return Batch.from_dict(data)

    def batch_results(self, batch_id: str) -> BatchResults:
        """A signed URL (valid one hour) for a succeeded batch's result CSV."""
        data, _ = self._request("GET", f"/v1/batches/{_seg(batch_id)}/results")
        return BatchResults.from_dict(data)

    def download_batch_results(self, batch_id: str, dest: PathLike, *, verify: bool = True) -> BatchResults:
        """Download a succeeded batch's result CSV to ``dest``, checking its sha256 when the API gives one."""
        res = self.batch_results(batch_id)
        tmp = Path(str(dest) + ".part")
        digest = hashlib.sha256()
        try:
            with self._http.stream("GET", res.download_url, headers={"User-Agent": self._user_agent}) as r:
                if r.status_code >= 400:
                    raise APIError(
                        "the result download was refused", status=r.status_code, code=None, headers=r.headers
                    )
                with tmp.open("wb") as out:
                    for chunk in r.iter_bytes():
                        digest.update(chunk)
                        out.write(chunk)
        except httpx.TransportError as e:
            tmp.unlink(missing_ok=True)
            raise APIConnectionError(f"result download failed: {e}") from e
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        if verify and res.sha256 and digest.hexdigest() != res.sha256:
            tmp.unlink()
            raise MolluskError("the result file's sha256 does not match the API's; download it again")
        os.replace(tmp, dest)
        return res

    def wait_for_batch(
        self,
        batch_id: str,
        *,
        poll_interval: float = 10.0,
        timeout: Optional[float] = None,
        on_poll: Optional[Callable[[Batch], None]] = None,
    ) -> Batch:
        """Poll a batch until its state is final; return it. Raises TimeoutError after ``timeout`` seconds."""
        start = time.monotonic()
        while True:
            b = self.get_batch(batch_id)
            if on_poll is not None:
                on_poll(b)
            if b.done:
                return b
            if timeout is not None and time.monotonic() - start > timeout:
                raise TimeoutError(f"batch {batch_id} is still {b.state} after {timeout} s")
            self._sleep(poll_interval)

    def run_batch(
        self,
        input_path: PathLike,
        output_path: PathLike,
        *,
        operation: str = "geocode",
        poll_interval: float = 10.0,
        timeout: Optional[float] = None,
        on_poll: Optional[Callable[[Batch], None]] = None,
    ) -> Batch:
        """Create, upload, start, wait and download in one call. Raises BatchFailedError unless it succeeds."""
        b = self.create_batch(operation, filename=Path(input_path).name[:120])
        self.upload_batch_file(b, input_path)
        self.start_batch(b.batch_id)
        b = self.wait_for_batch(b.batch_id, poll_interval=poll_interval, timeout=timeout, on_poll=on_poll)
        if b.state != "succeeded":
            raise BatchFailedError(f"batch {b.batch_id} ended {b.state}: {b.error or ''}".rstrip(": "), b)
        self.download_batch_results(b.batch_id, output_path)
        return b

    # -- account and service -----------------------------------------------------------------------------

    def usage(self) -> Usage:
        """Records used this month (not counted, not rate limited)."""
        data, _ = self._request("GET", "/v1/usage")
        return Usage.from_dict(data)

    def plans(self) -> PriceList:
        """The price list. No key needed."""
        data, _ = self._request("GET", "/v1/plans", auth=False)
        return PriceList.from_dict(data)

    def version(self) -> Version:
        """Code and data version. No key needed."""
        data, _ = self._request("GET", "/v1/version", auth=False)
        return Version.from_dict(data)

    # -- transport ---------------------------------------------------------------------------------------

    def _headers(self, auth: bool) -> Dict[str, str]:
        h = {"User-Agent": self._user_agent, "Accept": "application/json"}
        if auth:
            if not self.api_key:
                raise MissingAPIKeyError(
                    f"no API key: pass api_key= or set {ENV_API_KEY} (a free key: https://accounts.mollusk.io)"
                )
            h["Authorization"] = f"Bearer {self.api_key}"
        elif self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _backoff(self, attempt: int) -> float:
        return min(8.0, 0.5 * (2**attempt)) * (0.5 + random.random() / 2)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Optional[Mapping[str, Any]] = None,
        auth: bool = True,
        idempotent: bool = True,
    ) -> Tuple[Dict[str, Any], RateLimitInfo]:
        headers = self._headers(auth)
        url = self.base_url + path
        attempt = 0
        while True:
            try:
                r = self._http.request(method, url, json=json, params=params, headers=headers)
            except httpx.TimeoutException as e:
                if idempotent and attempt < self.max_retries:
                    self._sleep(self._backoff(attempt))
                    attempt += 1
                    continue
                raise APITimeoutError(f"{method} {path} timed out: {e}") from e
            except httpx.TransportError as e:
                if idempotent and attempt < self.max_retries:
                    self._sleep(self._backoff(attempt))
                    attempt += 1
                    continue
                raise APIConnectionError(f"{method} {path} failed: {e}") from e

            rl = RateLimitInfo.from_headers(r.headers)
            if rl.rate_limit is not None or rl.quota_limit is not None:
                self.last_rate_limit = rl

            if r.status_code < 400:
                try:
                    data = r.json()
                except ValueError as e:
                    raise APIError(
                        "the answer was not JSON", status=r.status_code, request_id=rl.request_id, headers=r.headers
                    ) from e
                return data, rl

            retryable = r.status_code in _RETRY_STATUSES and (idempotent or r.status_code in _NOT_PROCESSED)
            if retryable and r.status_code == 503 and _error_code(r) == "not_available":
                retryable = False  # test keys cannot be answered just now; waiting does not help
            if retryable and attempt < self.max_retries:
                wait = parse_retry_after(r.headers.get("retry-after"))
                if wait is None:
                    wait = self._backoff(attempt)
                if wait <= self.max_retry_wait:
                    self._sleep(wait)
                    attempt += 1
                    continue
            raise _api_error(r)


def _error_code(r: httpx.Response) -> Optional[str]:
    try:
        err = r.json().get("error")
        return str(err.get("code")) if isinstance(err, dict) else None
    except (ValueError, AttributeError):
        return None


def _api_error(r: httpx.Response) -> APIError:
    code: Optional[str] = None
    message = r.reason_phrase or f"HTTP {r.status_code}"
    request_id = r.headers.get("x-request-id")
    try:
        body = r.json()
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            code = err.get("code") or None
            message = err.get("message") or message
            request_id = err.get("request_id") or request_id
    except ValueError:
        pass
    return error_for(r.status_code, code, message, request_id, r.headers)


def _upload_error(r: httpx.Response) -> APIError:
    return APIError(f"the upload was refused: {r.text[:200]}", status=r.status_code, code=None, headers=r.headers)


def _range_end(value: Optional[str]) -> int:
    """The next byte to send after a 308: its Range header is "bytes=0-N", or absent when nothing arrived."""
    if not value or "-" not in value:
        return 0
    return int(value.rsplit("-", 1)[1]) + 1


def _drop_none(**kw: Any) -> Dict[str, Any]:
    return {k: v for k, v in kw.items() if v is not None}


def _seg(s: str) -> str:
    return quote(str(s), safe="")


def _check_bulk_size(n: int) -> None:
    if n == 0:
        raise ValueError("a bulk call needs at least one item")
    if n > MAX_BULK_ITEMS:
        raise ValueError(f"a bulk call takes at most {MAX_BULK_ITEMS} items; got {n} (see mollusk.chunked)")


def _check_id(item: Mapping[str, Any]) -> None:
    rid = item.get("id")
    if rid is None:
        return
    if isinstance(rid, bool) or not isinstance(rid, (str, int, float)):
        raise ValueError("a bulk id is a string or a number")
    if len(str(rid)) > MAX_BULK_ID_CHARS:
        raise ValueError(f"a bulk id is at most {MAX_BULK_ID_CHARS} characters")


def _geocode_item(item: GeocodeItem) -> Dict[str, Any]:
    if isinstance(item, str):
        return {"address": item}
    out = {k: v for k, v in item.items() if v is not None and v != ""}
    unknown = set(out) - set(_GEOCODE_FIELDS) - {"id"}
    if unknown:
        raise ValueError(f"unknown field(s) in a bulk item: {', '.join(sorted(unknown))}")
    _check_id(out)
    return out


def _reverse_item(item: ReverseItem) -> Dict[str, Any]:
    if isinstance(item, Mapping):
        out = {k: v for k, v in item.items() if v is not None}
        unknown = set(out) - {"id", "lat", "lon", "inside_parcel"}
        if unknown:
            raise ValueError(f"unknown field(s) in a bulk point: {', '.join(sorted(unknown))}")
        _check_id(out)
        return out
    lat, lon = item
    return {"lat": float(lat), "lon": float(lon)}


def chunked(items: Iterable[Any], size: int = MAX_BULK_ITEMS) -> Iterator[List[Any]]:
    """Split an iterable into lists of at most ``size`` items, for the bulk calls."""
    if size < 1:
        raise ValueError("size must be at least 1")
    buf: List[Any] = []
    for it in items:
        buf.append(it)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf

"""The ``mollusk`` command line."""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import os
import sys
import time
from dataclasses import asdict, is_dataclass
from typing import IO, Any, Callable, Dict, Iterator, List, Optional, Sequence, TextIO, Tuple

from ._client import MAX_BULK_ITEMS, Client
from ._errors import APIError, MolluskError
from ._models import Answer, Batch, BulkItem, BulkResponse, GeocodeResponse
from ._version import __version__

GEOCODE_PARTS = ("street", "unit", "city", "county", "state", "zip", "candidate_id")
BATCH_INPUT_COLUMNS = {
    "geocode": {"address", "street", "unit", "city", "county", "state", "zip", "candidate_id"},
    "reverse": {"lat", "lon"},
}
RESULT_COLUMNS = (
    "code",
    "accuracy",
    "lat",
    "lon",
    "confidence",
    "formatted",
    "house_number",
    "street",
    "unit",
    "city",
    "state",
    "zip",
    "county_fips",
    "parcel_id",
    "mollusk_parcel_id",
    "parcels_parcel_id",
    "distance_m",
    "notes",
    "candidates",
    "corrections",
    "error",
    "source_id",
    "h3",
)
# How many times an item that was not answered in time (not_answered, internal) is sent again.
ITEM_RESENDS = 2


def _json_default(o: Any) -> Any:
    if hasattr(o, "isoformat"):
        return o.isoformat()
    raise TypeError(type(o).__name__)


def _dump(obj: Any, out: TextIO) -> None:
    if is_dataclass(obj) and not isinstance(obj, type):
        raw = getattr(obj, "raw", None)
        obj = raw if raw else asdict(obj)
    json.dump(obj, out, indent=2, default=_json_default)
    out.write("\n")


def _kv(rows: Sequence[Tuple[str, Any]], out: TextIO) -> None:
    rows = [(k, v) for k, v in rows if v not in (None, "", [])]
    width = max((len(k) for k, _ in rows), default=0)
    for k, v in rows:
        out.write(f"{k.ljust(width)}  {v}\n")


def _print_answer(resp: GeocodeResponse, out: TextIO) -> None:
    a = resp.result
    _kv(
        [
            ("code", a.code),
            ("accuracy", a.accuracy),
            ("lat, lon", f"{a.lat}, {a.lon}" if a.lat is not None else None),
            ("confidence", a.confidence),
            ("address", a.address.formatted if a.address else None),
            ("county_fips", a.county_fips),
            ("parcel_id", a.parcel_id),
            ("mollusk_parcel_id", a.mollusk_parcel_id),
            ("distance_m", a.distance_m),
            ("spread_m", a.spread_m),
            ("notes", ", ".join(a.notes)),
            ("corrections", "; ".join(f"{c.field}: {c.from_} -> {c.to}" for c in a.corrections)),
            ("h3", a.h3),
        ],
        out,
    )
    if a.candidates:
        out.write("\ncandidates (geocode again with --candidate-id):\n")
        w = max(len(c.candidate_id) for c in a.candidates)
        for c in a.candidates:
            fmt = c.address.formatted or ""
            out.write(f"  {c.candidate_id.ljust(w)}  {c.accuracy:<13}  {fmt}\n")
    out.write(f"\ndata {resp.data_version}, request {resp.request_id}\n")
    out.write("attribution: " + "; ".join(resp.attribution) + "\n")


def _client(args: argparse.Namespace) -> Client:
    return Client(
        api_key=args.api_key,
        base_url=args.base_url,
        timeout=args.timeout,
        max_retries=args.max_retries,
    )


# -- single calls ----------------------------------------------------------------------------------------


def cmd_geocode(args: argparse.Namespace, out: TextIO) -> int:
    parts = {p: getattr(args, p) for p in GEOCODE_PARTS}
    with _client(args) as c:
        r = c.geocode(args.address, **parts)
    if args.format == "json":
        _dump(r, out)
    else:
        _print_answer(r, out)
    return 0


def cmd_reverse(args: argparse.Namespace, out: TextIO) -> int:
    with _client(args) as c:
        r = c.reverse(args.lat, args.lng, inside_parcel=args.inside_parcel)
    if args.format == "json":
        _dump(r, out)
    else:
        _print_answer(r, out)
    return 0


def cmd_parcel(args: argparse.Namespace, out: TextIO) -> int:
    with _client(args) as c:
        r = c.parcel(args.parcel_id)
    if args.format == "json":
        _dump(r, out)
        return 0
    p = r.parcel
    _kv(
        [
            ("parcel_id", p.parcel_id),
            ("mollusk_parcel_id", p.mollusk_parcel_id),
            ("county_fips", p.county_fips),
            ("boundary", "withheld" if p.withheld else ("polygon" if p.geometry else None)),
            ("tolerance_m", p.tolerance_m),
            ("buildings", "withheld" if p.buildings_withheld else len(p.buildings)),
            ("notes", ", ".join(p.notes)),
        ],
        out,
    )
    for i, b in enumerate(p.buildings, 1):
        roof = " rooftop" if b.rooftop else ""
        h = f", {b.height_m} m high" if b.height_m is not None else ""
        out.write(f"  building {i}: {b.area_m2} m2{h}{roof}\n")
    out.write("attribution: " + "; ".join(r.attribution) + "\n")
    return 0


def cmd_usage(args: argparse.Namespace, out: TextIO) -> int:
    with _client(args) as c:
        u = c.usage()
    if args.format == "json":
        _dump(u, out)
    else:
        _kv(
            [
                ("plan", u.plan),
                ("records used", u.records_used),
                ("records limit", u.records_limit),
                ("records remaining", u.records_remaining),
                ("resets", u.resets.isoformat() if u.resets else None),
                ("note", u.note),
            ],
            out,
        )
    return 0


def cmd_plans(args: argparse.Namespace, out: TextIO) -> int:
    with _client(args) as c:
        p = c.plans()
    if args.format == "json":
        _dump(p, out)
        return 0
    out.write(
        f"free: {p.free.records_per_month:,} records a month, {p.free.rate_per_second} calls a second, "
        f"batch files up to {p.free.max_batch_rows:,} rows\n"
    )
    out.write(f"{'plan':<16}{'records/month':>16}{'monthly ' + p.currency:>14}{'annual ' + p.currency:>14}\n")
    for pl in p.plans:
        out.write(f"{pl.id:<16}{pl.records_per_month:>16,}{pl.monthly_usd:>14,.2f}{pl.annual_usd:>14,.2f}\n")
    return 0


def cmd_version(args: argparse.Namespace, out: TextIO) -> int:
    with _client(args) as c:
        v = c.version()
    if args.format == "json":
        _dump(v, out)
    else:
        _kv(
            [
                ("client", __version__),
                ("code_version", v.code_version),
                ("data_version", v.data_version),
                ("data_built", v.data_built),
                ("region", v.region),
            ],
            out,
        )
    return 0


# -- CSV through the bulk endpoints ----------------------------------------------------------------------


class _Pacer:
    """Keeps bulk calls within the key's rate: a call of n items spends n calls of the second."""

    def __init__(self, sleep: Callable[[float], None], clock: Callable[[], float]) -> None:
        self.rate: Optional[int] = None
        self.next_at = 0.0
        self._sleep = sleep
        self._clock = clock

    def wait(self) -> None:
        delay = self.next_at - self._clock()
        if delay > 0:
            self._sleep(delay)

    def spent(self, n: int, started: float, rate: Optional[int]) -> None:
        if rate:
            self.rate = rate
        if self.rate:
            self.next_at = started + n / self.rate


def _result_row(item: BulkItem) -> Dict[str, Any]:
    if item.error is not None:
        return {"code": "", "error": f"{item.error.code}: {item.error.message}"}
    a: Answer = item.result  # type: ignore[assignment]
    addr = a.address
    return {
        "code": a.code,
        "accuracy": a.accuracy or "",
        "lat": "" if a.lat is None else a.lat,
        "lon": "" if a.lon is None else a.lon,
        "confidence": a.confidence,
        "formatted": (addr.formatted or "") if addr else "",
        "house_number": (addr.house_number or "") if addr and a.ok else "",
        "street": (addr.street or "") if addr and a.ok else "",
        "unit": (addr.unit or "") if addr and a.ok else "",
        "city": (addr.city or "") if addr and a.ok else "",
        "state": (addr.state or "") if addr and a.ok else "",
        "zip": (addr.zip or "") if addr and a.ok else "",
        "county_fips": a.county_fips or "",
        "parcel_id": a.parcel_id or "",
        "mollusk_parcel_id": a.mollusk_parcel_id or "",
        "parcels_parcel_id": a.parcels_parcel_id or "",
        "distance_m": "" if a.distance_m is None else a.distance_m,
        "notes": ";".join(a.notes),
        "candidates": json.dumps(a.raw.get("candidates"), separators=(",", ":")) if a.candidates else "",
        "corrections": json.dumps(a.raw.get("corrections"), separators=(",", ":")) if a.ok else "",
        "error": "",
        "source_id": a.source_id or "",
        "h3": a.h3 or "",
    }


def _count_rows(path: str) -> Tuple[Optional[List[str]], int]:
    with open(path, newline="", encoding="utf-8") as fh:
        r = csv.reader(fh)
        header = next(r, None)
        return header, sum(1 for _ in r)


def _progress(quiet: bool, msg: str) -> None:
    if not quiet:
        sys.stderr.write(msg + "\n")
        sys.stderr.flush()


def cmd_batch(args: argparse.Namespace, out: TextIO, *, client: Optional[Client] = None) -> int:
    reverse = args.reverse
    if reverse:
        mapping = {"lat": args.lat_column, "lon": args.lon_column}
    else:
        mapping = {"address": args.column} if args.column else {}
        for part in GEOCODE_PARTS:
            col = getattr(args, f"{part}_column")
            if col:
                mapping[part] = col
        if not mapping:
            mapping = {"address": "address"}
        if "address" in mapping and "street" in mapping:
            raise SystemExit("mollusk batch: use --column (one-line address) or --street-column, not both")

    infh = open(args.input, newline="", encoding="utf-8-sig")  # noqa: SIM115 (closed in finally)
    try:
        reader = csv.DictReader(infh)
        in_cols = list(reader.fieldnames or [])
        missing = [c for c in mapping.values() if c not in in_cols]
        if missing:
            raise SystemExit(
                f"mollusk batch: column(s) not in {args.input}: {', '.join(missing)} (it has: {', '.join(in_cols)})"
            )
        res_cols = [args.prefix + c for c in RESULT_COLUMNS]
        clash = set(res_cols) & set(in_cols)
        if clash:
            raise SystemExit(f"mollusk batch: the input already has {', '.join(sorted(clash))}; set --prefix")
        header = in_cols + res_cols

        skip = 0
        mode = "w"
        if args.resume and os.path.exists(args.output) and os.path.getsize(args.output) > 0:
            have, skip = _count_rows(args.output)
            if have != header:
                raise SystemExit("mollusk batch: --resume: the output's header differs from this run's columns")
            mode = "a"
            _progress(args.quiet, f"resuming after {skip:,} rows already in {args.output}")
        elif os.path.exists(args.output) and not args.overwrite and os.path.getsize(args.output) > 0:
            raise SystemExit(f"mollusk batch: {args.output} exists; pass --resume to continue it or --overwrite")

        own = client is None
        c = client or _client(args)
        try:
            with open(args.output, mode, newline="", encoding="utf-8") as outfh:
                writer = csv.DictWriter(outfh, fieldnames=header, extrasaction="ignore")
                if mode == "w":
                    writer.writeheader()
                    outfh.flush()
                done = _run_bulk(c, args, reader, mapping, writer, outfh, skip, reverse)
        finally:
            if own:
                c.close()
    finally:
        infh.close()
    _progress(args.quiet, f"done: {done:,} rows written to {args.output}")
    return 0


def _rows(reader: csv.DictReader[str], skip: int) -> Iterator[Dict[str, str]]:
    for i, row in enumerate(reader):
        if i >= skip:
            yield row


def _item(row: Dict[str, str], mapping: Dict[str, str], reverse: bool, rid: int) -> Dict[str, Any]:
    item: Dict[str, Any] = {"id": rid}
    if reverse:
        for k in ("lat", "lon"):
            # A value that is not a number is left out: the API answers that item with its own bad_request.
            with contextlib.suppress(ValueError):
                item[k] = float((row.get(mapping[k]) or "").strip())
        return item
    for part, col in mapping.items():
        v = (row.get(col) or "").strip()
        if v:
            item[part] = v
    return item


def _send(c: Client, reverse: bool, items: List[Dict[str, Any]], inside_parcel: bool) -> BulkResponse:
    if reverse:
        return c.reverse_bulk(items, inside_parcel=True if inside_parcel else None)
    return c.geocode_bulk(items)


def _run_bulk(
    c: Client,
    args: argparse.Namespace,
    reader: csv.DictReader[str],
    mapping: Dict[str, str],
    writer: csv.DictWriter[str],
    outfh: IO[str],
    skip: int,
    reverse: bool,
) -> int:
    pacer = _Pacer(c._sleep, time.monotonic)
    rows = _rows(reader, skip)
    written = skip
    while True:
        if args.chunk_size:
            size = args.chunk_size
        elif pacer.rate:
            # The API makes a key wait after a call of more than two seconds of its rate.
            size = max(1, min(MAX_BULK_ITEMS, 2 * pacer.rate))
        else:
            size = 25
        chunk: List[Dict[str, str]] = []
        for row in rows:
            chunk.append(row)
            if len(chunk) >= size:
                break
        if not chunk:
            return written

        items = [_item(r, mapping, reverse, written + i + 1) for i, r in enumerate(chunk)]
        results: Dict[int, BulkItem] = {}
        pending = list(range(len(items)))
        for attempt in range(ITEM_RESENDS + 1):
            pacer.wait()
            started = time.monotonic()
            resp = _send(c, reverse, [items[i] for i in pending], args.inside_parcel)
            rl = resp.rate_limit.rate_limit if resp.rate_limit else None
            pacer.spent(len(pending), started, rl)
            again = []
            for pos, it in zip(pending, resp.results):
                results[pos] = it
                if it.error is not None and it.error.retryable and attempt < ITEM_RESENDS:
                    again.append(pos)
            if not again:
                break
            pending = again

        for i, row in enumerate(chunk):
            out = dict(row)
            for k, v in _result_row(results[i]).items():
                out[args.prefix + k] = v
            writer.writerow(out)
        outfh.flush()
        written += len(chunk)
        _progress(args.quiet, f"{written:,} rows")


# -- batch file jobs -------------------------------------------------------------------------------------


def _print_batch(b: Batch, out: TextIO, fmt: str) -> None:
    if fmt == "json":
        _dump(b, out)
        return
    _kv(
        [
            ("batch_id", b.batch_id),
            ("operation", b.operation),
            ("state", b.state),
            ("rows", b.rows),
            ("rows_done", b.rows_done),
            ("codes", ", ".join(f"{k} {v:,}" for k, v in sorted(b.codes.items()))),
            ("created", b.created.isoformat() if b.created else None),
            ("started", b.started.isoformat() if b.started else None),
            ("deadline", b.deadline.isoformat() if b.deadline else None),
            ("finished", b.finished.isoformat() if b.finished else None),
            ("late", b.late),
            ("error", b.error),
            ("files_deleted", b.files_deleted.isoformat() if b.files_deleted else None),
            ("upload_url", b.upload_url),
        ],
        out,
    )


def _check_job_columns(path: str, operation: str) -> None:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        header = next(csv.reader(fh), [])
    allowed = BATCH_INPUT_COLUMNS[operation]
    extra = [h for h in header if h.strip().lower() not in allowed]
    if extra:
        raise SystemExit(
            f"mollusk jobs: a batch file may hold only the columns {', '.join(sorted(allowed))}; "
            f"{path} also has {', '.join(extra)}. Remove them, or use `mollusk batch`, which keeps your columns."
        )


def cmd_jobs(args: argparse.Namespace, out: TextIO) -> int:
    with _client(args) as c:
        action = args.jobs_command
        if action == "list":
            if args.format == "json":
                page = c.list_batches(limit=args.limit, cursor=args.cursor)
                json.dump({"batches": [b.raw for b in page.batches], "next_cursor": page.next_cursor}, out, indent=2)
                out.write("\n")
            else:
                page = c.list_batches(limit=args.limit, cursor=args.cursor)
                for b in page.batches:
                    created = b.created.isoformat() if b.created else ""
                    out.write(f"{b.batch_id}  {b.operation:<8} {b.state:<18} {b.rows or 0:>12,}  {created}\n")
                if page.next_cursor:
                    out.write(f"more: --cursor {page.next_cursor}\n")
        elif action == "create":
            _print_batch(c.create_batch(args.operation, filename=args.filename, rows=args.rows), out, args.format)
        elif action == "upload":
            c.upload_batch_file(args.upload_url, args.input)
            out.write("uploaded\n")
        elif action == "start":
            _print_batch(c.start_batch(args.batch_id), out, args.format)
        elif action == "get":
            _print_batch(c.get_batch(args.batch_id), out, args.format)
        elif action == "cancel":
            _print_batch(c.cancel_batch(args.batch_id), out, args.format)
        elif action == "delete":
            _print_batch(c.delete_batch_files(args.batch_id), out, args.format)
        elif action == "download":
            res = c.download_batch_results(args.batch_id, args.output)
            out.write(f"{res.rows:,} rows written to {args.output}\n")
        elif action == "run":
            _check_job_columns(args.input, args.operation)

            def show(b: Batch) -> None:
                _progress(args.quiet, f"{b.batch_id}: {b.state} {b.rows_done or 0:,}/{b.rows or 0:,}")

            b = c.run_batch(
                args.input, args.output, operation=args.operation, poll_interval=args.poll_interval, on_poll=show
            )
            _print_batch(b, out, args.format)
    return 0


# -- parser ----------------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    g = common.add_argument_group("connection")
    g.add_argument("--api-key", help="API key (default: MOLLUSK_API_KEY)")
    g.add_argument("--base-url", help="API base URL (default: https://geocoder.mollusk.io)")
    g.add_argument("--timeout", type=float, default=30.0, help="seconds for each request (default 30)")
    g.add_argument("--max-retries", type=int, default=3, help="retries on 429, 5xx and network errors (default 3)")
    fmt = argparse.ArgumentParser(add_help=False)
    fmt.add_argument("--format", choices=("table", "json"), default="table", help="output format")
    fmt.add_argument("--json", dest="format", action="store_const", const="json", help="same as --format json")

    p = argparse.ArgumentParser(prog="mollusk", description="Mollusk Geocoder: US addresses to points and back.")
    p.add_argument("--version", action="version", version=f"mollusk {__version__}")
    sub = p.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    s = sub.add_parser("geocode", parents=[common, fmt], help="geocode one address")
    s.add_argument("address", nargs="?", help="the whole address in one line")
    for part in GEOCODE_PARTS:
        s.add_argument("--" + part.replace("_", "-"), dest=part, help=f"the {part} (instead of a one-line address)")
    s.set_defaults(func=cmd_geocode)

    s = sub.add_parser("reverse", parents=[common, fmt], help="the address at a coordinate")
    s.add_argument("lat", type=float)
    s.add_argument("lng", type=float)
    s.add_argument("--inside-parcel", action="store_true", help="answer with the address of the parcel at the point")
    s.set_defaults(func=cmd_reverse)

    s = sub.add_parser(
        "batch",
        parents=[common],
        help="geocode a CSV through the bulk API (streams, resumable)",
        description="Reads INPUT in chunks, sends each to the bulk API within the key's rate, and appends the "
        "answers to OUTPUT as it goes, beside the input's own columns. --resume continues an output after a stop.",
    )
    s.add_argument("input")
    s.add_argument("-o", "--output", required=True)
    s.add_argument("--column", help="the one-line address column (default: address)")
    for part in GEOCODE_PARTS:
        s.add_argument(f"--{part.replace('_', '-')}-column", dest=f"{part}_column", help=f"the {part} column")
    s.add_argument("--reverse", action="store_true", help="reverse geocode lat/lon columns")
    s.add_argument("--lat-column", default="lat")
    s.add_argument("--lon-column", "--lng-column", dest="lon_column", default="lon")
    s.add_argument("--inside-parcel", action="store_true", help="with --reverse: the parcel's own address")
    s.add_argument("--chunk-size", type=int, help=f"items a call (1 to {MAX_BULK_ITEMS}; default: from the key's rate)")
    s.add_argument("--prefix", default="geo_", help="prefix of the result columns (default geo_)")
    s.add_argument("--resume", action="store_true", help="continue an output file a stopped run left")
    s.add_argument("--overwrite", action="store_true", help="replace an existing output file")
    s.add_argument("-q", "--quiet", action="store_true", help="no progress on stderr")
    s.set_defaults(func=cmd_batch)

    s = sub.add_parser("parcel", parents=[common, fmt], help="boundary and buildings of a parcel")
    s.add_argument("parcel_id")
    s.set_defaults(func=cmd_parcel)

    for name, fn, h in (
        ("usage", cmd_usage, "records used this month"),
        ("plans", cmd_plans, "the price list"),
        ("version", cmd_version, "code and data version of the service"),
    ):
        s = sub.add_parser(name, parents=[common, fmt], help=h)
        s.set_defaults(func=fn)

    j = sub.add_parser("jobs", help="batch file jobs (CSV files of up to 10,000,000 rows)")
    js = j.add_subparsers(dest="jobs_command", metavar="ACTION")
    js.required = True
    r = js.add_parser("run", parents=[common, fmt], help="create, upload, start, wait and download")
    r.add_argument("input")
    r.add_argument("-o", "--output", required=True)
    r.add_argument("--operation", choices=("geocode", "reverse"), default="geocode")
    r.add_argument("--poll-interval", type=float, default=15.0)
    r.add_argument("-q", "--quiet", action="store_true")
    r = js.add_parser("create", parents=[common, fmt], help="create a batch and get its upload URL")
    r.add_argument("--operation", choices=("geocode", "reverse"), default="geocode")
    r.add_argument("--filename")
    r.add_argument("--rows", type=int)
    r = js.add_parser("upload", parents=[common, fmt], help="PUT a CSV to an upload URL")
    r.add_argument("upload_url")
    r.add_argument("input")
    r = js.add_parser("list", parents=[common, fmt], help="list batches, newest first")
    r.add_argument("--limit", type=int)
    r.add_argument("--cursor")
    for name, h in (
        ("start", "start a batch whose file is uploaded"),
        ("get", "state of a batch"),
        ("cancel", "stop a batch"),
        ("delete", "delete a finished batch's files now"),
    ):
        r = js.add_parser(name, parents=[common, fmt], help=h)
        r.add_argument("batch_id")
    r = js.add_parser("download", parents=[common, fmt], help="download a succeeded batch's results")
    r.add_argument("batch_id")
    r.add_argument("-o", "--output", required=True)
    j.set_defaults(func=cmd_jobs)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args, sys.stdout))
    except APIError as e:
        sys.stderr.write(f"mollusk: {e}\n")
        return 1
    except (MolluskError, ValueError, OSError) as e:
        sys.stderr.write(f"mollusk: {e}\n")
        return 1
    except KeyboardInterrupt:
        sys.stderr.write("mollusk: interrupted\n")
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

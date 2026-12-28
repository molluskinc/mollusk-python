"""Typed results of the Mollusk Geocoder API.

Each model mirrors a schema of the public OpenAPI document (``spec/openapi.yaml``) field by field;
``tests/test_contract.py`` checks that they stay in step. Fields the API adds later are kept in ``raw``
rather than dropped, so an older client never loses data.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Union

__all__ = [
    "Address",
    "Answer",
    "Batch",
    "BatchList",
    "BatchResults",
    "Building",
    "BulkItem",
    "BulkItemError",
    "BulkResponse",
    "Candidate",
    "Correction",
    "FreeAllowance",
    "GeocodeResponse",
    "Overage",
    "Parcel",
    "ParcelResponse",
    "Plan",
    "PlanDefaults",
    "Polygon",
    "PriceList",
    "RateLimitInfo",
    "Usage",
    "Version",
]

BulkId = Union[str, int, float]

# Fields that are not in the API schema (client-side extras). The contract test skips them.
_EXTRA = {"extra": True}

_FRACTION = re.compile(r"(\.\d{6})\d+")


def parse_datetime(value: Any) -> Optional[_dt.datetime]:
    """Parse an RFC 3339 date-time as the API writes it. Works on Python 3.9 (no 'Z', 6 fraction digits)."""
    if value is None or value == "":
        return None
    if isinstance(value, _dt.datetime):
        return value
    text = str(value).strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    text = _FRACTION.sub(r"\1", text)
    return _dt.datetime.fromisoformat(text)


def _opt_float(value: Any) -> Optional[float]:
    return None if value is None else float(value)


def _opt_int(value: Any) -> Optional[int]:
    return None if value is None else int(value)


@dataclass
class RateLimitInfo:
    """The limit headers of the last counted call (X-RateLimit-Limit, X-Quota-*), and its request id."""

    request_id: Optional[str] = None
    rate_limit: Optional[int] = None
    quota_limit: Optional[int] = None
    quota_remaining: Optional[int] = None
    quota_reset: Optional[_dt.datetime] = None

    @classmethod
    def from_headers(cls, headers: Mapping[str, str]) -> RateLimitInfo:
        def num(name: str) -> Optional[int]:
            v = headers.get(name)
            try:
                return int(v) if v not in (None, "") else None
            except ValueError:
                return None

        try:
            reset = parse_datetime(headers.get("x-quota-reset"))
        except ValueError:
            reset = None
        return cls(
            request_id=headers.get("x-request-id"),
            rate_limit=num("x-ratelimit-limit"),
            quota_limit=num("x-quota-limit"),
            quota_remaining=num("x-quota-remaining"),
            quota_reset=reset,
        )


@dataclass
class Address:
    """With OK and APPROXIMATE: the address as the data holds it. With other codes: the request as read."""

    house_number: Optional[str] = None
    street: Optional[str] = None
    unit: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    zip: Optional[str] = None
    formatted: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, metadata=_EXTRA)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Address:
        return cls(
            house_number=d.get("house_number"),
            street=d.get("street"),
            unit=d.get("unit"),
            city=d.get("city"),
            state=d.get("state"),
            zip=d.get("zip"),
            formatted=d.get("formatted"),
            raw=dict(d),
        )


@dataclass
class Correction:
    """A part of the input that differs from the address as the data holds it."""

    field: str
    from_: str = dataclasses.field(metadata={"name": "from"})
    to: str = ""

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Correction:
        return cls(field=d["field"], from_=d["from"], to=d["to"])


@dataclass
class Candidate:
    """One address that fits an AMBIGUOUS input. Geocode its candidate_id to get a point."""

    candidate_id: str
    address: Address
    county_fips: str
    accuracy: str

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Candidate:
        return cls(
            candidate_id=d["candidate_id"],
            address=Address.from_dict(d.get("address") or {}),
            county_fips=d["county_fips"],
            accuracy=d["accuracy"],
        )


@dataclass
class Answer:
    """One answer, forward or reverse (schema Answer).

    ``code`` is one of OK, APPROXIMATE, AMBIGUOUS, NO_MATCH, UNSUPPORTED, BAD_ADDRESS; every one of them is a
    successful (200) call and counts as one record.
    """

    code: str
    confidence: float
    accuracy: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    address: Optional[Address] = None
    corrections: List[Correction] = field(default_factory=list)
    county_fips: Optional[str] = None
    parcel_id: Optional[str] = None
    mollusk_parcel_id: Optional[str] = None
    parcels_parcel_id: Optional[str] = None
    source_id: Optional[str] = None
    h3: Optional[str] = None
    distance_m: Optional[float] = None
    spread_m: Optional[float] = None
    candidates: List[Candidate] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, metadata=_EXTRA)

    @property
    def ok(self) -> bool:
        """True for OK and APPROXIMATE: the answer has a point."""
        return self.code in ("OK", "APPROXIMATE")

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Answer:
        addr = d.get("address")
        return cls(
            code=d["code"],
            confidence=float(d.get("confidence", 0)),
            accuracy=d.get("accuracy"),
            lat=_opt_float(d.get("lat")),
            lon=_opt_float(d.get("lon")),
            address=Address.from_dict(addr) if addr is not None else None,
            corrections=[Correction.from_dict(c) for c in d.get("corrections") or []],
            county_fips=d.get("county_fips"),
            parcel_id=d.get("parcel_id"),
            mollusk_parcel_id=d.get("mollusk_parcel_id"),
            parcels_parcel_id=d.get("parcels_parcel_id"),
            source_id=d.get("source_id"),
            h3=d.get("h3"),
            distance_m=_opt_float(d.get("distance_m")),
            spread_m=_opt_float(d.get("spread_m")),
            candidates=[Candidate.from_dict(c) for c in d.get("candidates") or []],
            notes=list(d.get("notes") or []),
            raw=dict(d),
        )


@dataclass
class GeocodeResponse:
    """The answer to a single forward or reverse call."""

    request_id: str
    result: Answer
    data_version: str
    code_version: str
    attribution: List[str]
    rate_limit: Optional[RateLimitInfo] = field(default=None, repr=False, metadata=_EXTRA)
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, metadata=_EXTRA)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any], rate_limit: Optional[RateLimitInfo] = None) -> GeocodeResponse:
        return cls(
            request_id=d["request_id"],
            result=Answer.from_dict(d["result"]),
            data_version=d["data_version"],
            code_version=d["code_version"],
            attribution=list(d["attribution"]),
            rate_limit=rate_limit,
            raw=dict(d),
        )


@dataclass
class BulkItemError:
    """Why a bulk item was not answered (and not counted): bad_request, not_answered or internal."""

    code: str
    message: str

    @property
    def retryable(self) -> bool:
        """not_answered and internal items can be sent again."""
        return self.code in ("not_answered", "internal")


@dataclass
class BulkItem:
    """One item of a bulk answer: either ``result`` or ``error`` is set.

    In the JSON the answer's fields are inline beside ``index`` and ``id``; here they are in ``result``.
    """

    index: int
    id: Optional[BulkId] = None
    error: Optional[BulkItemError] = None
    result: Optional[Answer] = field(default=None, metadata=_EXTRA)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> BulkItem:
        err = d.get("error")
        if err is not None:
            return cls(index=int(d["index"]), id=d.get("id"), error=BulkItemError(err["code"], err["message"]))
        inline = {k: v for k, v in d.items() if k not in ("index", "id")}
        return cls(index=int(d["index"]), id=d.get("id"), result=Answer.from_dict(inline))


@dataclass
class BulkResponse:
    """The answer to a bulk forward or reverse call: one item for each item sent, in order."""

    request_id: str
    results: List[BulkItem]
    data_version: str
    code_version: str
    attribution: List[str]
    rate_limit: Optional[RateLimitInfo] = field(default=None, repr=False, metadata=_EXTRA)
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, metadata=_EXTRA)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any], rate_limit: Optional[RateLimitInfo] = None) -> BulkResponse:
        return cls(
            request_id=d["request_id"],
            results=[BulkItem.from_dict(r) for r in d["results"]],
            data_version=d["data_version"],
            code_version=d["code_version"],
            attribution=list(d["attribution"]),
            rate_limit=rate_limit,
            raw=dict(d),
        )


@dataclass
class Polygon:
    """GeoJSON Polygon, WGS 84, longitude first."""

    type: str
    coordinates: List[List[List[float]]]

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Polygon:
        return cls(type=d["type"], coordinates=d["coordinates"])

    def to_geojson(self) -> Dict[str, Any]:
        return {"type": self.type, "coordinates": self.coordinates}


@dataclass
class Building:
    """One building outline on a parcel."""

    rooftop: bool
    geometry: Polygon
    area_m2: float
    height_m: Optional[float]
    confidence: Optional[float]

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Building:
        return cls(
            rooftop=bool(d["rooftop"]),
            geometry=Polygon.from_dict(d["geometry"]),
            area_m2=float(d["area_m2"]),
            height_m=_opt_float(d.get("height_m")),
            confidence=_opt_float(d.get("confidence")),
        )


@dataclass
class Parcel:
    """The boundary and the buildings of one parcel (schema ParcelDetail)."""

    parcel_id: str
    county_fips: str
    buildings: List[Building]
    mollusk_parcel_id: Optional[str] = None
    parcels_parcel_id: Optional[str] = None
    source_id: Optional[str] = None
    tolerance_m: Optional[float] = None
    withheld: Optional[str] = None
    geometry: Optional[Polygon] = None
    buildings_withheld: Optional[str] = None
    notes: List[str] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, metadata=_EXTRA)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Parcel:
        geom = d.get("geometry")
        return cls(
            parcel_id=d["parcel_id"],
            county_fips=d["county_fips"],
            buildings=[Building.from_dict(b) for b in d.get("buildings") or []],
            mollusk_parcel_id=d.get("mollusk_parcel_id"),
            parcels_parcel_id=d.get("parcels_parcel_id"),
            source_id=d.get("source_id"),
            tolerance_m=_opt_float(d.get("tolerance_m")),
            withheld=d.get("withheld"),
            geometry=Polygon.from_dict(geom) if geom is not None else None,
            buildings_withheld=d.get("buildings_withheld"),
            notes=list(d.get("notes") or []),
            raw=dict(d),
        )


@dataclass
class ParcelResponse:
    request_id: str
    parcel: Parcel
    data_version: str
    code_version: str
    attribution: List[str]
    rate_limit: Optional[RateLimitInfo] = field(default=None, repr=False, metadata=_EXTRA)
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, metadata=_EXTRA)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any], rate_limit: Optional[RateLimitInfo] = None) -> ParcelResponse:
        return cls(
            request_id=d["request_id"],
            parcel=Parcel.from_dict(d["parcel"]),
            data_version=d["data_version"],
            code_version=d["code_version"],
            attribution=list(d["attribution"]),
            rate_limit=rate_limit,
            raw=dict(d),
        )


BATCH_FINAL_STATES = frozenset({"succeeded", "failed", "cancelled", "expired"})


@dataclass
class Batch:
    """A batch file job."""

    batch_id: str
    operation: str
    state: str
    created: Optional[_dt.datetime]
    started: Optional[_dt.datetime] = None
    finished: Optional[_dt.datetime] = None
    deadline: Optional[_dt.datetime] = None
    late: Optional[bool] = None
    rows: Optional[int] = None
    rows_done: Optional[int] = None
    codes: Dict[str, int] = field(default_factory=dict)
    data_version: Optional[str] = None
    error: Optional[str] = None
    files_deleted: Optional[_dt.datetime] = None
    upload_url: Optional[str] = None
    upload_expires: Optional[_dt.datetime] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, metadata=_EXTRA)

    @property
    def done(self) -> bool:
        """True once the state is final: succeeded, failed, cancelled or expired."""
        return self.state in BATCH_FINAL_STATES

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Batch:
        return cls(
            batch_id=d["batch_id"],
            operation=d["operation"],
            state=d["state"],
            created=parse_datetime(d.get("created")),
            started=parse_datetime(d.get("started")),
            finished=parse_datetime(d.get("finished")),
            deadline=parse_datetime(d.get("deadline")),
            late=d.get("late"),
            rows=_opt_int(d.get("rows")),
            rows_done=_opt_int(d.get("rows_done")),
            codes={str(k): int(v) for k, v in (d.get("codes") or {}).items()},
            data_version=d.get("data_version"),
            error=d.get("error"),
            files_deleted=parse_datetime(d.get("files_deleted")),
            upload_url=d.get("upload_url"),
            upload_expires=parse_datetime(d.get("upload_expires")),
            raw=dict(d),
        )


@dataclass
class BatchList:
    """One page of batches, newest first. ``next_cursor`` is set when more follow."""

    batches: List[Batch]
    next_cursor: Optional[str] = None

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> BatchList:
        return cls(batches=[Batch.from_dict(b) for b in d["batches"]], next_cursor=d.get("next_cursor"))


@dataclass
class BatchResults:
    """A signed download URL for a succeeded batch's result CSV (valid one hour)."""

    download_url: str
    expires: Optional[_dt.datetime]
    rows: int
    sha256: Optional[str] = None

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> BatchResults:
        return cls(
            download_url=d["download_url"],
            expires=parse_datetime(d.get("expires")),
            rows=int(d["rows"]),
            sha256=d.get("sha256"),
        )


@dataclass
class Usage:
    """Records used this month. Counts can lag by about one minute."""

    plan: str
    records_used: int
    records_limit: int
    records_remaining: int
    resets: Optional[_dt.datetime]
    note: Optional[str] = None

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Usage:
        return cls(
            plan=d["plan"],
            records_used=int(d["records_used"]),
            records_limit=int(d["records_limit"]),
            records_remaining=int(d["records_remaining"]),
            resets=parse_datetime(d.get("resets")),
            note=d.get("note"),
        )


@dataclass
class FreeAllowance:
    id: str
    records_per_month: int
    rate_per_second: int
    max_batch_rows: int
    card_required: bool


@dataclass
class PlanDefaults:
    rate_per_second: int
    max_batch_rows: int
    free_records_stack: bool
    rate_note: str


@dataclass
class Overage:
    default: str
    choices: List[str]
    at_the_limit: str


@dataclass
class Plan:
    id: str
    records_per_month: int
    monthly_usd: float
    annual_usd: float


@dataclass
class PriceList:
    """The price list: a free allowance, then plans paid in advance."""

    price_list_id: str
    currency: str
    billing: str
    record: str
    free: FreeAllowance
    plans: List[Plan]
    plan_defaults: PlanDefaults
    overage: Overage
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, metadata=_EXTRA)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> PriceList:
        f, pd, o = d["free"], d["plan_defaults"], d["overage"]
        return cls(
            price_list_id=d["price_list_id"],
            currency=d["currency"],
            billing=d["billing"],
            record=d["record"],
            free=FreeAllowance(
                id=f["id"],
                records_per_month=int(f["records_per_month"]),
                rate_per_second=int(f["rate_per_second"]),
                max_batch_rows=int(f["max_batch_rows"]),
                card_required=bool(f["card_required"]),
            ),
            plans=[
                Plan(
                    id=p["id"],
                    records_per_month=int(p["records_per_month"]),
                    monthly_usd=float(p["monthly_usd"]),
                    annual_usd=float(p["annual_usd"]),
                )
                for p in d["plans"]
            ],
            plan_defaults=PlanDefaults(
                rate_per_second=int(pd["rate_per_second"]),
                max_batch_rows=int(pd["max_batch_rows"]),
                free_records_stack=bool(pd["free_records_stack"]),
                rate_note=pd["rate_note"],
            ),
            overage=Overage(default=o["default"], choices=list(o["choices"]), at_the_limit=o["at_the_limit"]),
            raw=dict(d),
        )


@dataclass
class Version:
    """Code and data version of the service."""

    code_version: str
    data_version: str
    data_built: str
    region: str
    attribution: List[str]

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Version:
        return cls(
            code_version=d["code_version"],
            data_version=d["data_version"],
            data_built=d["data_built"],
            region=d["region"],
            attribution=list(d["attribution"]),
        )

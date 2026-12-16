"""The client against the API's own contract, the vendored spec/openapi.yaml.

- every operation of the spec has a client method (a new endpoint fails here until the client covers it);
- every model has exactly the fields of its schema;
- every mocked answer the other tests use is valid against the spec, so the mocks cannot drift from the API;
- every example answer in the spec parses into the models;
- every documented error code has its exception.

Refresh the spec with ``python scripts/refresh_spec.py``.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path
from typing import Any, Dict, Optional, Set, Type

import pytest
import yaml
from jsonschema import Draft202012Validator

import mollusk
from conftest import fixture
from mollusk._errors import KNOWN_CODES

SPEC_PATH = Path(__file__).resolve().parent.parent / "spec" / "openapi.yaml"
SPEC: Dict[str, Any] = yaml.safe_load(SPEC_PATH.read_text())
SCHEMAS = SPEC["components"]["schemas"]

# operationId -> Client method. Keep in step with the spec.
OPERATIONS = {
    "geocodeGet": "geocode",  # the client sends the same input as a JSON body (geocodePost)
    "geocodePost": "geocode",
    "reverseGet": "reverse",
    "reversePost": "reverse",
    "geocodeBulk": "geocode_bulk",
    "reverseBulk": "reverse_bulk",
    "getParcel": "parcel",
    "createBatch": "create_batch",
    "listBatches": "list_batches",
    "getBatch": "get_batch",
    "deleteBatchFiles": "delete_batch_files",
    "startBatch": "start_batch",
    "cancelBatch": "cancel_batch",
    "batchResults": "batch_results",
    "usage": "usage",
    "plans": "plans",
    "version": "version",
}


def _operations() -> Dict[str, Dict[str, Any]]:
    ops = {}
    for path, item in SPEC["paths"].items():
        for method, op in item.items():
            if isinstance(op, dict) and "operationId" in op:
                ops[op["operationId"]] = {"path": path, "method": method, **op}
    return ops


def _response_schema(path: str, method: str, status: str) -> Dict[str, Any]:
    resp = SPEC["paths"][path][method]["responses"][status]
    return dict(resp["content"]["application/json"]["schema"])


def _validator(schema: Dict[str, Any]) -> Draft202012Validator:
    root = dict(schema)
    root["components"] = SPEC["components"]
    return Draft202012Validator(root)


def _props(schema: Dict[str, Any]) -> Set[str]:
    if "$ref" in schema:
        schema = SCHEMAS[schema["$ref"].rsplit("/", 1)[1]]
    return set(schema.get("properties", {}))


def _model_fields(cls: Type[Any]) -> Set[str]:
    return {f.metadata.get("name", f.name) for f in dataclasses.fields(cls) if not f.metadata.get("extra")}


def test_every_operation_has_a_client_method() -> None:
    ops = _operations()
    assert set(ops) == set(OPERATIONS), "the spec's operations changed: cover the new ones in Client"
    for op_id, name in OPERATIONS.items():
        assert callable(getattr(mollusk.Client, name, None)), f"{op_id}: Client.{name} is missing"


def _price(name: str) -> Dict[str, Any]:
    return dict(SCHEMAS["PriceList"]["properties"][name])


MODEL_SCHEMAS = [
    (mollusk.Address, SCHEMAS["Address"]),
    (mollusk.Correction, SCHEMAS["Correction"]),
    (mollusk.Candidate, SCHEMAS["Candidate"]),
    (mollusk.Answer, SCHEMAS["Answer"]),
    (mollusk.GeocodeResponse, SCHEMAS["GeocodeResponse"]),
    (mollusk.BulkResponse, SCHEMAS["BulkResponse"]),
    (mollusk.BulkItem, SCHEMAS["BulkItem"]),
    (mollusk.BulkItemError, SCHEMAS["BulkItem"]["properties"]["error"]),
    (mollusk.Polygon, SCHEMAS["Polygon"]),
    (mollusk.Building, SCHEMAS["Building"]),
    (mollusk.Parcel, SCHEMAS["ParcelDetail"]),
    (mollusk.ParcelResponse, SCHEMAS["ParcelResponse"]),
    (mollusk.Batch, SCHEMAS["Batch"]),
    (mollusk.BatchList, _response_schema("/v1/batches", "get", "200")),
    (mollusk.BatchResults, _response_schema("/v1/batches/{batch_id}/results", "get", "200")),
    (mollusk.Usage, SCHEMAS["Usage"]),
    (mollusk.PriceList, SCHEMAS["PriceList"]),
    (mollusk.FreeAllowance, _price("free")),
    (mollusk.PlanDefaults, _price("plan_defaults")),
    (mollusk.Overage, _price("overage")),
    (mollusk.Plan, _price("plans")["items"]),
    (mollusk.Version, _response_schema("/v1/version", "get", "200")),
]


@pytest.mark.parametrize("cls,schema", MODEL_SCHEMAS, ids=[c.__name__ for c, _ in MODEL_SCHEMAS])
def test_model_fields_match_schema(cls: Type[Any], schema: Dict[str, Any]) -> None:
    spec_fields = _props(schema)
    model = _model_fields(cls)
    assert model == spec_fields, f"in the spec only: {spec_fields - model}; in the model only: {model - spec_fields}"


def test_bulk_item_result_holds_every_answer_field() -> None:
    # A bulk item has the Answer's fields inline; the client keeps them in BulkItem.result (an Answer).
    assert _props(SCHEMAS["Answer"]) == _model_fields(mollusk.Answer)


def test_request_fields_match_schema() -> None:
    from mollusk._client import _GEOCODE_FIELDS

    assert set(_GEOCODE_FIELDS) == _props(SCHEMAS["GeocodeRequest"])
    bulk_item = SCHEMAS["BulkGeocodeRequest"]["properties"]["addresses"]["items"]
    assert set(_GEOCODE_FIELDS) | {"id"} == _props(bulk_item)
    point = SCHEMAS["BulkReverseRequest"]["properties"]["points"]["items"]
    assert _props(point) == {"id", "lat", "lon", "inside_parcel"}
    assert set(SCHEMAS["BulkGeocodeRequest"]["required"]) == {"addresses"}
    assert SCHEMAS["BulkGeocodeRequest"]["properties"]["addresses"]["maxItems"] == mollusk.MAX_BULK_ITEMS
    assert _props(SCHEMAS["BatchCreate"]) == {"operation", "filename", "rows", "webhook_url"}


FIXTURE_SCHEMAS = {
    "geocode_ok": ("/v1/geocode", "post", "200"),
    "geocode_ambiguous": ("/v1/geocode", "post", "200"),
    "reverse": ("/v1/reverse", "post", "200"),
    "bulk_geocode": ("/v1/geocode/bulk", "post", "200"),
    "bulk_reverse": ("/v1/reverse/bulk", "post", "200"),
    "parcel": ("/v1/parcels/{parcel_id}", "get", "200"),
    "batch_created": ("/v1/batches", "post", "201"),
    "batch_running": ("/v1/batches/{batch_id}", "get", "200"),
    "batch_succeeded": ("/v1/batches/{batch_id}", "get", "200"),
    "batch_list": ("/v1/batches", "get", "200"),
    "batch_results": ("/v1/batches/{batch_id}/results", "get", "200"),
    "usage": ("/v1/usage", "get", "200"),
    "plans": ("/v1/plans", "get", "200"),
    "version": ("/v1/version", "get", "200"),
    "error_rate_limited": None,
}


def test_every_fixture_is_checked() -> None:
    names = {p.stem for p in (Path(__file__).parent / "fixtures").glob("*.json")}
    assert names == set(FIXTURE_SCHEMAS)


@pytest.mark.parametrize("name", sorted(FIXTURE_SCHEMAS))
def test_fixture_is_valid_against_spec(name: str) -> None:
    where: Optional[Any] = FIXTURE_SCHEMAS[name]
    schema = {"$ref": "#/components/schemas/Error"} if where is None else _response_schema(*where)
    errors = sorted(_validator(schema).iter_errors(fixture(name)), key=str)
    assert not errors, "\n".join(f"{list(e.absolute_path)}: {e.message}" for e in errors)


PARSERS = {
    "GeocodeResponse": mollusk.GeocodeResponse.from_dict,
    "BulkResponse": mollusk.BulkResponse.from_dict,
    "ParcelResponse": mollusk.ParcelResponse.from_dict,
}


def test_spec_examples_parse_and_validate() -> None:
    seen = 0
    for op in _operations().values():
        resp = op["responses"].get("200") or {}
        media = (resp.get("content") or {}).get("application/json") or {}
        ref = media.get("schema", {}).get("$ref", "")
        for ex in (media.get("examples") or {}).values():
            value = ex["value"]
            errors = list(_validator(dict(media["schema"])).iter_errors(value))
            assert not errors, f"{op['operationId']}: {errors[0].message}"
            name = ref.rsplit("/", 1)[-1]
            if name in PARSERS:
                PARSERS[name](value)
            elif op["operationId"] == "version":
                mollusk.Version.from_dict(value)
            seen += 1
    assert seen >= 6


def test_documented_error_codes_have_exceptions() -> None:
    text = SCHEMAS["Error"]["properties"]["error"]["properties"]["code"]["description"]
    text = text.split("By status -", 1)[1].split("Treat", 1)[0]
    text = re.sub(r"\([^)]*\)", "", text)
    documented: Dict[str, int] = {}
    for part in text.split(";"):
        m = re.match(r"\s*(\d{3})\s+(.*)", part.strip(), re.S)
        assert m, part
        for code in re.split(r"[,\s]+", m.group(2).strip().rstrip(".")):
            if code:
                documented[code] = int(m.group(1))
    assert set(documented) == set(KNOWN_CODES)
    for code, status in documented.items():
        err = mollusk._errors.error_for(status, code, "m")
        assert err.status == status and type(err) is not mollusk.APIError


def test_bulk_item_error_codes() -> None:
    enum = SCHEMAS["BulkItem"]["properties"]["error"]["properties"]["code"]["enum"]
    assert set(enum) == {"bad_request", "not_answered", "internal"}
    retryable = {c for c in enum if mollusk.BulkItemError(c, "").retryable}
    assert retryable == {"not_answered", "internal"}


def test_batch_final_states_are_in_the_spec() -> None:
    from mollusk._models import BATCH_FINAL_STATES

    assert set(BATCH_FINAL_STATES) <= set(SCHEMAS["Batch"]["properties"]["state"]["enum"])

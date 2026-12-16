from __future__ import annotations

from typing import Any, Callable, List, Type

import httpx
import pytest

import mollusk
from conftest import MockAPI, fixture

CASES = [
    (400, "bad_request", mollusk.BadRequestError),
    (400, "test_key_not_allowed", mollusk.TestKeyNotAllowedError),
    (401, "missing_key", mollusk.AuthenticationError),
    (401, "invalid_key", mollusk.AuthenticationError),
    (401, "expired_key", mollusk.AuthenticationError),
    (402, "quota_exceeded", mollusk.PaymentRequiredError),
    (402, "free_network_exhausted", mollusk.PaymentRequiredError),
    (402, "payment_required", mollusk.PaymentRequiredError),
    (403, "key_revoked", mollusk.PermissionDeniedError),
    (404, "not_found", mollusk.NotFoundError),
    (405, "method_not_allowed", mollusk.MethodNotAllowedError),
    (409, "conflict", mollusk.ConflictError),
    (410, "gone", mollusk.GoneError),
    (413, "request_too_large", mollusk.RequestTooLargeError),
    (429, "rate_limited", mollusk.RateLimitError),
    (500, "internal", mollusk.InternalServerError),
    (501, "not_implemented", mollusk.NotImplementedByServerError),
    (503, "not_ready", mollusk.ServiceUnavailableError),
    (503, "not_available", mollusk.ServiceUnavailableError),
]


@pytest.mark.parametrize("status,code,cls", CASES)
def test_each_error_code_has_its_exception(
    api: MockAPI, make_client: Callable[..., Any], status: int, code: str, cls: Type[mollusk.APIError]
) -> None:
    c = make_client(max_retries=0)
    api.error("POST", "/v1/geocode", status, code)
    with pytest.raises(cls) as e:
        c.geocode("10 Main St")
    assert e.value.status == status and e.value.code == code and e.value.request_id == "rid_" + code
    assert isinstance(e.value, mollusk.APIError) and isinstance(e.value, mollusk.MolluskError)


def test_unknown_code_maps_by_status(api: MockAPI, make_client: Callable[..., Any]) -> None:
    c = make_client(max_retries=0)
    api.error("POST", "/v1/geocode", 402, "some_new_code")
    with pytest.raises(mollusk.PaymentRequiredError) as e:
        c.geocode("x")
    assert e.value.code == "some_new_code"


def test_non_json_error_body(api: MockAPI, make_client: Callable[..., Any]) -> None:
    c = make_client(max_retries=0)
    api.add("POST", "/v1/geocode", httpx.Response(502, text="<html>bad gateway</html>"))
    with pytest.raises(mollusk.InternalServerError) as e:
        c.geocode("x")
    assert e.value.status == 502 and e.value.code is None


def test_429_honours_retry_after(api: MockAPI, client: mollusk.Client, sleeps: List[float]) -> None:
    api.add(
        "POST",
        "/v1/geocode",
        httpx.Response(429, json=fixture("error_rate_limited"), headers={"Retry-After": "3"}),
        httpx.Response(429, json=fixture("error_rate_limited"), headers={"Retry-After": "1"}),
        httpx.Response(200, json=fixture("geocode_ok")),
    )
    r = client.geocode("x")
    assert r.result.code == "OK"
    assert sleeps == [3.0, 1.0]
    assert len(api.requests) == 3


def test_429_gives_up_after_max_retries(api: MockAPI, make_client: Callable[..., Any], sleeps: List[float]) -> None:
    c = make_client(max_retries=2)
    api.add(
        "POST", "/v1/geocode", httpx.Response(429, json=fixture("error_rate_limited"), headers={"Retry-After": "2"})
    )
    with pytest.raises(mollusk.RateLimitError) as e:
        c.geocode("x")
    assert e.value.retry_after == 2.0
    assert len(api.requests) == 3 and sleeps == [2.0, 2.0]


def test_retry_after_over_the_cap_raises_at_once(
    api: MockAPI, make_client: Callable[..., Any], sleeps: List[float]
) -> None:
    c = make_client(max_retry_wait=10)
    api.add(
        "POST", "/v1/geocode", httpx.Response(429, json=fixture("error_rate_limited"), headers={"Retry-After": "60"})
    )
    with pytest.raises(mollusk.RateLimitError):
        c.geocode("x")
    assert sleeps == [] and len(api.requests) == 1


def test_5xx_backs_off_then_succeeds(api: MockAPI, client: mollusk.Client, sleeps: List[float]) -> None:
    api.error("GET", "/v1/version", 500, "internal")
    api.error("GET", "/v1/version", 503, "not_ready")
    api.json("GET", "/v1/version", fixture("version"))
    assert client.version().code_version == "0.1.0"
    assert len(sleeps) == 2 and all(0 < s <= 8 for s in sleeps) and sleeps[1] >= sleeps[0] * 0.5


def test_501_and_4xx_are_not_retried(api: MockAPI, client: mollusk.Client) -> None:
    api.error("GET", "/v1/batches", 501, "not_implemented")
    with pytest.raises(mollusk.NotImplementedByServerError):
        client.list_batches()
    assert len(api.requests) == 1


def test_create_batch_not_retried_on_500_but_on_503(api: MockAPI, client: mollusk.Client) -> None:
    api.error("POST", "/v1/batches", 500, "internal")
    with pytest.raises(mollusk.InternalServerError):
        client.create_batch("geocode")
    assert len(api.requests) == 1
    api.routes.clear()
    api.error("POST", "/v1/batches", 503, "not_ready")
    api.json("POST", "/v1/batches", fixture("batch_created"), status=201)
    assert client.create_batch("geocode").state == "waiting_for_upload"


def test_network_errors_are_retried_then_raised(
    api: MockAPI, make_client: Callable[..., Any], sleeps: List[float]
) -> None:
    calls: List[int] = []

    def boom(req: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ConnectError("refused", request=req)

    api.add("GET", "/v1/usage", boom)
    c = make_client(max_retries=2)
    with pytest.raises(mollusk.APIConnectionError):
        c.usage()
    assert len(calls) == 3 and len(sleeps) == 2

    def slow(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=req)

    api.routes.clear()
    api.add("GET", "/v1/usage", slow)
    with pytest.raises(mollusk.APITimeoutError):
        c.usage()


def test_retry_after_http_date() -> None:
    from mollusk._errors import parse_retry_after

    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
    assert parse_retry_after("5") == 5.0
    assert parse_retry_after("nonsense") is None


def test_503_not_ready_honours_retry_after(api: MockAPI, client: mollusk.Client, sleeps: List[float]) -> None:
    api.error("GET", "/v1/usage", 503, "not_ready", headers={"Retry-After": "60"})
    api.json("GET", "/v1/usage", fixture("usage"))
    assert client.usage().plan == "free"
    assert sleeps == [60.0]


def test_503_not_available_is_not_retried(api: MockAPI, client: mollusk.Client, sleeps: List[float]) -> None:
    api.error("POST", "/v1/geocode", 503, "not_available")
    with pytest.raises(mollusk.ServiceUnavailableError) as e:
        client.geocode("10 Main St, Springfield, ZZ 00001")
    assert e.value.code == "not_available" and len(api.requests) == 1 and sleeps == []


def test_test_key_on_batch(api: MockAPI, client: mollusk.Client) -> None:
    api.error("POST", "/v1/batches", 400, "test_key_not_allowed")
    with pytest.raises(mollusk.TestKeyNotAllowedError) as e:
        client.create_batch("geocode")
    assert isinstance(e.value, mollusk.BadRequestError)

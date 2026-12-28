from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path
from typing import Any, Callable, List

import httpx
import pytest

import mollusk
from conftest import TEST_KEY, MockAPI, fixture


def test_api_key_from_env(monkeypatch: pytest.MonkeyPatch, api: MockAPI, make_client: Callable[..., Any]) -> None:
    monkeypatch.setenv("MOLLUSK_API_KEY", "mgk_test_from_env")
    c = make_client(api_key=None)
    api.json("POST", "/v1/geocode", fixture("geocode_ok"))
    c.geocode("10 Main St, Springfield, ZZ 00001")
    assert api.requests[0].headers["authorization"] == "Bearer mgk_test_from_env"


def test_missing_key_is_a_client_error(api: MockAPI, make_client: Callable[..., Any]) -> None:
    c = make_client(api_key=None)
    with pytest.raises(mollusk.MissingAPIKeyError):
        c.geocode("10 Main St")
    assert api.requests == []


def test_geocode_one_line_posts_json(api: MockAPI, client: mollusk.Client) -> None:
    api.json("POST", "/v1/geocode", fixture("geocode_ok"))
    r = client.geocode("10 Main, Springfield, ZZ 00002")
    req = api.requests[0]
    assert req.headers["authorization"] == f"Bearer {TEST_KEY}"
    assert req.url.query == b""  # the address is never in the URL
    assert api.body() == {"address": "10 Main, Springfield, ZZ 00002"}
    a = r.result
    assert (a.code, a.accuracy, a.lat, a.lon) == ("OK", "rooftop", 30.000203, -139.998951)
    assert a.ok
    assert a.address is not None and a.address.formatted == "10 Main St, Springfield, ZZ 00001"
    assert a.corrections[0].field == "zip" and a.corrections[0].from_ == "00002" and a.corrections[0].to == "00001"
    assert a.parcel_id == "99001.12-0034" and a.mollusk_parcel_id == "mp_01jb2x"
    assert a.source_id == "example_source_1"
    assert a.h3 == "8f364267116ab74"
    assert r.data_version == "2026m12d" and r.attribution
    assert r.rate_limit is not None and r.rate_limit.rate_limit == 10 and r.rate_limit.quota_remaining == 8766
    assert r.rate_limit.quota_reset == dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
    assert client.last_rate_limit == r.rate_limit


def test_geocode_parts_and_candidates(api: MockAPI, client: mollusk.Client) -> None:
    api.json("POST", "/v1/geocode", fixture("geocode_ambiguous"))
    r = client.geocode(street="10 Main St", state="ZZ")
    assert api.body() == {"street": "10 Main St", "state": "ZZ"}
    assert r.result.code == "AMBIGUOUS" and not r.result.ok
    assert [c.candidate_id for c in r.result.candidates] == [
        "c1.ZZ.99001.main_20st.10.00001",
        "c1.ZZ.99003.main_20st.10.00003",
    ]


def test_geocode_argument_checks(client: mollusk.Client) -> None:
    with pytest.raises(ValueError):
        client.geocode()
    with pytest.raises(ValueError):
        client.geocode("10 Main St", street="10 Main St")


def test_reverse(api: MockAPI, client: mollusk.Client) -> None:
    api.json("POST", "/v1/reverse", fixture("reverse"))
    r = client.reverse(30.00018, -139.99896, inside_parcel=True)
    assert api.body() == {"lat": 30.00018, "lon": -139.99896, "inside_parcel": True}
    assert r.result.accuracy == "inside_parcel" and r.result.distance_m == 2.4
    assert r.result.h3 == "8f364267116ab74"


def test_geocode_bulk(api: MockAPI, client: mollusk.Client) -> None:
    api.json("POST", "/v1/geocode/bulk", fixture("bulk_geocode"))
    r = client.geocode_bulk(
        [
            "10 Main St, Springfield, ZZ 00001",
            {"id": 2, "street": "x", "address": "y"},
            {"id": "a3", "city": "Nowhere", "state": "ZZ"},
        ]
    )
    assert api.body()["addresses"][0] == {"address": "10 Main St, Springfield, ZZ 00001"}
    ok, bad, nomatch = r.results
    assert ok.result is not None and ok.result.code == "OK" and ok.id == "a1" and ok.error is None
    assert bad.error is not None and bad.error.code == "bad_request" and not bad.error.retryable and bad.id == 2
    assert nomatch.result is not None and nomatch.result.code == "NO_MATCH"


def test_bulk_limits(client: mollusk.Client) -> None:
    with pytest.raises(ValueError):
        client.geocode_bulk([])
    with pytest.raises(ValueError):
        client.geocode_bulk(["a"] * 1001)
    with pytest.raises(ValueError):
        client.geocode_bulk([{"adress": "typo"}])
    with pytest.raises(ValueError):
        client.geocode_bulk([{"id": "x" * 129, "address": "a"}])
    with pytest.raises(ValueError):
        client.reverse_bulk([{"id": True, "lat": 1, "lon": 2}])


def test_reverse_bulk(api: MockAPI, client: mollusk.Client) -> None:
    api.json("POST", "/v1/reverse/bulk", fixture("bulk_reverse"))
    r = client.reverse_bulk(
        [(30.00018, -139.99896), {"id": "p2", "lat": 30.0005, "lon": -139.9995}], inside_parcel=True
    )
    assert api.body() == {
        "points": [{"lat": 30.00018, "lon": -139.99896}, {"id": "p2", "lat": 30.0005, "lon": -139.9995}],
        "inside_parcel": True,
    }
    assert r.results[1].error is not None and r.results[1].error.retryable


def test_parcel_id_is_path_encoded(api: MockAPI, client: mollusk.Client) -> None:
    api.json("GET", "/v1/parcels/99001.12-0034", fixture("parcel"))
    r = client.parcel("99001.12-0034")
    p = r.parcel
    assert p.geometry is not None and p.geometry.type == "Polygon"
    assert p.buildings[0].rooftop and p.buildings[1].height_m is None and p.buildings[1].confidence is None
    api.json("GET", "/v1/parcels/99001~a/b", fixture("parcel"))
    client.parcel("99001~a/b")
    assert api.requests[-1].url.raw_path == b"/v1/parcels/99001~a%2Fb"


def test_usage_plans_version(api: MockAPI, make_client: Callable[..., Any]) -> None:
    c = make_client()
    api.json("GET", "/v1/usage", fixture("usage"))
    u = c.usage()
    assert u.records_remaining == 8766 and u.resets is not None and u.resets.year == 2027
    nokey = make_client(api_key=None)
    api.json("GET", "/v1/plans", fixture("plans"))
    api.json("GET", "/v1/version", fixture("version"))
    p = nokey.plans()
    assert p.free.records_per_month == 10000 and p.plans[0].monthly_usd == 10.0
    v = nokey.version()
    assert v.data_built == "2026-12-12"
    assert "authorization" not in api.requests[-1].headers


def test_batch_lifecycle(api: MockAPI, client: mollusk.Client, tmp_path: Path, sleeps: List[float]) -> None:
    src = tmp_path / "in.csv"
    src.write_text("address\n10 Main St, Springfield, ZZ 00001\n")
    result_csv = b"id,code\n1,OK\n"
    res = fixture("batch_results")
    res["sha256"] = hashlib.sha256(result_csv).hexdigest()

    uploads: List[httpx.Request] = []

    def upload(req: httpx.Request) -> httpx.Response:
        req.read()
        uploads.append(req)
        return httpx.Response(200)

    api.json("POST", "/v1/batches", fixture("batch_created"), status=201)
    api.add("PUT", "/session/abc", upload)
    api.json("POST", "/v1/batches/b_01jexample/start", dict(fixture("batch_running"), state="checking"), status=202)
    api.json("GET", "/v1/batches/b_01jexample", fixture("batch_running"))
    api.json("GET", "/v1/batches/b_01jexample", fixture("batch_succeeded"))
    api.json("GET", "/v1/batches/b_01jexample/results", res)
    api.add("GET", "/results.csv", httpx.Response(200, content=result_csv))

    out = tmp_path / "out.csv"
    seen: List[str] = []
    b = client.run_batch(src, out, poll_interval=5, on_poll=lambda b: seen.append(b.state))
    assert b.state == "succeeded" and b.codes == {"OK": 2, "NO_MATCH": 1}
    assert seen == ["running", "succeeded"] and sleeps == [5]
    assert out.read_bytes() == result_csv
    assert uploads[0].content == src.read_bytes()
    assert "authorization" not in uploads[0].headers  # the upload URL takes no key
    assert api.body(0) == {"operation": "geocode", "filename": "in.csv"}


def test_batch_created_parses_nanoseconds() -> None:
    b = mollusk.Batch.from_dict(fixture("batch_created"))
    assert b.created == dt.datetime(2026, 12, 16, 10, 0, 0, 123456, tzinfo=dt.timezone.utc)
    assert b.upload_url and not b.done


def test_download_rejects_bad_hash(api: MockAPI, client: mollusk.Client, tmp_path: Path) -> None:
    res = fixture("batch_results")
    res["sha256"] = "0" * 64
    api.json("GET", "/v1/batches/b1/results", res)
    api.add("GET", "/results.csv", httpx.Response(200, content=b"id\n"))
    out = tmp_path / "o.csv"
    with pytest.raises(mollusk.MolluskError):
        client.download_batch_results("b1", out)
    assert not out.exists() and not (tmp_path / "o.csv.part").exists()


def test_failed_batch_raises(api: MockAPI, client: mollusk.Client, tmp_path: Path) -> None:
    src = tmp_path / "in.csv"
    src.write_text("address\nx\n")
    api.json("POST", "/v1/batches", fixture("batch_created"), status=201)
    api.add("PUT", "/session/abc", httpx.Response(200))
    api.json("POST", "/v1/batches/b_01jexample/start", fixture("batch_running"), status=202)
    api.json("GET", "/v1/batches/b_01jexample", dict(fixture("batch_running"), state="failed", error="bad file"))
    with pytest.raises(mollusk.BatchFailedError) as e:
        client.run_batch(src, tmp_path / "o.csv")
    assert "bad file" in str(e.value)


def test_list_and_iter_batches(api: MockAPI, client: mollusk.Client) -> None:
    api.json("GET", "/v1/batches", fixture("batch_list"))
    api.json(
        "GET",
        "/v1/batches",
        {
            "batches": [
                {"batch_id": "b_0", "operation": "geocode", "state": "expired", "created": "2026-12-01T00:00:00Z"}
            ]
        },
    )
    ids = [b.batch_id for b in client.iter_batches(page_size=2)]
    assert ids == ["b_2", "b_1", "b_0"]
    assert api.requests[0].url.params["limit"] == "2"
    assert api.requests[1].url.params["cursor"] == "c_next"


def test_cancel_and_delete(api: MockAPI, client: mollusk.Client) -> None:
    api.json("POST", "/v1/batches/b1/cancel", dict(fixture("batch_running"), state="cancelling"), status=202)
    api.json("DELETE", "/v1/batches/b1", dict(fixture("batch_succeeded"), files_deleted="2026-12-16T12:00:00Z"))
    assert client.cancel_batch("b1").state == "cancelling"
    assert client.delete_batch_files("b1").files_deleted is not None


def test_upload_in_parts_resumes(api: MockAPI, client: mollusk.Client, tmp_path: Path) -> None:
    part = 256 * 1024
    data = bytes(range(256)) * (part * 5 // 2 // 256)  # 2.5 parts
    src = tmp_path / "big.csv"
    src.write_bytes(data)
    received = bytearray()
    log: List[str] = []
    state = {"fail_once": True}

    def session(req: httpx.Request) -> httpx.Response:
        rng = req.headers["content-range"]
        log.append(rng)
        assert "authorization" not in req.headers
        if rng.startswith("bytes */"):
            return httpx.Response(308, headers={"Range": f"bytes=0-{len(received) - 1}"} if received else {})
        first = int(rng.split()[1].split("-")[0])
        if first == part and state["fail_once"]:
            state["fail_once"] = False
            raise httpx.WriteError("connection reset", request=req)
        assert first == len(received)
        received.extend(req.read())
        if len(received) == len(data):
            return httpx.Response(200)
        return httpx.Response(308, headers={"Range": f"bytes=0-{len(received) - 1}"})

    api.add("PUT", "/session/abc", session)
    client.upload_batch_file("https://upload.example.test/session/abc", src, part_size=part)
    assert bytes(received) == data
    total = len(data)
    assert log == [
        f"bytes 0-{part - 1}/{total}",
        f"bytes {part}-{2 * part - 1}/{total}",
        f"bytes */{total}",
        f"bytes {part}-{2 * part - 1}/{total}",
        f"bytes {2 * part}-{total - 1}/{total}",
    ]


def test_upload_single_put_must_finish(api: MockAPI, client: mollusk.Client, tmp_path: Path) -> None:
    src = tmp_path / "in.csv"
    src.write_text("address\nx\n")
    api.add("PUT", "/session/abc", httpx.Response(308))
    with pytest.raises(mollusk.APIError):
        client.upload_batch_file("https://upload.example.test/session/abc", src)
    with pytest.raises(ValueError):
        client.upload_batch_file("https://upload.example.test/session/abc", src, part_size=1000)

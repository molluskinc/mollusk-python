from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Callable, Dict, List

import httpx
import pytest

import mollusk
from conftest import LIMIT_HEADERS, MockAPI, fixture
from mollusk import cli


@pytest.fixture(autouse=True)
def _mock_client(monkeypatch: pytest.MonkeyPatch, make_client: Callable[..., Any]) -> None:
    monkeypatch.setattr(cli, "_client", lambda args: make_client(max_retries=args.max_retries))


def run(argv: List[str], capsys: pytest.CaptureFixture[str]) -> Any:
    code = cli.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def test_geocode_table(api: MockAPI, capsys: pytest.CaptureFixture[str]) -> None:
    api.json("POST", "/v1/geocode", fixture("geocode_ok"))
    code, out, _ = run(["geocode", "10 Main, Springfield, ZZ 00002"], capsys)
    assert code == 0
    assert "rooftop" in out and "30.000203, -139.998951" in out and "zip: 00002 -> 00001" in out
    assert "attribution:" in out
    assert "8f364267116ab74" in out


def test_geocode_json_and_parts(api: MockAPI, capsys: pytest.CaptureFixture[str]) -> None:
    api.json("POST", "/v1/geocode", fixture("geocode_ambiguous"))
    code, out, _ = run(["geocode", "--street", "10 Main St", "--state", "ZZ", "--json"], capsys)
    assert code == 0
    assert json.loads(out)["result"]["code"] == "AMBIGUOUS"
    assert api.body() == {"street": "10 Main St", "state": "ZZ"}


def test_geocode_candidates_table(api: MockAPI, capsys: pytest.CaptureFixture[str]) -> None:
    api.json("POST", "/v1/geocode", fixture("geocode_ambiguous"))
    _, out, _ = run(["geocode", "--street", "10 Main St", "--state", "ZZ"], capsys)
    assert "c1.ZZ.99003.main_20st.10.00003" in out


def test_reverse_negative_longitude(api: MockAPI, capsys: pytest.CaptureFixture[str]) -> None:
    api.json("POST", "/v1/reverse", fixture("reverse"))
    code, out, _ = run(["reverse", "30.00018", "-139.99896", "--inside-parcel"], capsys)
    assert code == 0 and "inside_parcel" in out
    assert api.body() == {"lat": 30.00018, "lon": -139.99896, "inside_parcel": True}


def test_api_error_exit_code(api: MockAPI, capsys: pytest.CaptureFixture[str]) -> None:
    api.error("POST", "/v1/geocode", 401, "invalid_key")
    code, _, err = run(["geocode", "x", "--max-retries", "0"], capsys)
    assert code == 1 and "invalid_key" in err


def test_usage_plans_version_parcel(api: MockAPI, capsys: pytest.CaptureFixture[str]) -> None:
    api.json("GET", "/v1/usage", fixture("usage"))
    api.json("GET", "/v1/plans", fixture("plans"))
    api.json("GET", "/v1/version", fixture("version"))
    api.json("GET", "/v1/parcels/99001.12-0034", fixture("parcel"))
    assert "8766" in run(["usage"], capsys)[1]
    assert "example_small" in run(["plans"], capsys)[1]
    assert "2026m12d" in run(["version"], capsys)[1]
    out = run(["parcel", "99001.12-0034"], capsys)[1]
    assert "building 1: 180.5 m2" in out and "rooftop" in out
    assert json.loads(run(["version", "--json"], capsys)[1])["data_built"] == "2026-12-12"


def _bulk_echo(codes: Dict[int, str]) -> Callable[[httpx.Request], httpx.Response]:
    """A bulk endpoint that answers each item OK, or with the error code given for its id."""

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        items = body.get("addresses") or body.get("points")
        results = []
        for i, it in enumerate(items):
            err = codes.pop(it["id"], None)
            if err:
                results.append({"index": i, "id": it["id"], "error": {"code": err, "message": err}})
            else:
                results.append(
                    {
                        "index": i,
                        "id": it["id"],
                        "code": "OK",
                        "accuracy": "rooftop",
                        "lat": 30.0,
                        "lon": -139.9,
                        "h3": "8f364266dc8c8ac",
                        "confidence": 0.9,
                        "address": {"formatted": it.get("address", "pt"), "city": "Springfield", "state": "ZZ"},
                        "corrections": [],
                    }
                )
        return httpx.Response(
            200,
            headers=LIMIT_HEADERS,
            json={
                "request_id": "r",
                "results": results,
                "data_version": "2026m12d",
                "code_version": "0.1.0",
                "attribution": ["Public parcel, building footprint and address data"],
            },
        )

    return handler


def _write_input(path: Path, n: int) -> None:
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["my_id", "address"])
        for i in range(1, n + 1):
            w.writerow([f"r{i}", f"{i} Main St, Springfield, ZZ 00001"])


def test_batch_csv_chunks_and_paces(
    api: MockAPI, tmp_path: Path, capsys: pytest.CaptureFixture[str], sleeps: List[float]
) -> None:
    src, dst = tmp_path / "in.csv", tmp_path / "out.csv"
    _write_input(src, 60)
    api.add("POST", "/v1/geocode/bulk", _bulk_echo({3: "not_answered", 5: "bad_request"}))
    code, _, err = run(["batch", str(src), "-o", str(dst), "--column", "address"], capsys)
    assert code == 0, err
    rows = list(csv.DictReader(dst.open()))
    assert len(rows) == 60
    assert rows[0]["my_id"] == "r1" and rows[0]["geo_code"] == "OK" and rows[0]["geo_lat"] == "30.0"
    assert rows[2]["geo_code"] == "OK"  # not_answered was sent again
    assert rows[4]["geo_code"] == "" and rows[4]["geo_error"].startswith("bad_request")
    assert rows[0]["geo_h3"] == "8f364266dc8c8ac" and rows[4]["geo_h3"] == ""
    # new result columns only ever go at the end, so readers by position keep working
    header = next(csv.reader(dst.open()))
    assert header[-2:] == ["geo_source_id", "geo_h3"]
    sizes = [len(json.loads(r.content)["addresses"]) for r in api.requests]
    # first call 25 items, the resend of one item, then chunks of 2 x the key's rate (10/s)
    assert sizes[:2] == [25, 1] and set(sizes[2:]) <= {20, 15} and sum(sizes) == 61
    assert sleeps, "calls were paced to the key's rate"


def test_batch_resume(api: MockAPI, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src, dst = tmp_path / "in.csv", tmp_path / "out.csv"
    _write_input(src, 30)
    api.add("POST", "/v1/geocode/bulk", _bulk_echo({}))
    assert run(["batch", str(src), "-o", str(dst), "--chunk-size", "10"], capsys)[0] == 0
    lines = dst.read_text().splitlines()
    dst.write_text("\n".join(lines[:13]) + "\n")  # as if stopped after 12 rows
    api.requests.clear()
    code, _, err = run(["batch", str(src), "-o", str(dst), "--chunk-size", "10", "--resume"], capsys)
    assert code == 0 and "resuming after 12 rows" in err
    rows = list(csv.DictReader(dst.open()))
    assert [r["my_id"] for r in rows] == [f"r{i}" for i in range(1, 31)]
    assert json.loads(api.requests[0].content)["addresses"][0]["id"] == 13


def test_batch_refuses_existing_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src, dst = tmp_path / "in.csv", tmp_path / "out.csv"
    _write_input(src, 1)
    dst.write_text("x\n")
    with pytest.raises(SystemExit):
        cli.main(["batch", str(src), "-o", str(dst)])


def test_batch_missing_column(tmp_path: Path) -> None:
    src = tmp_path / "in.csv"
    _write_input(src, 1)
    with pytest.raises(SystemExit) as e:
        cli.main(["batch", str(src), "-o", str(tmp_path / "o.csv"), "--column", "addr"])
    assert "addr" in str(e.value)


def test_batch_reverse(api: MockAPI, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src, dst = tmp_path / "in.csv", tmp_path / "out.csv"
    src.write_text("lat,lng\n30.00018,-139.99896\nbad,1\n")
    api.add("POST", "/v1/reverse/bulk", _bulk_echo({}))
    code, _, err = run(
        ["batch", str(src), "-o", str(dst), "--reverse", "--lon-column", "lng", "--inside-parcel"], capsys
    )
    assert code == 0, err
    body = json.loads(api.requests[0].content)
    assert body["inside_parcel"] is True
    assert body["points"] == [{"id": 1, "lat": 30.00018, "lon": -139.99896}, {"id": 2, "lon": 1.0}]


def test_jobs_run_checks_columns(tmp_path: Path) -> None:
    src = tmp_path / "in.csv"
    _write_input(src, 1)  # has my_id, which a batch file may not hold
    with pytest.raises(SystemExit) as e:
        cli.main(["jobs", "run", str(src), "-o", str(tmp_path / "o.csv")])
    assert "my_id" in str(e.value)


def test_jobs_list_and_get(api: MockAPI, capsys: pytest.CaptureFixture[str]) -> None:
    api.json("GET", "/v1/batches", fixture("batch_list"))
    api.json("GET", "/v1/batches/b_1", fixture("batch_succeeded"))
    out = run(["jobs", "list"], capsys)[1]
    assert "b_2" in out and "--cursor c_next" in out
    out = run(["jobs", "get", "b_1"], capsys)[1]
    assert "succeeded" in out and "NO_MATCH 1" in out


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert mollusk.__version__ in capsys.readouterr().out

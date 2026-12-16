"""Test helpers: every HTTP call goes to an in-process mock. No test reaches the network or needs a real key."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import httpx
import pytest

import mollusk

FIXTURES = Path(__file__).parent / "fixtures"
TEST_KEY = "mgk_test_not_a_real_key"
LIMIT_HEADERS = {
    "X-Request-Id": "0123456789abcdef01234568",
    "X-RateLimit-Limit": "10",
    "X-Quota-Limit": "10000",
    "X-Quota-Remaining": "8766",
    "X-Quota-Reset": "2027-01-01T00:00:00Z",
}


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text())


Reply = Union[httpx.Response, Callable[[httpx.Request], httpx.Response]]


class MockAPI:
    """Routes (method, path) to queued replies and records every request."""

    def __init__(self) -> None:
        self.routes: Dict[Tuple[str, str], List[Reply]] = {}
        self.requests: List[httpx.Request] = []

    def add(self, method: str, path: str, *replies: Reply) -> None:
        self.routes.setdefault((method, path), []).extend(replies)

    def json(
        self, method: str, path: str, body: Any, status: int = 200, headers: Optional[Dict[str, str]] = None
    ) -> None:
        h = dict(LIMIT_HEADERS)
        h.update(headers or {})
        self.add(method, path, httpx.Response(status, json=body, headers=h))

    def error(self, method: str, path: str, status: int, code: str, headers: Optional[Dict[str, str]] = None) -> None:
        body = {"error": {"code": code, "message": f"{code} message", "request_id": "rid_" + code}}
        self.add(
            method, path, httpx.Response(status, json=body, headers={"X-Request-Id": "rid_" + code, **(headers or {})})
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method, request.url.path)
        queue = self.routes.get(key)
        if not queue:
            return httpx.Response(
                404, json={"error": {"code": "not_found", "message": f"no mock for {key}", "request_id": "x"}}
            )
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if callable(reply) and not isinstance(reply, httpx.Response):
            return reply(request)
        return reply

    def body(self, i: int = -1) -> Any:
        return json.loads(self.requests[i].content)


@pytest.fixture
def api() -> MockAPI:
    return MockAPI()


@pytest.fixture
def sleeps() -> List[float]:
    return []


@pytest.fixture
def make_client(api: MockAPI, sleeps: List[float]) -> Callable[..., mollusk.Client]:
    def make(**kw: Any) -> mollusk.Client:
        kw.setdefault("api_key", TEST_KEY)
        http = httpx.Client(transport=httpx.MockTransport(api.handler))
        c = mollusk.Client(http_client=http, base_url="https://api.example.test", **kw)
        c._sleep = sleeps.append
        return c

    return make


@pytest.fixture
def client(make_client: Callable[..., mollusk.Client]) -> mollusk.Client:
    return make_client()


@pytest.fixture(autouse=True)
def _no_env_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MOLLUSK_API_KEY", raising=False)
    monkeypatch.delenv("MOLLUSK_BASE_URL", raising=False)

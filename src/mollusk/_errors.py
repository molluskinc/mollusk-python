"""Exceptions. Every API error has the same body: {"error": {"code", "message", "request_id"}}.

Codes are stable and messages may change, so match on the class or on ``.code``, never on ``.message``.
A code this client does not know is mapped by its HTTP status.
"""

from __future__ import annotations

from typing import Dict, Mapping, Optional, Type

__all__ = [
    "APIConnectionError",
    "APIError",
    "APITimeoutError",
    "AuthenticationError",
    "BadRequestError",
    "BatchFailedError",
    "ConflictError",
    "GoneError",
    "InternalServerError",
    "MethodNotAllowedError",
    "MissingAPIKeyError",
    "MolluskError",
    "NotFoundError",
    "NotImplementedByServerError",
    "PaymentRequiredError",
    "PermissionDeniedError",
    "RateLimitError",
    "RequestTooLargeError",
    "ServiceUnavailableError",
    "TestKeyNotAllowedError",
    "error_for",
]


class MolluskError(Exception):
    """Base class of every exception this package raises."""


class MissingAPIKeyError(MolluskError):
    """No API key: pass api_key= or set MOLLUSK_API_KEY."""


class APIConnectionError(MolluskError):
    """The API could not be reached (DNS, connection, TLS), after the retries."""


class APITimeoutError(APIConnectionError):
    """The API did not answer within the timeout, after the retries."""


class BatchFailedError(MolluskError):
    """A batch ended in a state other than succeeded (failed, cancelled or expired)."""

    def __init__(self, message: str, batch: object = None) -> None:
        super().__init__(message)
        self.batch = batch


class APIError(MolluskError):
    """An error answer from the API.

    Attributes: ``status`` (HTTP status), ``code`` (the stable error code, or None when the body was not the
    API's error form), ``message``, ``request_id`` (quote it to support) and ``headers``.
    """

    status: int
    code: Optional[str]

    def __init__(
        self,
        message: str,
        *,
        status: int,
        code: Optional[str] = None,
        request_id: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id
        self.headers: Dict[str, str] = dict(headers or {})
        super().__init__(self.__str__())

    def __str__(self) -> str:
        rid = f" (request_id {self.request_id})" if self.request_id else ""
        return f"{self.status} {self.code or 'error'}: {self.message}{rid}"


class BadRequestError(APIError):
    """400 bad_request: a missing or conflicting part, an unknown field, a value out of range."""


class TestKeyNotAllowedError(BadRequestError):
    """400 test_key_not_allowed: a test key on a batch endpoint; batch files need a live key."""

    __test__ = False  # not a pytest test class


class AuthenticationError(APIError):
    """401 missing_key, invalid_key or expired_key."""


class PaymentRequiredError(APIError):
    """402 quota_exceeded, free_network_exhausted or payment_required."""


class PermissionDeniedError(APIError):
    """403 key_revoked."""


class NotFoundError(APIError):
    """404 not_found: no such parcel in this data version, no such batch, or no such endpoint."""


class MethodNotAllowedError(APIError):
    """405 method_not_allowed."""


class ConflictError(APIError):
    """409 conflict: the batch's state does not allow it."""


class GoneError(APIError):
    """410 gone: the batch's files were deleted."""


class RequestTooLargeError(APIError):
    """413 request_too_large: over 8 KB (a bulk body: over 1 MB)."""


class RateLimitError(APIError):
    """429 rate_limited, after the retries. ``retry_after`` is the server's wait in seconds."""

    @property
    def retry_after(self) -> Optional[float]:
        return parse_retry_after(self.headers.get("retry-after"))


class InternalServerError(APIError):
    """500 internal, and 502 or 504 from the load balancer (their body may not be JSON). Not counted."""


class NotImplementedByServerError(APIError):
    """501 not_implemented: batch files are not set up on this copy of the service."""


class ServiceUnavailableError(APIError):
    """503 not_ready (the service is starting; it sends Retry-After) or not_available (test keys cannot be
    answered just now; use a live key). Not counted."""


_BY_STATUS: Dict[int, Type[APIError]] = {
    400: BadRequestError,
    401: AuthenticationError,
    402: PaymentRequiredError,
    403: PermissionDeniedError,
    404: NotFoundError,
    405: MethodNotAllowedError,
    409: ConflictError,
    410: GoneError,
    413: RequestTooLargeError,
    429: RateLimitError,
    500: InternalServerError,
    501: NotImplementedByServerError,
    503: ServiceUnavailableError,
}

_BY_CODE: Dict[str, Type[APIError]] = {
    "bad_request": BadRequestError,
    "test_key_not_allowed": TestKeyNotAllowedError,
    "missing_key": AuthenticationError,
    "invalid_key": AuthenticationError,
    "expired_key": AuthenticationError,
    "quota_exceeded": PaymentRequiredError,
    "free_network_exhausted": PaymentRequiredError,
    "payment_required": PaymentRequiredError,
    "key_revoked": PermissionDeniedError,
    "not_found": NotFoundError,
    "method_not_allowed": MethodNotAllowedError,
    "conflict": ConflictError,
    "gone": GoneError,
    "request_too_large": RequestTooLargeError,
    "rate_limited": RateLimitError,
    "internal": InternalServerError,
    "not_implemented": NotImplementedByServerError,
    "not_ready": ServiceUnavailableError,
    "not_available": ServiceUnavailableError,
}

#: Every error code the API documents.
KNOWN_CODES = frozenset(_BY_CODE)


def error_for(
    status: int,
    code: Optional[str],
    message: str,
    request_id: Optional[str] = None,
    headers: Optional[Mapping[str, str]] = None,
) -> APIError:
    """The exception for an error answer: by code when known, else by status."""
    cls = _BY_CODE.get(code or "")
    if cls is None:
        cls = _BY_STATUS.get(status)
    if cls is None:
        cls = InternalServerError if status >= 500 else APIError
    return cls(message, status=status, code=code, request_id=request_id, headers=headers)


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    """Retry-After in seconds. The API sends whole seconds; an HTTP date is also read."""
    if value is None or value == "":
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    import email.utils
    import time

    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    return max(0.0, when.timestamp() - time.time())

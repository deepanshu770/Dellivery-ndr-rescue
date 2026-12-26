"""Typed TMS HTTP exceptions and uniform error envelope parser."""

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.core.security import scrub_pii_text


class TMSError(Exception):
    """Base exception for all Dellivery TMS integration failures."""

    retryable: bool = False

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int | None = None,
        retryable: bool | None = None,
    ) -> None:
        clean_message = scrub_pii_text(message)
        super().__init__(f"[{code}] {clean_message}")
        self.code = code
        self.message = clean_message
        self.http_status = http_status
        if retryable is not None:
            self.retryable = retryable


class TMSRateLimitError(TMSError):
    """HTTP 429 Too Many Requests with optional Retry-After delay."""

    retryable = True

    def __init__(
        self,
        code: str = "RATE_LIMITED",
        message: str = "TMS rate limit exceeded",
        *,
        http_status: int = 429,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(code, message, http_status=http_status, retryable=True)
        self.retry_after_seconds = retry_after_seconds


class TMSUpstreamError(TMSError):
    """Retryable HTTP 5xx server error from TMS."""

    retryable = True


class TMSCircuitOpenError(TMSError):
    """Fast-fail error raised when the TMS circuit breaker is OPEN during an outage."""

    retryable = True

    def __init__(self, message: str = "TMS circuit breaker is OPEN") -> None:
        super().__init__("CIRCUIT_OPEN", message, http_status=503, retryable=True)


class TMSTransportError(TMSError):
    """Retryable network timeout or transport-level failure."""

    retryable = True


class TMSAuthError(TMSError):
    """Terminal HTTP 401/403 authentication or authorization failure."""

    retryable = False


class TMSNotFoundError(TMSError):
    """Terminal HTTP 404 resource not found error."""

    retryable = False


class TMSValidationError(TMSError):
    """Terminal HTTP 400/422 payload or domain validation error."""

    retryable = False


class TMSConflictError(TMSError):
    """Terminal HTTP 409 conflict error."""

    retryable = False


def parse_retry_after(header_value: str | None) -> float | None:
    """Parse an HTTP Retry-After header (seconds or HTTP-date) safely."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        delta = (dt - datetime.now(UTC)).total_seconds()
        return max(0.0, delta)
    except (TypeError, ValueError):
        return None


def _extract_error_fields(response: httpx.Response) -> tuple[str, str]:
    """Extract (code, message) from uniform TMS envelope or fallback safely."""
    fallback_code = f"HTTP_{response.status_code}"
    try:
        body: Any = response.json()
    except Exception:
        snippet = scrub_pii_text(response.text[:300]).strip()
        return fallback_code, snippet or response.reason_phrase or "Unexpected TMS error"

    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or fallback_code)
            message = str(err.get("message") or response.reason_phrase or "TMS error")
            return code, scrub_pii_text(message)
        if "code" in body or "message" in body:
            code = str(body.get("code") or fallback_code)
            message = str(body.get("message") or response.reason_phrase or "TMS error")
            return code, scrub_pii_text(message)
        if "detail" in body:
            return fallback_code, scrub_pii_text(str(body["detail"]))

    return fallback_code, scrub_pii_text(str(body)[:300])


def parse_tms_error(response: httpx.Response) -> TMSError:
    """Convert an unsuccessful httpx.Response into a typed TMSError subclass."""
    status = response.status_code
    code, message = _extract_error_fields(response)

    if status == 429:
        retry_after = parse_retry_after(response.headers.get("Retry-After"))
        return TMSRateLimitError(
            code=code if code != "HTTP_429" else "RATE_LIMITED",
            message=message,
            http_status=status,
            retry_after_seconds=retry_after,
        )
    if status >= 500:
        return TMSUpstreamError(code=code, message=message, http_status=status)
    if status in (401, 403):
        return TMSAuthError(code=code, message=message, http_status=status)
    if status == 404:
        return TMSNotFoundError(code=code, message=message, http_status=status)
    if status == 409:
        return TMSConflictError(code=code, message=message, http_status=status)
    return TMSValidationError(code=code, message=message, http_status=status)

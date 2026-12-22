"""Unit tests for TMS error parsing, priority rate limiter, and pure reconciler."""

import asyncio

import httpx
import pytest

from app.core.security import hash_tenant_key
from app.domain.enums import TmsActionType
from app.integrations.tms.errors import (
    TMSAuthError,
    TMSConflictError,
    TMSNotFoundError,
    TMSRateLimitError,
    TMSUpstreamError,
    TMSValidationError,
    parse_tms_error,
)
from app.integrations.tms.rate_limiter import Priority, TenantRateLimiter
from app.integrations.tms.reconciler import is_mutation_reflected


class _FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        # Yield twice so concurrent tasks created in the same tick can enqueue before time advances.
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.sleeps.append(seconds)
        self.now += seconds


# ---------------------------------------------------------------------------
# Errors & Envelope Parser
# ---------------------------------------------------------------------------


def test_parse_tms_error_envelopes_and_non_json_fallback() -> None:
    resp_422 = httpx.Response(
        422,
        json={"error": {"code": "BAD_SLOT", "message": "Invalid delivery slot"}},
    )
    err_422 = parse_tms_error(resp_422)
    assert isinstance(err_422, TMSValidationError)
    assert err_422.retryable is False
    assert err_422.code == "BAD_SLOT"
    assert err_422.http_status == 422

    resp_401 = httpx.Response(
        401,
        json={"error": {"code": "UNAUTHORIZED", "message": "Invalid token"}},
    )
    err_401 = parse_tms_error(resp_401)
    assert isinstance(err_401, TMSAuthError)
    assert err_401.retryable is False

    resp_404 = httpx.Response(
        404,
        json={"error": {"code": "NOT_FOUND", "message": "No such shipment"}},
    )
    assert isinstance(parse_tms_error(resp_404), TMSNotFoundError)

    resp_409 = httpx.Response(
        409,
        json={"error": {"code": "CONFLICT", "message": "Conflict"}},
    )
    assert isinstance(parse_tms_error(resp_409), TMSConflictError)

    resp_429 = httpx.Response(
        429,
        headers={"Retry-After": "4.5"},
        json={"error": {"code": "RATE_LIMIT", "message": "Slow down"}},
    )
    err_429 = parse_tms_error(resp_429)
    assert isinstance(err_429, TMSRateLimitError)
    assert err_429.retryable is True
    assert err_429.retry_after_seconds == pytest.approx(4.5)

    resp_502_html = httpx.Response(502, text="<html><body>502 Bad Gateway</body></html>")
    err_502 = parse_tms_error(resp_502_html)
    assert isinstance(err_502, TMSUpstreamError)
    assert err_502.retryable is True
    assert err_502.code == "HTTP_502"
    assert "Bad Gateway" in err_502.message


# ---------------------------------------------------------------------------
# Pure Reconciler (All 5 Verified TMS Actions)
# ---------------------------------------------------------------------------


def test_reconciler_reattempt_matches_next_attempt_or_timeline() -> None:
    payload = {"date": "2026-12-23", "slot": "afternoon", "note": "call before"}
    live_match = {
        "awb": "DLV123",
        "status": "REATTEMPT_SCHEDULED",
        "next_attempt": {"date": "2026-12-23", "slot": "afternoon"},
        "timeline": [
            {"event": "REATTEMPT_SCHEDULED", "detail": "2026-12-23 afternoon: call before"}
        ],
    }
    assert is_mutation_reflected(TmsActionType.REATTEMPT, payload, live_match) is True

    live_mismatch_slot = {
        "awb": "DLV123",
        "status": "REATTEMPT_SCHEDULED",
        "next_attempt": {"date": "2026-12-23", "slot": "evening"},
        "timeline": [],
    }
    assert is_mutation_reflected(TmsActionType.REATTEMPT, payload, live_mismatch_slot) is False

    live_unmutated = {"awb": "DLV123", "status": "NDR", "next_attempt": None, "timeline": []}
    assert is_mutation_reflected(TmsActionType.REATTEMPT, payload, live_unmutated) is False


def test_reconciler_address_payment_opt_out_and_rto() -> None:
    addr_payload = {
        "line1": "Flat 101, Probe Residency",
        "landmark": "Near Metro Gate",
        "city": "Bengaluru",
        "pincode": "560038",
    }
    live_addr_ok = {
        "status": "REATTEMPT_SCHEDULED",
        "address": {
            "line1": "flat 101,  probe residency",
            "landmark": "near metro gate",
            "city": "Bengaluru",
            "pincode": "560038",
        },
    }
    live_addr_wrong_pin = {
        "status": "NDR",
        "address": {
            "line1": "Flat 101, Probe Residency",
            "landmark": "Near Metro Gate",
            "city": "Bengaluru",
            "pincode": "400013",
        },
    }
    assert is_mutation_reflected(TmsActionType.ADDRESS, addr_payload, live_addr_ok) is True
    assert is_mutation_reflected(TmsActionType.ADDRESS, addr_payload, live_addr_wrong_pin) is False

    # Payment mode -> PREPAID_PENDING
    assert (
        is_mutation_reflected(
            TmsActionType.PAYMENT_MODE,
            {"mode": "prepaid"},
            {"status": "NDR", "payment_mode": "PREPAID_PENDING"},
        )
        is True
    )
    assert (
        is_mutation_reflected(
            TmsActionType.PAYMENT_MODE,
            {"mode": "prepaid"},
            {"status": "NDR", "payment_mode": "COD"},
        )
        is False
    )

    # Opt-out
    assert (
        is_mutation_reflected(TmsActionType.OPT_OUT, {}, {"status": "NDR", "opted_out": True})
        is True
    )
    assert (
        is_mutation_reflected(
            TmsActionType.OPT_OUT,
            {},
            {"status": "NDR", "opted_out": False, "timeline": [{"event": "CUSTOMER_OPTED_OUT"}]},
        )
        is True
    )
    assert (
        is_mutation_reflected(TmsActionType.OPT_OUT, {}, {"status": "NDR", "opted_out": False})
        is False
    )

    # RTO
    assert (
        is_mutation_reflected(
            TmsActionType.RTO,
            {"reason": "Customer refused"},
            {"status": "RTO_CONFIRMED"},
        )
        is True
    )
    assert (
        is_mutation_reflected(
            TmsActionType.RTO,
            {"reason": "Customer refused"},
            {"status": "NDR", "timeline": []},
        )
        is False
    )


# ---------------------------------------------------------------------------
# Per-Key Priority Token Bucket Rate Limiter
# ---------------------------------------------------------------------------


async def test_rate_limiter_per_key_isolation_and_priority_preemption() -> None:
    clock = _FakeClock(start=0.0)
    limiter = TenantRateLimiter(rpm=24, capacity=1.0, clock=clock, sleeper=clock.sleep)

    key_a = "dlv_tenant_a_secret_key"
    key_b = "dlv_tenant_b_secret_key"

    # Exhaust tenant A's 1-token burst
    await limiter.acquire(key_a, priority=Priority.HIGH)
    assert clock.sleeps == []

    # Tenant B is completely isolated and acquires immediately without sleeping
    await limiter.acquire(key_b, priority=Priority.LOW)
    assert clock.sleeps == []

    # Now queue multiple LOW and HIGH waiters on tenant A while token bucket is empty.
    order: list[str] = []

    async def worker(label: str, prio: Priority) -> None:
        await limiter.acquire(key_a, priority=prio)
        order.append(label)

    # Launch LOW tasks first, then HIGH tasks while LOW-1 is sleeping for the next token.
    t_low1 = asyncio.create_task(worker("low-1", Priority.LOW))
    await asyncio.sleep(0)  # allow low-1 to enter sleeper
    t_low2 = asyncio.create_task(worker("low-2", Priority.LOW))
    t_high1 = asyncio.create_task(worker("high-1", Priority.HIGH))
    t_high2 = asyncio.create_task(worker("high-2", Priority.HIGH))

    await asyncio.gather(t_low1, t_low2, t_high1, t_high2)

    # Strictly all HIGH waiters dequeue ahead of ALL LOW waiters
    assert order == ["high-1", "high-2", "low-1", "low-2"]


async def test_rate_limiter_notify_rate_limited_pushes_cooldown() -> None:
    clock = _FakeClock(start=10.0)
    limiter = TenantRateLimiter(rpm=24, capacity=4.0, clock=clock, sleeper=clock.sleep)

    key = "dlv_tenant_cooldown_key"
    tenant_hash = hash_tenant_key(key)

    # Even though capacity was 4.0, a 429 Retry-After=12s blocks immediate requests
    limiter.notify_rate_limited(tenant_hash, retry_after_seconds=12.0)
    await limiter.acquire(key, priority=Priority.HIGH)

    assert clock.now >= 22.0
    assert sum(clock.sleeps) >= 12.0

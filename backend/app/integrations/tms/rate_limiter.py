"""Per-tenant priority token-bucket rate limiter for the Dellivery TMS API."""

import asyncio
import heapq
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import IntEnum

from app.core.config import get_settings
from app.core.security import hash_tenant_key


class Priority(IntEnum):
    """Scheduling priority: HIGH preempts background LOW polling."""

    HIGH = 0
    LOW = 1


@dataclass(order=True)
class _Waiter:
    priority: int
    seq: int
    cancelled: bool = field(default=False, compare=False)


class _TenantBucket:
    """Token bucket with min-heap priority waiter queue and 429 cooldown."""

    def __init__(self, *, rpm: int, capacity: float, now: float) -> None:
        self.rpm = max(1, rpm)
        self.refill_rate = self.rpm / 60.0
        self.capacity = max(1.0, capacity)
        self.tokens = self.capacity
        self.last_refill = now
        self.blocked_until = 0.0
        self.waiters: list[_Waiter] = []
        self.seq_counter = 0
        self.sleeping = False
        self.notify_event = asyncio.Event()

    def refill(self, now: float) -> None:
        if now <= self.last_refill:
            return
        elapsed = now - self.last_refill
        self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_rate)
        self.last_refill = now

    def seconds_until_next_token(self, now: float) -> float:
        blocked_wait = max(0.0, self.blocked_until - now)
        token_wait = 0.0 if self.tokens >= 1.0 else (1.0 - self.tokens) / self.refill_rate
        return max(blocked_wait, token_wait)

    def top_active_waiter(self) -> _Waiter | None:
        while self.waiters and self.waiters[0].cancelled:
            heapq.heappop(self.waiters)
        return self.waiters[0] if self.waiters else None

    def notify_all(self) -> None:
        self.notify_event.set()
        self.notify_event = asyncio.Event()


class TenantRateLimiter:
    """In-memory registry of per-tenant priority token buckets keyed by tenant_key_hash."""

    def __init__(
        self,
        *,
        rpm: int | None = None,
        capacity: float | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        settings = get_settings()
        self.rpm = rpm if rpm is not None else settings.tms_rpm_budget
        # Default burst capacity of min(rpm, 4) keeps bursts safe under the 30 RPM cap
        # while allowing immediate sequential calls (e.g. write + reconciliation GET).
        self.capacity = float(capacity) if capacity is not None else float(min(self.rpm, 4))
        self._clock = clock
        self._sleeper = sleeper
        self._buckets: dict[str, _TenantBucket] = {}

    @property
    def sleeper(self) -> Callable[[float], Awaitable[None]]:
        """Expose configured async sleep hook for coordinated client backoffs."""
        return self._sleeper

    def _get_bucket(self, tenant_key_hash: str) -> _TenantBucket:
        bucket = self._buckets.get(tenant_key_hash)
        if bucket is None:
            bucket = _TenantBucket(
                rpm=self.rpm,
                capacity=self.capacity,
                now=self._clock(),
            )
            self._buckets[tenant_key_hash] = bucket
        return bucket

    def notify_rate_limited(self, tenant_key_hash: str, retry_after_seconds: float) -> None:
        """Push bucket availability forward after an HTTP 429 Retry-After response."""
        bucket = self._get_bucket(tenant_key_hash)
        now = self._clock()
        delay = max(0.0, float(retry_after_seconds))
        target = now + delay
        bucket.blocked_until = max(bucket.blocked_until, target)
        bucket.tokens = 0.0
        bucket.last_refill = max(
            bucket.last_refill,
            bucket.blocked_until - (1.0 / bucket.refill_rate),
        )
        bucket.notify_all()

    async def acquire(self, tms_api_key: str, priority: Priority = Priority.HIGH) -> None:
        """Acquire one request token for the key's tenant, strictly serving HIGH before LOW."""
        tenant_key_hash = hash_tenant_key(tms_api_key)
        bucket = self._get_bucket(tenant_key_hash)

        now = self._clock()
        bucket.refill(now)
        if (
            bucket.top_active_waiter() is None
            and now >= bucket.blocked_until
            and bucket.tokens >= 1.0
        ):
            bucket.tokens -= 1.0
            return

        bucket.seq_counter += 1
        waiter = _Waiter(priority=int(priority), seq=bucket.seq_counter)
        heapq.heappush(bucket.waiters, waiter)
        granted = False

        try:
            while True:
                now = self._clock()
                bucket.refill(now)
                top = bucket.top_active_waiter()
                wait_s = bucket.seconds_until_next_token(now)

                if top is waiter and wait_s <= 0.0:
                    heapq.heappop(bucket.waiters)
                    bucket.tokens -= 1.0
                    granted = True
                    bucket.notify_all()
                    return

                if not bucket.sleeping and wait_s > 0.0:
                    bucket.sleeping = True
                    try:
                        await self._sleeper(wait_s)
                    finally:
                        bucket.sleeping = False
                        bucket.notify_all()
                else:
                    event = bucket.notify_event
                    await event.wait()
        finally:
            if not granted:
                waiter.cancelled = True
                bucket.notify_all()

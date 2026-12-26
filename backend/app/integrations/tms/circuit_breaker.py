"""Thread-safe / async-safe circuit breaker for upstream TMS outage protection."""

import time
from collections.abc import Callable
from enum import Enum

from app.integrations.tms.errors import TMSCircuitOpenError


class CircuitState(str, Enum):
    """Circuit breaker lifecycle states."""

    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class TMSCircuitBreaker:
    """Trips on consecutive TMS 5xx/transport failures and probes once after cooldown."""

    def __init__(
        self,
        *,
        failure_threshold: int = 5,
        cooldown_seconds: float = 30.0,
        max_cooldown_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.base_cooldown_seconds = max(0.01, float(cooldown_seconds))
        self.max_cooldown_seconds = max(self.base_cooldown_seconds, float(max_cooldown_seconds))
        self._clock = clock

        self._state: CircuitState = CircuitState.CLOSED
        self._consecutive_failures: int = 0
        self._open_trips: int = 0
        self._opened_at: float | None = None
        self._half_open_probe_in_flight: bool = False

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    @property
    def current_cooldown_seconds(self) -> float:
        if self._open_trips <= 1:
            return self.base_cooldown_seconds
        return min(
            self.max_cooldown_seconds,
            self.base_cooldown_seconds * (2 ** (self._open_trips - 1)),
        )

    @property
    def state(self) -> CircuitState:
        if (
            self._state == CircuitState.OPEN
            and self._opened_at is not None
            and (self._clock() - self._opened_at) >= self.current_cooldown_seconds
        ):
            return CircuitState.HALF_OPEN
        return self._state

    @property
    def is_open(self) -> bool:
        return self.state == CircuitState.OPEN

    def before_call(self) -> bool:
        """Return True if a request is permitted, or raise TMSCircuitOpenError when OPEN."""
        cur = self.state
        if cur == CircuitState.CLOSED:
            return True
        if cur == CircuitState.HALF_OPEN:
            if not self._half_open_probe_in_flight:
                self._state = CircuitState.HALF_OPEN
                self._half_open_probe_in_flight = True
                return True
            raise TMSCircuitOpenError(
                "TMS circuit breaker half-open probe already in flight"
            )
        remaining = 0.0
        if self._opened_at is not None:
            remaining = max(
                0.0,
                self.current_cooldown_seconds - (self._clock() - self._opened_at),
            )
        raise TMSCircuitOpenError(
            f"TMS circuit breaker is OPEN; retrying probe in {remaining:.1f}s"
        )

    def record_success(self) -> None:
        """Reset failure counters and close circuit after a healthy TMS response."""
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._open_trips = 0
        self._opened_at = None
        self._half_open_probe_in_flight = False

    def record_upstream_failure(self) -> None:
        """Count an upstream 5xx/transport error and open circuit if threshold is reached."""
        self._half_open_probe_in_flight = False
        self._consecutive_failures += 1
        if self._state == CircuitState.HALF_OPEN or self._consecutive_failures >= self.failure_threshold:
            self._state = CircuitState.OPEN
            self._open_trips += 1
            self._opened_at = self._clock()

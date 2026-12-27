import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from src.core.exceptions import ExternalServiceUnavailableError


class CircuitState(str, Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_retries: int = 2
    backoff_seconds: float = 0.1
    max_retry_after_seconds: float = 5.0


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_seconds: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._failure_threshold = failure_threshold
        self._recovery_seconds = recovery_seconds
        self._clock = clock
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._opened_at: float | None = None
        self._probe_in_flight = False

    @property
    def state(self) -> CircuitState:
        return self._state

    def before_request(self) -> bool:
        if self._state == CircuitState.CLOSED:
            return False

        if self._state == CircuitState.OPEN:
            elapsed = self._clock() - (self._opened_at or 0.0)
            if elapsed < self._recovery_seconds:
                raise ExternalServiceUnavailableError(
                    "External service circuit breaker is open",
                    code="CHECKER_UNAVAILABLE",
                )
            self._state = CircuitState.HALF_OPEN
            self._probe_in_flight = True
            return True

        if self._probe_in_flight:
            raise ExternalServiceUnavailableError(
                "External service circuit breaker probe in flight",
                code="CHECKER_UNAVAILABLE",
            )
        self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._opened_at = None
        self._probe_in_flight = False

    def record_failure(self) -> None:
        self._probe_in_flight = False
        if self._state == CircuitState.HALF_OPEN:
            self._state = CircuitState.OPEN
            self._opened_at = self._clock()
            return

        self._failure_count += 1
        if self._failure_count >= self._failure_threshold:
            self._state = CircuitState.OPEN
            self._opened_at = self._clock()

    def release_probe(self) -> None:
        self._probe_in_flight = False

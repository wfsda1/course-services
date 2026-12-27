import asyncio
import logging
import random
from dataclasses import dataclass

import httpx

from src.core.exceptions import (
    ExternalServiceTimeoutError,
    ExternalServiceUnavailableError,
)
from src.infrastructure.http.resilience import CircuitBreaker, RetryPolicy

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True, slots=True)
class HttpClientConfig:
    base_url: str
    timeout_seconds: float = 2.0
    max_concurrency: int = 2
    retry: RetryPolicy = RetryPolicy()


def _parse_retry_after(header_value: str | None, max_seconds: float) -> float | None:
    if not header_value:
        return None
    try:
        delay = float(header_value.strip())
    except ValueError:
        return None
    if delay < 0:
        return None
    return min(delay, max_seconds)


QueryParamValue = str | int | float | bool | None


class ResilientHttpClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        config: HttpClientConfig,
        circuit_breaker: CircuitBreaker,
    ) -> None:
        self._client = client
        self._base_url = config.base_url.rstrip("/")
        self._timeout = config.timeout_seconds
        self._retry = config.retry
        self._circuit_breaker = circuit_breaker
        self._semaphore = asyncio.Semaphore(config.max_concurrency)

    def _compute_delay(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return retry_after
        base = self._retry.backoff_seconds * float(2**attempt)
        return base + random.uniform(0.0, base * 0.3)

    async def _send_once(
        self,
        method: str,
        url: str,
        params: dict[str, QueryParamValue] | None,
        json: dict[str, object] | None,
    ) -> httpx.Response:
        async with self._semaphore:
            async with asyncio.timeout(self._timeout):
                return await self._client.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    timeout=httpx.Timeout(self._timeout),
                )

    async def _execute_with_retries(
        self,
        method: str,
        url: str,
        params: dict[str, QueryParamValue] | None,
        json: dict[str, object] | None,
    ) -> httpx.Response:
        total_attempts = self._retry.max_retries + 1
        last_timeout: BaseException | None = None
        last_error: BaseException | None = None

        for attempt in range(total_attempts):
            retry_after: float | None = None
            try:
                response = await self._send_once(method, url, params, json)
                if response.status_code not in RETRYABLE_STATUS_CODES:
                    return response
                retry_after = _parse_retry_after(
                    response.headers.get("Retry-After"),
                    self._retry.max_retry_after_seconds,
                )
                last_error = ExternalServiceUnavailableError(
                    f"External service returned HTTP {response.status_code}",
                    code="CHECKER_UNAVAILABLE",
                )
                last_timeout = None
            except (TimeoutError, httpx.TimeoutException) as exc:
                last_timeout = exc
                last_error = None
            except (httpx.TransportError, httpx.StreamError, OSError) as exc:
                last_error = exc
                last_timeout = None

            if attempt < total_attempts - 1:
                delay = self._compute_delay(attempt, retry_after)
                logger.warning(
                    "External request %s %s failed (attempt %d/%d), retrying in %.3fs",
                    method,
                    url,
                    attempt + 1,
                    total_attempts,
                    delay,
                )
                await asyncio.sleep(delay)

        if last_timeout is not None:
            raise ExternalServiceTimeoutError(
                "External service timed out",
                code="CHECKER_TIMEOUT",
            ) from last_timeout
        if isinstance(last_error, ExternalServiceUnavailableError):
            raise last_error
        raise ExternalServiceUnavailableError(
            "External service is unavailable",
            code="CHECKER_UNAVAILABLE",
        ) from last_error

    async def request(
        self,
        method: str,
        path: str,
        params: dict[str, QueryParamValue] | None = None,
        json: dict[str, object] | None = None,
    ) -> httpx.Response:
        url = f"{self._base_url}/{path.lstrip('/')}" if path else self._base_url
        is_probe = self._circuit_breaker.before_request()
        try:
            response = await self._execute_with_retries(method, url, params, json)
        except (ExternalServiceTimeoutError, ExternalServiceUnavailableError) as exc:
            self._circuit_breaker.record_failure()
            raise exc
        except BaseException:
            if is_probe:
                self._circuit_breaker.release_probe()
            raise
        self._circuit_breaker.record_success()
        return response

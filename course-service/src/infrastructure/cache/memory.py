import time
from collections.abc import Callable

from src.domain.cache import CacheAdapter, RateLimiter, RateLimitResult


class NoOpCacheAdapter(CacheAdapter):
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        return None

    async def delete(self, *keys: str) -> None:
        return None

    async def delete_by_prefix(self, prefix: str) -> None:
        return None


class InMemoryCacheAdapter(CacheAdapter):
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._data: dict[str, tuple[str, float]] = {}

    def reset(self) -> None:
        self._data.clear()

    async def get(self, key: str) -> str | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        value, expires_at = entry
        if self._clock() >= expires_at:
            self._data.pop(key, None)
            return None
        return value

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        self._data[key] = (value, self._clock() + ttl_seconds)

    async def delete(self, *keys: str) -> None:
        for key in keys:
            self._data.pop(key, None)

    async def delete_by_prefix(self, prefix: str) -> None:
        to_remove = [k for k in self._data if k.startswith(prefix)]
        for key in to_remove:
            self._data.pop(key, None)


class InMemoryRateLimiter(RateLimiter):
    def __init__(
        self,
        limit: int,
        window_seconds: int,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._limit = limit
        self._window_seconds = window_seconds
        self._clock = clock
        self._windows: dict[tuple[str, int], int] = {}

    def reset(self) -> None:
        self._windows.clear()

    async def check(self, subject: str) -> RateLimitResult:
        now = self._clock()
        window_id = int(now // self._window_seconds)
        stale_keys = [k for k in self._windows if k[1] < window_id - 1]
        for stale_key in stale_keys:
            self._windows.pop(stale_key, None)

        key = (subject, window_id)
        count = self._windows.get(key, 0) + 1
        self._windows[key] = count

        remaining = max(0, self._limit - count)
        retry_after = max(1, int((window_id + 1) * self._window_seconds - now))
        return RateLimitResult(
            allowed=count <= self._limit,
            limit=self._limit,
            remaining=remaining,
            retry_after=retry_after,
        )

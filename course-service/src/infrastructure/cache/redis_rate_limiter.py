import logging
import time

from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.domain.cache import RateLimiter, RateLimitResult

logger = logging.getLogger(__name__)

_RATE_LIMIT_LUA = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
local ttl = redis.call('TTL', KEYS[1])
return {count, ttl}
"""


class RedisRateLimiter(RateLimiter):
    def __init__(self, client: Redis, limit: int, window_seconds: int) -> None:
        self._client = client
        self._limit = limit
        self._window_seconds = window_seconds

    async def check(self, subject: str) -> RateLimitResult:
        window_id = int(time.time() // self._window_seconds)
        key = f"rl:{subject}:{window_id}"
        try:
            res = await self._client.eval(
                _RATE_LIMIT_LUA, 1, key, str(self._window_seconds)
            )
            count = int(res[0])
            ttl = int(res[1])
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis rate limiter error for subject=%s: %s", subject, exc)
            return RateLimitResult(
                allowed=True,
                limit=self._limit,
                remaining=self._limit,
                retry_after=0,
            )

        remaining = max(0, self._limit - count)
        retry_after = max(1, ttl) if ttl > 0 else self._window_seconds
        return RateLimitResult(
            allowed=count <= self._limit,
            limit=self._limit,
            remaining=remaining,
            retry_after=retry_after,
        )

import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.domain.cache import CacheAdapter

logger = logging.getLogger(__name__)


class RedisCacheAdapter(CacheAdapter):
    def __init__(self, client: Redis) -> None:
        self._client = client

    async def get(self, key: str) -> str | None:
        try:
            raw = await self._client.get(key)
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis GET failed for key=%s: %s", key, exc)
            return None
        if raw is None:
            return None
        return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        try:
            await self._client.set(key, value, ex=ttl_seconds)
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis SET failed for key=%s: %s", key, exc)

    async def delete(self, *keys: str) -> None:
        if not keys:
            return
        try:
            await self._client.unlink(*keys)
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis UNLINK failed: %s", exc)

    async def delete_by_prefix(self, prefix: str) -> None:
        try:
            batch: list[str] = []
            async for key in self._client.scan_iter(match=f"{prefix}*", count=100):
                batch.append(
                    key.decode("utf-8") if isinstance(key, bytes) else str(key)
                )
                if len(batch) >= 100:
                    await self._client.unlink(*batch)
                    batch.clear()
            if batch:
                await self._client.unlink(*batch)
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis prefix delete failed for prefix=%s: %s", prefix, exc)

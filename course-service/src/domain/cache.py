from abc import ABC, abstractmethod
from dataclasses import dataclass


class CacheAdapter(ABC):
    @abstractmethod
    async def get(self, key: str) -> str | None: ...

    @abstractmethod
    async def set(self, key: str, value: str, ttl_seconds: int) -> None: ...

    @abstractmethod
    async def delete(self, *keys: str) -> None: ...

    @abstractmethod
    async def delete_by_prefix(self, prefix: str) -> None: ...


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int


class RateLimiter(ABC):
    @abstractmethod
    async def check(self, subject: str) -> RateLimitResult: ...

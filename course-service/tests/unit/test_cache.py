from collections.abc import AsyncIterator
from typing import cast
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.core.exceptions import ForbiddenError
from src.core.services import courses
from src.core.services.common import PageQuery
from src.core.services.courses import CourseData, EnrollmentData
from src.domain.entities import CurrentUser
from src.domain.enums import CourseStatus, UserRole
from src.infrastructure.cache.memory import InMemoryCacheAdapter
from src.infrastructure.cache.redis_cache import RedisCacheAdapter
from src.infrastructure.cache.redis_rate_limiter import RedisRateLimiter
from src.infrastructure.in_memory import InMemoryStore, InMemoryUnitOfWork


class _FakeRedis:
    def __init__(self, *, fail_with: Exception | None = None) -> None:
        self.store: dict[str, bytes] = {}
        self.unlink_batches: list[tuple[str, ...]] = []
        self.fail_with = fail_with
        self._counters: dict[str, int] = {}

    async def get(self, key: str) -> bytes | None:
        if self.fail_with is not None:
            raise self.fail_with
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.store[key] = value.encode("utf-8")

    async def unlink(self, *keys: str) -> int:
        if self.fail_with is not None:
            raise self.fail_with
        self.unlink_batches.append(keys)
        for key in keys:
            self.store.pop(key, None)
        return len(keys)

    async def scan_iter(
        self, match: str = "*", count: int = 100
    ) -> AsyncIterator[bytes]:
        if self.fail_with is not None:
            raise self.fail_with
        prefix = match.rstrip("*")
        for key in list(self.store):
            if key.startswith(prefix):
                yield key.encode("utf-8")

    async def eval(
        self, _script: str, _numkeys: int, key: str, window_seconds: str
    ) -> list[int]:
        if self.fail_with is not None:
            raise self.fail_with
        count = self._counters.get(key, 0) + 1
        self._counters[key] = count
        return [count, int(window_seconds)]


async def test_get_course_forbidden_does_not_populate_cache() -> None:
    store = InMemoryStore()
    uow = InMemoryUnitOfWork(store)
    cache = InMemoryCacheAdapter()
    admin = CurrentUser(user_id=3, role=UserRole.ADMIN)
    student = CurrentUser(user_id=21, role=UserRole.STUDENT)

    course = await courses.create_course(
        uow, admin, CourseData("Private Draft Course", None, 5), uuid4(), cache=cache
    )
    with pytest.raises(ForbiddenError):
        await courses.get_course(uow, student, course.id, cache=cache)

    assert await cache.get(f"course:{course.id}") is None


async def test_cached_draft_course_not_leaked_to_student_and_invalidation() -> None:
    store = InMemoryStore()
    uow = InMemoryUnitOfWork(store)
    cache = InMemoryCacheAdapter()
    admin = CurrentUser(user_id=3, role=UserRole.ADMIN)
    prof = CurrentUser(user_id=5, role=UserRole.PROFESSOR)
    student = CurrentUser(user_id=21, role=UserRole.STUDENT)

    course = await courses.create_course(
        uow, admin, CourseData("Draft Course Title", None, 5), uuid4(), cache=cache
    )
    warmed = await courses.get_course(uow, admin, course.id, cache=cache)
    assert warmed.status == CourseStatus.DRAFT

    with pytest.raises(ForbiddenError):
        await courses.get_course(uow, student, course.id, cache=cache)

    await courses.patch_course(
        uow,
        prof,
        course.id,
        {"title": "Published Course Title", "status": CourseStatus.PUBLISHED},
        cache=cache,
    )
    visible = await courses.get_course(uow, student, course.id, cache=cache)
    assert visible.title == "Published Course Title"


async def test_enroll_student_invalidates_student_cache() -> None:
    store = InMemoryStore()
    uow = InMemoryUnitOfWork(store)
    cache = InMemoryCacheAdapter()
    admin = CurrentUser(user_id=3, role=UserRole.ADMIN)
    student = CurrentUser(user_id=21, role=UserRole.STUDENT)

    course = await courses.create_course(
        uow, admin, CourseData("Discrete Mathematics", None, 5), uuid4(), cache=cache
    )
    query = PageQuery(offset=0, limit=10, sort="created_at:desc")
    before, total_before = await courses.list_courses(uow, student, query, cache=cache)
    assert total_before == 0
    assert before == []

    await courses.enroll_student(
        uow, admin, EnrollmentData(course.id, 21), uuid4(), cache=cache
    )
    after, total_after = await courses.list_courses(uow, student, query, cache=cache)
    assert total_after == 1
    assert after[0].id == course.id


async def test_in_memory_cache_ttl_expiration() -> None:
    now = [10.0]
    cache = InMemoryCacheAdapter(clock=lambda: now[0])
    await cache.set("k1", "v1", ttl_seconds=5)
    assert await cache.get("k1") == "v1"
    now[0] += 6.0
    assert await cache.get("k1") is None


async def test_redis_cache_adapter_operations_and_graceful_degradation() -> None:
    fake = _FakeRedis()
    adapter = RedisCacheAdapter(cast(Redis, fake))

    await adapter.set("course:1", '{"ok": true}', ttl_seconds=60)
    assert await adapter.get("course:1") == '{"ok": true}'

    for idx in range(105):
        await adapter.set(f"courses:list:{idx}", "[]", ttl_seconds=60)
    await adapter.delete_by_prefix("courses:list:")
    assert len(fake.unlink_batches) == 2
    assert len(fake.unlink_batches[0]) == 100
    assert len(fake.unlink_batches[1]) == 5

    await adapter.delete("course:1")
    assert await adapter.get("course:1") is None

    broken = RedisCacheAdapter(cast(Redis, _FakeRedis(fail_with=RedisError("down"))))
    assert await broken.get("course:1") is None
    await broken.set("course:1", "v", ttl_seconds=10)
    await broken.delete("course:1")
    await broken.delete_by_prefix("course:")

    timed_out = RedisCacheAdapter(cast(Redis, _FakeRedis(fail_with=TimeoutError())))
    assert await timed_out.get("course:1") is None


async def test_redis_rate_limiter_lua_and_fail_open() -> None:
    fake = _FakeRedis()
    limiter = RedisRateLimiter(cast(Redis, fake), limit=2, window_seconds=30)

    r1 = await limiter.check("user:9")
    assert r1.allowed is True
    assert r1.remaining == 1

    r2 = await limiter.check("user:9")
    assert r2.allowed is True
    assert r2.remaining == 0

    r3 = await limiter.check("user:9")
    assert r3.allowed is False
    assert r3.remaining == 0
    assert r3.retry_after == 30

    broken = RedisRateLimiter(
        cast(Redis, _FakeRedis(fail_with=RedisError("down"))),
        limit=2,
        window_seconds=30,
    )
    fallback = await broken.check("user:9")
    assert fallback.allowed is True

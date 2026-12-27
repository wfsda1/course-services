import logging
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import docker
import pytest
from docker.errors import DockerException
from redis.asyncio import Redis
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from src.core.exceptions import ConflictError
from src.core.services import courses
from src.core.services.courses import CourseData
from src.domain.entities import CurrentUser
from src.domain.enums import UserRole
from src.infrastructure.cache.redis_cache import RedisCacheAdapter
from src.infrastructure.cache.redis_rate_limiter import RedisRateLimiter
from src.infrastructure.db.session import create_engine, create_session_factory
from src.infrastructure.db.uow import SqlAlchemyUnitOfWork

logger = logging.getLogger(__name__)


def _docker_available() -> bool:
    try:
        client = docker.from_env()
        client.ping()
        client.close()
        return True
    except (DockerException, OSError) as exc:
        logger.debug("Docker daemon is not available: %s", exc)
        return False


pytestmark = pytest.mark.skipif(
    not _docker_available(),
    reason="Docker daemon is not running",
)


async def test_postgres_container_migrations_and_uow() -> None:
    with PostgresContainer("postgres:17-alpine") as pg:
        sync_url = pg.get_connection_url()
        async_url = sync_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://")
        if async_url == sync_url:
            async_url = sync_url.replace("postgresql://", "postgresql+asyncpg://")

        env = os.environ.copy()
        env["DATABASE__URL"] = async_url
        service_dir = Path(__file__).resolve().parents[2]
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=service_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr

        engine = create_engine(async_url)
        session_factory = create_session_factory(engine)
        try:
            uow1 = SqlAlchemyUnitOfWork(session_factory)
            uow2 = SqlAlchemyUnitOfWork(session_factory)
            admin = CurrentUser(user_id=9, role=UserRole.ADMIN)

            course = await courses.create_course(
                uow1, admin, CourseData("Postgres Integration Course", None, 2), uuid4()
            )
            async with uow1:
                loaded1 = await uow1.courses.get(course.id)
                assert loaded1 is not None
                loaded1.title = "Stale Title"
                await uow1.courses.save(loaded1)

                async with uow2:
                    loaded2 = await uow2.courses.get(course.id)
                    assert loaded2 is not None
                    loaded2.title = "Fresh Title"
                    await uow2.courses.save(loaded2)
                    await uow2.commit()

                with pytest.raises(ConflictError):
                    await uow1.commit()

            await courses.delete_course(uow1, admin, course.id)
            async with uow1:
                assert await uow1.courses.get(course.id) is None
        finally:
            await engine.dispose()


async def test_redis_container_cache_and_rate_limiter() -> None:
    with RedisContainer("redis:7-alpine") as redis_container:
        host = redis_container.get_container_host_ip()
        port = redis_container.get_exposed_port(6379)
        client = Redis.from_url(f"redis://{host}:{port}/0")
        try:
            cache = RedisCacheAdapter(client)
            await cache.set("course:demo", '{"title":"demo"}', ttl_seconds=30)
            assert await cache.get("course:demo") == '{"title":"demo"}'
            await cache.delete_by_prefix("course:")
            assert await cache.get("course:demo") is None

            limiter = RedisRateLimiter(client, limit=2, window_seconds=30)
            assert (await limiter.check("user:100")).allowed is True
            assert (await limiter.check("user:100")).allowed is True
            blocked = await limiter.check("user:100")
            assert blocked.allowed is False
            assert blocked.retry_after >= 1
        finally:
            await client.aclose()

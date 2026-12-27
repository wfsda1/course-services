import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from redis.asyncio import Redis

from src.core.checker import get_code_checker
from src.core.config import Settings, get_settings
from src.domain.cache import CacheAdapter, RateLimiter
from src.domain.clients import CodeCheckerClient
from src.infrastructure.cache.memory import (
    InMemoryCacheAdapter,
    InMemoryRateLimiter,
    NoOpCacheAdapter,
)
from src.infrastructure.cache.redis_cache import RedisCacheAdapter
from src.infrastructure.cache.redis_rate_limiter import RedisRateLimiter
from src.infrastructure.db.session import create_engine, create_session_factory
from src.infrastructure.db.uow import SqlAlchemyUnitOfWork
from src.infrastructure.http.checker_client import HttpCodeCheckerClient
from src.infrastructure.http.resilience import CircuitBreaker, RetryPolicy
from src.infrastructure.http.resilient_client import (
    HttpClientConfig,
    ResilientHttpClient,
)
from src.infrastructure.tasks.broker import broker

logger = logging.getLogger(__name__)


def _build_checker(
    settings: Settings,
) -> tuple[CodeCheckerClient, httpx.AsyncClient | None]:
    if not settings.checker.base_url:
        return get_code_checker(), None
    http_client = httpx.AsyncClient()
    resilient = ResilientHttpClient(
        client=http_client,
        config=HttpClientConfig(
            base_url=settings.checker.base_url,
            timeout_seconds=settings.checker.timeout_seconds,
            max_concurrency=settings.checker.max_concurrency,
            retry=RetryPolicy(
                max_retries=settings.checker.max_retries,
                backoff_seconds=settings.checker.retry_backoff_seconds,
                max_retry_after_seconds=settings.checker.max_retry_after_seconds,
            ),
        ),
        circuit_breaker=CircuitBreaker(
            failure_threshold=settings.checker.cb_failure_threshold,
            recovery_seconds=settings.checker.cb_recovery_seconds,
        ),
    )
    return HttpCodeCheckerClient(resilient), http_client


def _build_cache_and_limiter(
    settings: Settings,
) -> tuple[CacheAdapter, RateLimiter | None, Redis | None]:
    redis_client: Redis | None = None
    if settings.redis.url:
        redis_client = Redis.from_url(
            settings.redis.url,
            socket_timeout=settings.redis.socket_timeout_seconds,
            socket_connect_timeout=settings.redis.connect_timeout_seconds,
        )

    if not settings.cache.enabled:
        cache: CacheAdapter = NoOpCacheAdapter()
    elif redis_client is not None:
        cache = RedisCacheAdapter(redis_client)
    else:
        cache = InMemoryCacheAdapter()

    limiter: RateLimiter | None = None
    if settings.rate_limit.enabled:
        if redis_client is not None:
            limiter = RedisRateLimiter(
                redis_client,
                limit=settings.rate_limit.requests,
                window_seconds=settings.rate_limit.window_seconds,
            )
        else:
            limiter = InMemoryRateLimiter(
                limit=settings.rate_limit.requests,
                window_seconds=settings.rate_limit.window_seconds,
            )

    return cache, limiter, redis_client


@asynccontextmanager
async def lifespan_service_router(_app: FastAPI) -> AsyncIterator[None]:
    logger.debug("Lifespan (service router) startup")
    yield
    logger.debug("Lifespan (service router) shutdown")


@asynccontextmanager
async def lifespan_app(_app: FastAPI) -> AsyncIterator[None]:
    logger.debug("Lifespan (app) startup")
    settings = get_settings()
    engine = create_engine(settings.database.url, echo=settings.database.echo)
    session_factory = create_session_factory(engine)
    checker, http_client = _build_checker(settings)
    cache, rate_limiter, redis_client = _build_cache_and_limiter(settings)

    _app.state.engine = engine
    _app.state.session_factory = session_factory
    _app.state.http_client = http_client
    _app.state.code_checker = checker
    _app.state.cache = cache
    _app.state.rate_limiter = rate_limiter
    _app.state.redis_client = redis_client

    broker.state.uow_factory = lambda: SqlAlchemyUnitOfWork(session_factory)
    broker.state.checker = checker
    broker_started = False
    try:
        await broker.startup()
        broker_started = True
        yield
    finally:
        if broker_started:
            await broker.shutdown()
        broker.state.uow_factory = None
        broker.state.checker = None
        if http_client is not None:
            await http_client.aclose()
        if redis_client is not None:
            await redis_client.aclose()
        await engine.dispose()
        logger.debug("Lifespan (app) shutdown")

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from src.core.checker import get_code_checker
from src.core.config import get_settings
from src.domain.clients import CodeCheckerClient
from src.infrastructure.db.session import create_engine, create_session_factory
from src.infrastructure.http.checker_client import HttpCodeCheckerClient
from src.infrastructure.http.resilience import CircuitBreaker, RetryPolicy
from src.infrastructure.http.resilient_client import (
    HttpClientConfig,
    ResilientHttpClient,
)

logger = logging.getLogger(__name__)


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
    http_client: httpx.AsyncClient | None = None
    checker: CodeCheckerClient
    if settings.checker.base_url:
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
        checker = HttpCodeCheckerClient(resilient)
    else:
        checker = get_code_checker()

    _app.state.engine = engine
    _app.state.session_factory = session_factory
    _app.state.http_client = http_client
    _app.state.code_checker = checker
    try:
        yield
    finally:
        if http_client is not None:
            await http_client.aclose()
        await engine.dispose()
        logger.debug("Lifespan (app) shutdown")

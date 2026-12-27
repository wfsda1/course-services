import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.core.config import get_settings
from src.infrastructure.db.session import create_engine, create_session_factory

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
    _app.state.engine = engine
    _app.state.session_factory = session_factory
    try:
        yield
    finally:
        await engine.dispose()
        logger.debug("Lifespan (app) shutdown")

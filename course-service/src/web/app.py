from collections.abc import Iterable
from typing import Any

from fastapi import APIRouter, FastAPI

from src.core.config import Settings
from src.web.middlewares import register_middlewares_and_handlers


def create_app(
    settings: Settings,
    routers: Iterable[APIRouter],
    **params: Any,
) -> FastAPI:
    app_params: dict[str, Any] = {**settings.app.model_dump(), **params}
    app = FastAPI(**app_params)
    register_middlewares_and_handlers(app)
    for router in routers:
        app.include_router(router)
    return app

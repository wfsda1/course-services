from fastapi import APIRouter

from src.core.services import get_service_info
from src.web.dto.outputs import ServiceInfoDto
from src.web.lifespans import lifespan_service_router

service_router = APIRouter(
    prefix="/service",
    lifespan=lifespan_service_router,
    tags=["service"],
)


@service_router.get(
    "",
    description="Service info route",
    response_model=ServiceInfoDto,
    status_code=200,
)
def info() -> ServiceInfoDto:
    return ServiceInfoDto(**get_service_info())

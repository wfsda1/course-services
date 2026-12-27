from src.web.routers.assignments import assignments_router
from src.web.routers.courses import courses_router
from src.web.routers.service import service_router
from src.web.routers.submissions import submissions_router
from src.web.routers.webhooks import webhooks_router

all_routers = (
    service_router,
    courses_router,
    assignments_router,
    submissions_router,
    webhooks_router,
)

__all__ = [
    "all_routers",
    "assignments_router",
    "courses_router",
    "service_router",
    "submissions_router",
    "webhooks_router",
]

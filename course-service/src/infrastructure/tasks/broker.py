from taskiq import AsyncBroker, InMemoryBroker
from taskiq.middlewares import SmartRetryMiddleware
from taskiq_redis import ListQueueBroker

from src.core.config import Settings, get_settings
from src.core.exceptions import (
    ExternalServiceTimeoutError,
    ExternalServiceUnavailableError,
)


def create_broker(settings: Settings) -> AsyncBroker:
    retry_middleware = SmartRetryMiddleware(
        default_retry_count=settings.tasks.max_retries,
        default_delay=settings.tasks.retry_delay_seconds,
        use_jitter=True,
        types_of_exceptions=(
            ExternalServiceTimeoutError,
            ExternalServiceUnavailableError,
        ),
    )
    if settings.tasks.broker_url:
        return ListQueueBroker(url=settings.tasks.broker_url).with_middlewares(
            retry_middleware
        )
    return InMemoryBroker().with_middlewares(retry_middleware)


broker = create_broker(get_settings())

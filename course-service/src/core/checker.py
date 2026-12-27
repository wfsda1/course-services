import asyncio
import functools
import logging

from src.core.config import get_settings
from src.core.exceptions import ExternalServiceTimeoutError
from src.domain.clients import CodeCheckerClient
from src.domain.enums import SubmissionStatus

logger = logging.getLogger(__name__)


class ExternalCodeChecker(CodeCheckerClient):
    def __init__(self, max_concurrency: int, timeout_seconds: float, delay: float):
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._timeout_seconds = timeout_seconds
        self._delay = delay

    async def evaluate(
        self, repository_url: str
    ) -> tuple[SubmissionStatus, float | None]:
        try:
            async with asyncio.timeout(self._timeout_seconds):
                async with self._semaphore:
                    logger.debug(
                        "Checking submission repository=%s delay=%s",
                        repository_url,
                        self._delay,
                    )
                    await asyncio.sleep(self._delay)
                    return SubmissionStatus.COMPLETED, 95.0
        except TimeoutError as exc:
            raise ExternalServiceTimeoutError(
                "External code checker timed out",
                code="CHECKER_TIMEOUT",
            ) from exc


@functools.lru_cache
def get_code_checker() -> ExternalCodeChecker:
    settings = get_settings()
    return ExternalCodeChecker(
        max_concurrency=settings.checker.max_concurrency,
        timeout_seconds=settings.checker.timeout_seconds,
        delay=settings.checker.simulated_delay_seconds,
    )

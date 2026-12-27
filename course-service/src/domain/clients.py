from abc import ABC, abstractmethod

from src.domain.enums import SubmissionStatus


class CodeCheckerClient(ABC):
    @abstractmethod
    async def evaluate(
        self, repository_url: str
    ) -> tuple[SubmissionStatus, float | None]: ...

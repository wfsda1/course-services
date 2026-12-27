from src.core.exceptions import ExternalServiceUnavailableError
from src.domain.clients import CodeCheckerClient
from src.domain.enums import SubmissionStatus
from src.infrastructure.http.resilient_client import ResilientHttpClient

_EXTERNAL_STATUS_MAP: dict[str, SubmissionStatus] = {
    "submitted": SubmissionStatus.SUBMITTED,
    "pending": SubmissionStatus.PENDING,
    "processing": SubmissionStatus.PROCESSING,
    "completed": SubmissionStatus.COMPLETED,
    "passed": SubmissionStatus.COMPLETED,
    "failed": SubmissionStatus.FAILED,
}


class HttpCodeCheckerClient(CodeCheckerClient):
    def __init__(self, http_client: ResilientHttpClient) -> None:
        self._http_client = http_client

    async def evaluate(
        self, repository_url: str
    ) -> tuple[SubmissionStatus, float | None]:
        response = await self._http_client.request(
            "POST",
            "/api/v1/checks",
            json={"repository_url": repository_url},
        )
        if response.status_code >= 400:
            raise ExternalServiceUnavailableError(
                f"Code checker rejected request with HTTP {response.status_code}",
                code="CHECKER_UNAVAILABLE",
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ExternalServiceUnavailableError(
                "Invalid JSON response from code checker",
                code="CHECKER_UNAVAILABLE",
            ) from exc

        if not isinstance(payload, dict):
            raise ExternalServiceUnavailableError(
                "Unexpected response format from code checker",
                code="CHECKER_UNAVAILABLE",
            )

        raw_status = str(payload.get("status", "")).lower()
        if raw_status not in _EXTERNAL_STATUS_MAP:
            raise ExternalServiceUnavailableError(
                f"Unknown status from code checker: {raw_status}",
                code="CHECKER_UNAVAILABLE",
            )
        status = _EXTERNAL_STATUS_MAP[raw_status]
        raw_score = payload.get("score")
        score = (
            float(raw_score)
            if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool)
            else None
        )
        return status, score

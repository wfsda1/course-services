from dataclasses import dataclass
from uuid import UUID

from src.core.exceptions import ConflictError
from src.core.services.common import (
    IdempotencyContext,
    get_idempotent,
    now_utc,
    payload_hash,
    require_submission,
    save_idempotent,
)
from src.domain.entities import Submission
from src.domain.enums import SubmissionStatus
from src.domain.repositories import UnitOfWork

WEBHOOK_USER_ID = -1
WEBHOOK_OPERATION = "WEBHOOK:/api/v1/webhooks/checker"

_ALLOWED_TRANSITIONS: dict[SubmissionStatus, frozenset[SubmissionStatus]] = {
    SubmissionStatus.SUBMITTED: frozenset(
        {
            SubmissionStatus.PENDING,
            SubmissionStatus.PROCESSING,
            SubmissionStatus.COMPLETED,
            SubmissionStatus.FAILED,
        }
    ),
    SubmissionStatus.PENDING: frozenset(
        {
            SubmissionStatus.PROCESSING,
            SubmissionStatus.COMPLETED,
            SubmissionStatus.FAILED,
        }
    ),
    SubmissionStatus.PROCESSING: frozenset(
        {
            SubmissionStatus.COMPLETED,
            SubmissionStatus.FAILED,
        }
    ),
    SubmissionStatus.COMPLETED: frozenset(),
    SubmissionStatus.FAILED: frozenset(),
}


_TERMINAL_STATUSES = frozenset({SubmissionStatus.COMPLETED, SubmissionStatus.FAILED})


@dataclass(frozen=True, slots=True)
class CheckerWebhookData:
    event_id: UUID
    submission_id: UUID
    status: SubmissionStatus
    auto_score: float | None = None


async def process_checker_webhook(
    uow: UnitOfWork,
    data: CheckerWebhookData,
) -> Submission:
    req_hash = payload_hash(
        {
            "submission_id": str(data.submission_id),
            "status": data.status.value,
            "auto_score": data.auto_score,
        }
    )
    ctx = IdempotencyContext(
        WEBHOOK_USER_ID, WEBHOOK_OPERATION, data.event_id, req_hash
    )

    async with uow:
        cached = await get_idempotent(uow, ctx, Submission)
        if cached is not None:
            return cached

        submission = await require_submission(uow, data.submission_id)
        allowed = _ALLOWED_TRANSITIONS.get(submission.status, frozenset())
        if submission.status in _TERMINAL_STATUSES or (
            data.status != submission.status and data.status not in allowed
        ):
            raise ConflictError(
                f"Cannot transition submission from {submission.status.value} "
                f"to {data.status.value}",
                code="INVALID_STATUS_TRANSITION",
            )

        updated = Submission(
            id=submission.id,
            assignment_id=submission.assignment_id,
            student_id=submission.student_id,
            repository_url=submission.repository_url,
            status=data.status,
            attempt=submission.attempt,
            auto_score=(
                data.auto_score
                if data.auto_score is not None
                else submission.auto_score
            ),
            created_at=submission.created_at,
            updated_at=now_utc(),
        )
        await uow.submissions.save(updated)
        await save_idempotent(uow, ctx, updated)
        await uow.commit()
        return updated

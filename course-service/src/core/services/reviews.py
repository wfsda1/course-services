from dataclasses import dataclass
from uuid import UUID, uuid4

from src.core.exceptions import ConflictError, NotFoundError
from src.core.services.common import (
    IdempotencyContext,
    ensure_course_manage_access,
    get_idempotent,
    now_utc,
    payload_hash,
    require_assignment,
    require_course,
    require_submission,
    save_idempotent,
)
from src.core.services.submissions import get_submission
from src.domain.entities import CurrentUser, OutboxEvent, Review
from src.domain.repositories import UnitOfWork


@dataclass(frozen=True, slots=True)
class ReviewData:
    submission_id: UUID
    score: int
    comment: str


async def get_review(uow: UnitOfWork, user: CurrentUser, submission_id: UUID) -> Review:
    await get_submission(uow, user, submission_id)
    async with uow:
        review = await uow.reviews.get_by_submission(submission_id)
        if review is None:
            raise NotFoundError("Review not found", code="REVIEW_NOT_FOUND")
        return review


async def create_review(
    uow: UnitOfWork,
    user: CurrentUser,
    data: ReviewData,
    idempotency_key: UUID,
) -> Review:
    req_hash = payload_hash({"score": data.score, "comment": data.comment})
    ctx = IdempotencyContext(
        user.user_id,
        f"POST:/api/v1/submissions/{data.submission_id}/review",
        idempotency_key,
        req_hash,
    )

    async with uow:
        sub = await require_submission(uow, data.submission_id)
        assignment = await require_assignment(uow, sub.assignment_id)
        course = await require_course(uow, assignment.course_id)
        ensure_course_manage_access(course, user)

        cached = await get_idempotent(uow, ctx, Review)
        if cached is not None:
            return cached

        if await uow.reviews.get_by_submission(data.submission_id) is not None:
            raise ConflictError("Review already exists", code="REVIEW_ALREADY_EXISTS")

        now = now_utc()
        review = Review(
            id=uuid4(),
            submission_id=data.submission_id,
            professor_id=user.user_id,
            score=data.score,
            comment=data.comment,
            created_at=now,
            updated_at=now,
        )
        await uow.reviews.save(review)
        await uow.outbox.add(
            OutboxEvent(
                id=uuid4(),
                event_type="review.created",
                payload={
                    "review_id": str(review.id),
                    "submission_id": str(data.submission_id),
                    "score": data.score,
                },
                created_at=now,
            )
        )
        await save_idempotent(uow, ctx, review)
        await uow.commit()
        return review


async def patch_review(
    uow: UnitOfWork,
    user: CurrentUser,
    submission_id: UUID,
    updates: dict[str, object],
) -> Review:
    async with uow:
        sub = await require_submission(uow, submission_id)
        assignment = await require_assignment(uow, sub.assignment_id)
        course = await require_course(uow, assignment.course_id)
        ensure_course_manage_access(course, user)

        review = await uow.reviews.get_by_submission(submission_id)
        if review is None:
            raise NotFoundError("Review not found", code="REVIEW_NOT_FOUND")

        score = updates.get("score")
        comment = updates.get("comment")
        updated = Review(
            id=review.id,
            submission_id=review.submission_id,
            professor_id=review.professor_id,
            score=score if isinstance(score, int) else review.score,
            comment=comment if isinstance(comment, str) else review.comment,
            created_at=review.created_at,
            updated_at=now_utc(),
        )
        await uow.reviews.save(updated)
        await uow.commit()
        return updated

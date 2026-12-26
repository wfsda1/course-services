from uuid import UUID, uuid4

from src.core.exceptions import ConflictError, NotFoundError
from src.core.services.common import (
    ensure_course_manage_access,
    get_idempotent,
    now_utc,
    payload_hash,
    require_assignment,
    require_course,
    require_submission,
)
from src.core.services.submissions import get_submission
from src.core.storage import storage
from src.web.dto.inputs import ReviewCreateDto, ReviewUpdateDto
from src.web.dto.outputs import CurrentUserDto, ReviewDto


async def get_review(user: CurrentUserDto, submission_id: UUID) -> ReviewDto:
    await get_submission(user, submission_id)
    review = storage.reviews.get(submission_id)
    if review is None:
        raise NotFoundError("Review not found", code="REVIEW_NOT_FOUND")
    return review


async def create_review(
    user: CurrentUserDto,
    submission_id: UUID,
    payload: ReviewCreateDto,
    idempotency_key: UUID,
) -> ReviewDto:
    req_hash = payload_hash(payload.model_dump(mode="json"))
    cache_key = (
        user.user_id,
        f"POST:/api/v1/submissions/{submission_id}/review",
        idempotency_key,
    )

    async with storage.lock:
        sub = require_submission(submission_id)
        assignment = require_assignment(sub.assignment_id)
        course = require_course(assignment.course_id)
        ensure_course_manage_access(course, user)

        cached = get_idempotent(cache_key, req_hash, ReviewDto)
        if cached is not None:
            return cached

        if submission_id in storage.reviews:
            raise ConflictError("Review already exists", code="REVIEW_ALREADY_EXISTS")

        now = now_utc()
        review = ReviewDto(
            id=uuid4(),
            submission_id=submission_id,
            professor_id=user.user_id,
            score=payload.score,
            comment=payload.comment,
            created_at=now,
            updated_at=now,
        )
        storage.reviews[submission_id] = review
        storage.idempotency[cache_key] = (req_hash, review)
        return review


async def patch_review(
    user: CurrentUserDto, submission_id: UUID, payload: ReviewUpdateDto
) -> ReviewDto:
    async with storage.lock:
        sub = require_submission(submission_id)
        assignment = require_assignment(sub.assignment_id)
        course = require_course(assignment.course_id)
        ensure_course_manage_access(course, user)

        review = storage.reviews.get(submission_id)
        if review is None:
            raise NotFoundError("Review not found", code="REVIEW_NOT_FOUND")

        updates = payload.model_dump(exclude_unset=True)
        updated = review.model_copy(update={**updates, "updated_at": now_utc()})
        storage.reviews[submission_id] = updated
        return updated

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from src.core.services import reviews as reviews_service
from src.core.services import submissions as submissions_service
from src.core.services.reviews import ReviewData
from src.core.services.submissions import SubmissionData
from src.web.dependencies import (
    CheckerDep,
    CurrentUserDep,
    IdempotencyKeyDep,
    UowDep,
)
from src.web.dto.inputs import ReviewCreateDto, ReviewUpdateDto, SubmissionCreateDto
from src.web.dto.outputs import (
    PaginationDto,
    ReviewDto,
    Sort,
    SubmissionDto,
    SubmissionsDto,
)

submissions_router = APIRouter(prefix="/api/v1/submissions", tags=["Submissions"])


@submissions_router.get("", response_model=SubmissionsDto, status_code=200)
async def list_submissions(
    user: CurrentUserDep,
    uow: UowDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    sort: Sort = Sort.CREATED_AT_DESC,
) -> SubmissionsDto:
    items, total = await submissions_service.list_submissions(
        uow, user, offset, limit, sort.value
    )
    return SubmissionsDto(
        data=[SubmissionDto.model_validate(item) for item in items],
        pagination=PaginationDto(offset=offset, limit=limit, total=total),
    )


@submissions_router.post("", response_model=SubmissionDto, status_code=201)
async def create_submission(
    payload: SubmissionCreateDto,
    user: CurrentUserDep,
    uow: UowDep,
    idempotency_key: IdempotencyKeyDep,
    checker: CheckerDep,
) -> SubmissionDto:
    submission = await submissions_service.create_submission(
        uow,
        user,
        SubmissionData(payload.assignment_id, str(payload.repository_url)),
        idempotency_key,
        checker=checker,
    )
    return SubmissionDto.model_validate(submission)


@submissions_router.get(
    "/{submission_id}", response_model=SubmissionDto, status_code=200
)
async def get_submission(
    submission_id: UUID, user: CurrentUserDep, uow: UowDep
) -> SubmissionDto:
    submission = await submissions_service.get_submission(uow, user, submission_id)
    return SubmissionDto.model_validate(submission)


@submissions_router.get(
    "/{submission_id}/review",
    response_model=ReviewDto,
    status_code=200,
    tags=["Reviews"],
)
async def get_review(
    submission_id: UUID, user: CurrentUserDep, uow: UowDep
) -> ReviewDto:
    review = await reviews_service.get_review(uow, user, submission_id)
    return ReviewDto.model_validate(review)


@submissions_router.post(
    "/{submission_id}/review",
    response_model=ReviewDto,
    status_code=201,
    tags=["Reviews"],
)
async def create_review(
    submission_id: UUID,
    payload: ReviewCreateDto,
    user: CurrentUserDep,
    uow: UowDep,
    idempotency_key: IdempotencyKeyDep,
) -> ReviewDto:
    review = await reviews_service.create_review(
        uow,
        user,
        ReviewData(submission_id, payload.score, payload.comment),
        idempotency_key,
    )
    return ReviewDto.model_validate(review)


@submissions_router.patch(
    "/{submission_id}/review",
    response_model=ReviewDto,
    status_code=200,
    tags=["Reviews"],
)
async def patch_review(
    submission_id: UUID,
    payload: ReviewUpdateDto,
    user: CurrentUserDep,
    uow: UowDep,
) -> ReviewDto:
    review = await reviews_service.patch_review(
        uow, user, submission_id, payload.model_dump(exclude_unset=True)
    )
    return ReviewDto.model_validate(review)

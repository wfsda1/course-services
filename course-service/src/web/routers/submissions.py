from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from src.core.services import reviews as reviews_service
from src.core.services import submissions as submissions_service
from src.web.dependencies import CurrentUserDep, IdempotencyKeyDep
from src.web.dto.inputs import ReviewCreateDto, ReviewUpdateDto, SubmissionCreateDto
from src.web.dto.outputs import ReviewDto, Sort, SubmissionDto, SubmissionsDto

submissions_router = APIRouter(prefix="/api/v1/submissions", tags=["Submissions"])


@submissions_router.get("", response_model=SubmissionsDto, status_code=200)
async def list_submissions(
    user: CurrentUserDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    sort: Sort = Sort.CREATED_AT_DESC,
) -> SubmissionsDto:
    return await submissions_service.list_submissions(user, offset, limit, sort.value)


@submissions_router.post("", response_model=SubmissionDto, status_code=201)
async def create_submission(
    payload: SubmissionCreateDto,
    user: CurrentUserDep,
    idempotency_key: IdempotencyKeyDep,
) -> SubmissionDto:
    return await submissions_service.create_submission(user, payload, idempotency_key)


@submissions_router.get(
    "/{submission_id}", response_model=SubmissionDto, status_code=200
)
async def get_submission(submission_id: UUID, user: CurrentUserDep) -> SubmissionDto:
    return await submissions_service.get_submission(user, submission_id)


@submissions_router.get(
    "/{submission_id}/review",
    response_model=ReviewDto,
    status_code=200,
    tags=["Reviews"],
)
async def get_review(submission_id: UUID, user: CurrentUserDep) -> ReviewDto:
    return await reviews_service.get_review(user, submission_id)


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
    idempotency_key: IdempotencyKeyDep,
) -> ReviewDto:
    return await reviews_service.create_review(
        user, submission_id, payload, idempotency_key
    )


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
) -> ReviewDto:
    return await reviews_service.patch_review(user, submission_id, payload)

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from src.core.services import assignments as assignments_service
from src.core.services.assignments import AssignmentData, AssignmentQuery
from src.web.dependencies import (
    CacheDep,
    CurrentUserDep,
    IdempotencyKeyDep,
    UowDep,
)
from src.web.dto.inputs import AssignmentCreateDto, AssignmentUpdateDto
from src.web.dto.outputs import AssignmentDto, AssignmentsDto, PaginationDto, Sort

assignments_router = APIRouter(prefix="/api/v1/assignments", tags=["Assignments"])


def _assignment_query(
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    sort: Sort = Sort.CREATED_AT_DESC,
    course_id: UUID | None = None,
) -> AssignmentQuery:
    return AssignmentQuery(
        offset=offset, limit=limit, sort=sort.value, course_id=course_id
    )


@assignments_router.get("", response_model=AssignmentsDto, status_code=200)
async def list_assignments(
    user: CurrentUserDep,
    uow: UowDep,
    cache: CacheDep,
    query: Annotated[AssignmentQuery, Depends(_assignment_query)],
) -> AssignmentsDto:
    items, total = await assignments_service.list_assignments(
        uow, user, query, cache=cache
    )
    return AssignmentsDto(
        data=[AssignmentDto.model_validate(item) for item in items],
        pagination=PaginationDto(offset=query.offset, limit=query.limit, total=total),
    )


@assignments_router.post("", response_model=AssignmentDto, status_code=201)
async def create_assignment(
    payload: AssignmentCreateDto,
    user: CurrentUserDep,
    uow: UowDep,
    idempotency_key: IdempotencyKeyDep,
    cache: CacheDep,
) -> AssignmentDto:
    assignment = await assignments_service.create_assignment(
        uow,
        user,
        AssignmentData(
            payload.course_id,
            payload.title,
            payload.deadline,
            payload.max_attempts,
            payload.description,
        ),
        idempotency_key,
        cache=cache,
    )
    return AssignmentDto.model_validate(assignment)


@assignments_router.get(
    "/{assignment_id}", response_model=AssignmentDto, status_code=200
)
async def get_assignment(
    assignment_id: UUID, user: CurrentUserDep, uow: UowDep
) -> AssignmentDto:
    assignment = await assignments_service.get_assignment(uow, user, assignment_id)
    return AssignmentDto.model_validate(assignment)


@assignments_router.patch(
    "/{assignment_id}", response_model=AssignmentDto, status_code=200
)
async def patch_assignment(
    assignment_id: UUID,
    payload: AssignmentUpdateDto,
    user: CurrentUserDep,
    uow: UowDep,
    cache: CacheDep,
) -> AssignmentDto:
    assignment = await assignments_service.patch_assignment(
        uow,
        user,
        assignment_id,
        payload.model_dump(exclude_unset=True),
        cache=cache,
    )
    return AssignmentDto.model_validate(assignment)


@assignments_router.delete("/{assignment_id}", status_code=204)
async def delete_assignment(
    assignment_id: UUID, user: CurrentUserDep, uow: UowDep, cache: CacheDep
) -> None:
    await assignments_service.delete_assignment(uow, user, assignment_id, cache=cache)

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from src.core.services import assignments as assignments_service
from src.web.dependencies import CurrentUserDep, IdempotencyKeyDep
from src.web.dto.inputs import AssignmentCreateDto, AssignmentUpdateDto
from src.web.dto.outputs import AssignmentDto, AssignmentsDto, Sort

assignments_router = APIRouter(prefix="/api/v1/assignments", tags=["Assignments"])


@assignments_router.get("", response_model=AssignmentsDto, status_code=200)
async def list_assignments(
    user: CurrentUserDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    sort: Sort = Sort.CREATED_AT_DESC,
    course_id: UUID | None = None,
) -> AssignmentsDto:
    return await assignments_service.list_assignments(
        user, offset, limit, sort.value, course_id
    )


@assignments_router.post("", response_model=AssignmentDto, status_code=201)
async def create_assignment(
    payload: AssignmentCreateDto,
    user: CurrentUserDep,
    idempotency_key: IdempotencyKeyDep,
) -> AssignmentDto:
    return await assignments_service.create_assignment(user, payload, idempotency_key)


@assignments_router.get(
    "/{assignment_id}", response_model=AssignmentDto, status_code=200
)
async def get_assignment(assignment_id: UUID, user: CurrentUserDep) -> AssignmentDto:
    return await assignments_service.get_assignment(user, assignment_id)


@assignments_router.patch(
    "/{assignment_id}", response_model=AssignmentDto, status_code=200
)
async def patch_assignment(
    assignment_id: UUID,
    payload: AssignmentUpdateDto,
    user: CurrentUserDep,
) -> AssignmentDto:
    return await assignments_service.patch_assignment(user, assignment_id, payload)


@assignments_router.delete("/{assignment_id}", status_code=204)
async def delete_assignment(assignment_id: UUID, user: CurrentUserDep) -> None:
    await assignments_service.delete_assignment(user, assignment_id)

from uuid import UUID, uuid4

from src.core.exceptions import ForbiddenError
from src.core.services.common import (
    can_view_course,
    ensure_course_manage_access,
    get_idempotent,
    now_utc,
    paginate,
    payload_hash,
    require_assignment,
    require_course,
)
from src.core.storage import storage
from src.web.dto.inputs import AssignmentCreateDto, AssignmentUpdateDto
from src.web.dto.outputs import AssignmentDto, AssignmentsDto, CurrentUserDto


async def list_assignments(
    user: CurrentUserDto,
    offset: int,
    limit: int,
    sort: str,
    course_id: UUID | None,
) -> AssignmentsDto:
    visible: list[AssignmentDto] = []
    for item in storage.assignments.values():
        if course_id is not None and item.course_id != course_id:
            continue
        course = storage.courses.get(item.course_id)

        if course is not None and can_view_course(course, user):
            visible.append(item)
    data, pagination = paginate(visible, offset, limit, sort)

    return AssignmentsDto(data=data, pagination=pagination)


async def create_assignment(
    user: CurrentUserDto, payload: AssignmentCreateDto, idempotency_key: UUID
) -> AssignmentDto:
    req_hash = payload_hash(payload.model_dump(mode="json"))
    cache_key = (user.user_id, "POST:/api/v1/assignments", idempotency_key)

    async with storage.lock:
        course = require_course(payload.course_id)
        ensure_course_manage_access(course, user)
        cached = get_idempotent(cache_key, req_hash, AssignmentDto)
        if cached is not None:
            return cached
        now = now_utc()
        assignment = AssignmentDto(
            id=uuid4(),
            course_id=payload.course_id,
            title=payload.title,
            description=payload.description,
            max_attempts=payload.max_attempts,
            deadline=payload.deadline,
            created_at=now,
            updated_at=now,
        )

        storage.assignments[assignment.id] = assignment
        storage.idempotency[cache_key] = (req_hash, assignment)
        return assignment


async def get_assignment(user: CurrentUserDto, assignment_id: UUID) -> AssignmentDto:
    assignment = require_assignment(assignment_id)
    course = require_course(assignment.course_id)

    if not can_view_course(course, user):
        raise ForbiddenError("Assignment is not accessible", code="FORBIDDEN")

    return assignment


async def patch_assignment(
    user: CurrentUserDto, assignment_id: UUID, payload: AssignmentUpdateDto
) -> AssignmentDto:
    async with storage.lock:
        assignment = require_assignment(assignment_id)
        course = require_course(assignment.course_id)
        ensure_course_manage_access(course, user)
        updates = payload.model_dump(exclude_unset=True)
        updated = assignment.model_copy(update={**updates, "updated_at": now_utc()})
        storage.assignments[assignment_id] = updated

        return updated


async def delete_assignment(user: CurrentUserDto, assignment_id: UUID) -> None:
    async with storage.lock:
        assignment = require_assignment(assignment_id)
        course = require_course(assignment.course_id)
        ensure_course_manage_access(course, user)
        del storage.assignments[assignment_id]

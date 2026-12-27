from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from src.core.exceptions import ForbiddenError
from src.core.services.common import (
    IdempotencyContext,
    can_view_course,
    ensure_course_manage_access,
    get_idempotent,
    now_utc,
    paginate,
    payload_hash,
    require_assignment,
    require_course,
    save_idempotent,
)
from src.domain.entities import Assignment, CurrentUser
from src.domain.repositories import UnitOfWork


@dataclass(frozen=True, slots=True)
class AssignmentQuery:
    offset: int
    limit: int
    sort: str
    course_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class AssignmentData:
    course_id: UUID
    title: str
    deadline: datetime
    max_attempts: int
    description: str


async def list_assignments(
    uow: UnitOfWork,
    user: CurrentUser,
    query: AssignmentQuery,
) -> tuple[list[Assignment], int]:
    async with uow:
        all_items = await uow.assignments.list_all()
        visible: list[Assignment] = []
        for item in all_items:
            if query.course_id is not None and item.course_id != query.course_id:
                continue
            course = await uow.courses.get(item.course_id)
            if course is not None and await can_view_course(uow, course, user):
                visible.append(item)
        return paginate(visible, query.offset, query.limit, query.sort)


async def create_assignment(
    uow: UnitOfWork,
    user: CurrentUser,
    data: AssignmentData,
    idempotency_key: UUID,
) -> Assignment:
    req_hash = payload_hash(
        {
            "course_id": str(data.course_id),
            "title": data.title,
            "description": data.description,
            "max_attempts": data.max_attempts,
            "deadline": data.deadline.isoformat(),
        }
    )
    ctx = IdempotencyContext(
        user.user_id, "POST:/api/v1/assignments", idempotency_key, req_hash
    )

    async with uow:
        course = await require_course(uow, data.course_id)
        ensure_course_manage_access(course, user)
        cached = await get_idempotent(uow, ctx, Assignment)
        if cached is not None:
            return cached

        now = now_utc()
        assignment = Assignment(
            id=uuid4(),
            course_id=data.course_id,
            title=data.title,
            description=data.description,
            max_attempts=data.max_attempts,
            deadline=data.deadline,
            created_at=now,
            updated_at=now,
        )
        await uow.assignments.save(assignment)
        await save_idempotent(uow, ctx, assignment)
        await uow.commit()
        return assignment


async def get_assignment(
    uow: UnitOfWork, user: CurrentUser, assignment_id: UUID
) -> Assignment:
    async with uow:
        assignment = await require_assignment(uow, assignment_id)
        course = await require_course(uow, assignment.course_id)
        if not await can_view_course(uow, course, user):
            raise ForbiddenError("Assignment is not accessible", code="FORBIDDEN")
        return assignment


async def patch_assignment(
    uow: UnitOfWork,
    user: CurrentUser,
    assignment_id: UUID,
    updates: dict[str, object],
) -> Assignment:
    async with uow:
        assignment = await require_assignment(uow, assignment_id)
        course = await require_course(uow, assignment.course_id)
        ensure_course_manage_access(course, user)
        title = updates.get("title")
        description = updates.get("description")
        max_attempts = updates.get("max_attempts")
        deadline = updates.get("deadline")
        updated = Assignment(
            id=assignment.id,
            course_id=assignment.course_id,
            title=title if isinstance(title, str) else assignment.title,
            description=(
                description if isinstance(description, str) else assignment.description
            ),
            max_attempts=(
                max_attempts
                if isinstance(max_attempts, int)
                else assignment.max_attempts
            ),
            deadline=(
                deadline if isinstance(deadline, datetime) else assignment.deadline
            ),
            created_at=assignment.created_at,
            updated_at=now_utc(),
        )
        await uow.assignments.save(updated)
        await uow.commit()
        return updated


async def delete_assignment(
    uow: UnitOfWork, user: CurrentUser, assignment_id: UUID
) -> None:
    async with uow:
        assignment = await require_assignment(uow, assignment_id)
        course = await require_course(uow, assignment.course_id)
        ensure_course_manage_access(course, user)
        await uow.assignments.delete(assignment_id)
        await uow.commit()

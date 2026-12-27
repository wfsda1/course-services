from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from src.core.config import get_settings
from src.core.exceptions import ForbiddenError
from src.core.services.common import (
    IdempotencyContext,
    can_view_course,
    deserialize_page,
    ensure_course_manage_access,
    get_idempotent,
    now_utc,
    paginate,
    payload_hash,
    require_assignment,
    require_course,
    save_idempotent,
    serialize_page,
)
from src.domain.cache import CacheAdapter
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


def _assignments_list_cache_key(user: CurrentUser, query: AssignmentQuery) -> str:
    return (
        f"assignments:list:{user.role.value}:{user.user_id}:{query.course_id}:"
        f"{query.offset}:{query.limit}:{query.sort}"
    )


async def list_assignments(
    uow: UnitOfWork,
    user: CurrentUser,
    query: AssignmentQuery,
    cache: CacheAdapter | None = None,
) -> tuple[list[Assignment], int]:
    cache_key = _assignments_list_cache_key(user, query)
    if cache is not None:
        raw = await cache.get(cache_key)
        if raw is not None:
            return deserialize_page(Assignment, raw)

    async with uow:
        visible: list[Assignment] = []
        for course, items in await uow.courses.list_with_assignments():
            if query.course_id is not None and course.id != query.course_id:
                continue
            if await can_view_course(uow, course, user):
                visible.extend(items)
        result_items, total = paginate(visible, query.offset, query.limit, query.sort)

    if cache is not None:
        ttl = get_settings().cache.list_ttl_seconds
        await cache.set(cache_key, serialize_page(result_items, total), ttl)
    return result_items, total


async def create_assignment(
    uow: UnitOfWork,
    user: CurrentUser,
    data: AssignmentData,
    idempotency_key: UUID,
    cache: CacheAdapter | None = None,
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

    if cache is not None:
        await cache.delete_by_prefix("assignments:list:")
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
    cache: CacheAdapter | None = None,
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

    if cache is not None:
        await cache.delete_by_prefix("assignments:list:")
    return updated


async def delete_assignment(
    uow: UnitOfWork,
    user: CurrentUser,
    assignment_id: UUID,
    cache: CacheAdapter | None = None,
) -> None:
    async with uow:
        assignment = await require_assignment(uow, assignment_id)
        course = await require_course(uow, assignment.course_id)
        ensure_course_manage_access(course, user)
        await uow.assignments.delete(assignment_id)
        await uow.commit()

    if cache is not None:
        await cache.delete_by_prefix("assignments:list:")

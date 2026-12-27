from dataclasses import dataclass
from uuid import UUID, uuid4

from src.core.config import get_settings
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from src.core.services.common import (
    IdempotencyContext,
    PageQuery,
    can_view_course,
    can_view_course_quick,
    deserialize_entity,
    deserialize_page,
    ensure_course_manage_access,
    get_idempotent,
    now_utc,
    paginate,
    payload_hash,
    require_course,
    save_idempotent,
    serialize_entity,
    serialize_page,
)
from src.domain.cache import CacheAdapter
from src.domain.entities import Course, CurrentUser, IdempotencyRecord
from src.domain.enums import CourseStatus, UserRole
from src.domain.repositories import UnitOfWork


@dataclass(frozen=True, slots=True)
class CourseData:
    title: str
    description: str | None
    professor_id: int | None


@dataclass(frozen=True, slots=True)
class EnrollmentData:
    course_id: UUID
    student_id: int


def _course_cache_key(course_id: UUID) -> str:
    return f"course:{course_id}"


def _courses_list_cache_key(user: CurrentUser, query: PageQuery) -> str:
    return (
        f"courses:list:{user.role.value}:{user.user_id}:"
        f"{query.offset}:{query.limit}:{query.sort}"
    )


async def _invalidate_course_cache(cache: CacheAdapter | None, course_id: UUID) -> None:
    if cache is None:
        return
    await cache.delete(_course_cache_key(course_id))
    await cache.delete_by_prefix("courses:list:")
    await cache.delete_by_prefix("assignments:list:")


async def _check_cached_course_access(
    uow: UnitOfWork, course: Course, user: CurrentUser
) -> bool:
    quick = can_view_course_quick(course, user)
    if quick is not None:
        return quick
    async with uow:
        students = await uow.courses.get_students(course.id)
        return user.user_id in students


async def list_courses(
    uow: UnitOfWork,
    user: CurrentUser,
    query: PageQuery,
    cache: CacheAdapter | None = None,
) -> tuple[list[Course], int]:
    cache_key = _courses_list_cache_key(user, query)
    if cache is not None:
        raw = await cache.get(cache_key)
        if raw is not None:
            return deserialize_page(Course, raw)

    async with uow:
        all_courses = await uow.courses.list_all()
        visible = [c for c in all_courses if await can_view_course(uow, c, user)]
        items, total = paginate(visible, query.offset, query.limit, query.sort)

    if cache is not None:
        ttl = get_settings().cache.list_ttl_seconds
        await cache.set(cache_key, serialize_page(items, total), ttl)
    return items, total


async def create_course(
    uow: UnitOfWork,
    user: CurrentUser,
    data: CourseData,
    idempotency_key: UUID,
    cache: CacheAdapter | None = None,
) -> Course:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can create courses", code="FORBIDDEN")

    req_hash = payload_hash(
        {
            "title": data.title,
            "description": data.description,
            "professor_id": data.professor_id,
        }
    )
    ctx = IdempotencyContext(
        user.user_id, "POST:/api/v1/courses", idempotency_key, req_hash
    )

    async with uow:
        cached = await get_idempotent(uow, ctx, Course)
        if cached is not None:
            return cached

        now = now_utc()
        course = Course(
            id=uuid4(),
            title=data.title,
            description=data.description,
            professor_id=data.professor_id,
            status=CourseStatus.DRAFT,
            created_at=now,
            updated_at=now,
        )
        await uow.courses.save(course)
        await save_idempotent(uow, ctx, course)
        await uow.commit()

    if cache is not None:
        await cache.delete_by_prefix("courses:list:")
    return course


async def get_course(
    uow: UnitOfWork,
    user: CurrentUser,
    course_id: UUID,
    cache: CacheAdapter | None = None,
) -> Course:
    cache_key = _course_cache_key(course_id)
    if cache is not None:
        raw = await cache.get(cache_key)
        if raw is not None:
            course = deserialize_entity(Course, raw)
            if not await _check_cached_course_access(uow, course, user):
                raise ForbiddenError("Course is not accessible", code="FORBIDDEN")
            return course

    async with uow:
        course = await require_course(uow, course_id)
        allowed = await can_view_course(uow, course, user)

    if not allowed:
        raise ForbiddenError("Course is not accessible", code="FORBIDDEN")

    if cache is not None:
        ttl = get_settings().cache.course_ttl_seconds
        await cache.set(cache_key, serialize_entity(course), ttl)
    return course


async def patch_course(
    uow: UnitOfWork,
    user: CurrentUser,
    course_id: UUID,
    updates: dict[str, object],
    cache: CacheAdapter | None = None,
) -> Course:
    async with uow:
        course = await require_course(uow, course_id)
        ensure_course_manage_access(course, user)
        title = updates.get("title")
        description = updates.get("description")
        professor_id = updates.get("professor_id")
        status = updates.get("status")
        updated = Course(
            id=course.id,
            title=title if isinstance(title, str) else course.title,
            description=(
                description
                if "description" in updates
                and (description is None or isinstance(description, str))
                else course.description
            ),
            professor_id=(
                professor_id
                if "professor_id" in updates
                and (professor_id is None or isinstance(professor_id, int))
                else course.professor_id
            ),
            status=status if isinstance(status, CourseStatus) else course.status,
            created_at=course.created_at,
            updated_at=now_utc(),
        )
        await uow.courses.save(updated)
        await uow.commit()

    await _invalidate_course_cache(cache, course_id)
    return updated


async def put_course(
    uow: UnitOfWork,
    user: CurrentUser,
    course_id: UUID,
    data: CourseData,
    cache: CacheAdapter | None = None,
) -> Course:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can replace courses", code="FORBIDDEN")
    async with uow:
        course = await require_course(uow, course_id)
        updated = Course(
            id=course.id,
            title=data.title,
            description=data.description,
            professor_id=data.professor_id,
            status=course.status,
            created_at=course.created_at,
            updated_at=now_utc(),
        )
        await uow.courses.save(updated)
        await uow.commit()

    await _invalidate_course_cache(cache, course_id)
    return updated


async def delete_course(
    uow: UnitOfWork,
    user: CurrentUser,
    course_id: UUID,
    cache: CacheAdapter | None = None,
) -> None:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can delete courses", code="FORBIDDEN")
    async with uow:
        await require_course(uow, course_id)
        await uow.courses.delete(course_id)
        await uow.commit()

    await _invalidate_course_cache(cache, course_id)


async def get_course_students(
    uow: UnitOfWork, user: CurrentUser, course_id: UUID
) -> list[int]:
    async with uow:
        course = await require_course(uow, course_id)
        ensure_course_manage_access(course, user)
        return await uow.courses.get_students(course_id)


async def _invalidate_student_cache(
    cache: CacheAdapter | None, student_id: int
) -> None:
    if cache is None:
        return
    await cache.delete_by_prefix(f"courses:list:student:{student_id}:")
    await cache.delete_by_prefix(f"assignments:list:student:{student_id}:")


async def enroll_student(
    uow: UnitOfWork,
    user: CurrentUser,
    data: EnrollmentData,
    idempotency_key: UUID,
    cache: CacheAdapter | None = None,
) -> None:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can enroll students", code="FORBIDDEN")

    op = f"POST:/api/v1/courses/{data.course_id}/students/{data.student_id}"
    req_hash = payload_hash(
        {"course_id": str(data.course_id), "student_id": data.student_id}
    )

    async with uow:
        await require_course(uow, data.course_id)
        existing = await uow.idempotency.get(user.user_id, op, idempotency_key)
        if existing is not None:
            if existing.payload_hash != req_hash:
                raise ConflictError("Idempotency-Key conflict", code="CONFLICT")
            return

        await uow.courses.add_student(data.course_id, data.student_id)
        await uow.idempotency.save(
            IdempotencyRecord(
                user_id=user.user_id,
                operation=op,
                key=idempotency_key,
                payload_hash=req_hash,
                response_data={},
            )
        )
        await uow.commit()

    await _invalidate_student_cache(cache, data.student_id)


async def remove_student(
    uow: UnitOfWork,
    user: CurrentUser,
    course_id: UUID,
    student_id: int,
    cache: CacheAdapter | None = None,
) -> None:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can remove students", code="FORBIDDEN")
    async with uow:
        await require_course(uow, course_id)
        students = await uow.courses.get_students(course_id)
        if student_id not in students:
            raise NotFoundError(
                "Student is not enrolled in this course",
                code="STUDENT_NOT_ENROLLED",
            )
        await uow.courses.remove_student(course_id, student_id)
        await uow.commit()

    await _invalidate_student_cache(cache, student_id)

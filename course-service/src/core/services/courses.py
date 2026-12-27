from dataclasses import dataclass
from uuid import UUID, uuid4

from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from src.core.services.common import (
    IdempotencyContext,
    can_view_course,
    ensure_course_manage_access,
    get_idempotent,
    now_utc,
    paginate,
    payload_hash,
    require_course,
    save_idempotent,
)
from src.domain.entities import Course, CurrentUser, IdempotencyRecord
from src.domain.enums import CourseStatus, UserRole
from src.domain.repositories import UnitOfWork


@dataclass(frozen=True, slots=True)
class CourseData:
    title: str
    description: str | None
    professor_id: int | None


async def list_courses(
    uow: UnitOfWork, user: CurrentUser, offset: int, limit: int, sort: str
) -> tuple[list[Course], int]:
    async with uow:
        all_courses = await uow.courses.list_all()
        visible = [c for c in all_courses if await can_view_course(uow, c, user)]
        return paginate(visible, offset, limit, sort)


async def create_course(
    uow: UnitOfWork,
    user: CurrentUser,
    data: CourseData,
    idempotency_key: UUID,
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
        return course


async def get_course(uow: UnitOfWork, user: CurrentUser, course_id: UUID) -> Course:
    async with uow:
        course = await require_course(uow, course_id)
        if not await can_view_course(uow, course, user):
            raise ForbiddenError("Course is not accessible", code="FORBIDDEN")
        return course


async def patch_course(
    uow: UnitOfWork,
    user: CurrentUser,
    course_id: UUID,
    updates: dict[str, object],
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
        return updated


async def put_course(
    uow: UnitOfWork,
    user: CurrentUser,
    course_id: UUID,
    data: CourseData,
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
        return updated


async def delete_course(uow: UnitOfWork, user: CurrentUser, course_id: UUID) -> None:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can delete courses", code="FORBIDDEN")
    async with uow:
        await require_course(uow, course_id)
        await uow.courses.delete(course_id)
        await uow.commit()


async def get_course_students(
    uow: UnitOfWork, user: CurrentUser, course_id: UUID
) -> list[int]:
    async with uow:
        course = await require_course(uow, course_id)
        ensure_course_manage_access(course, user)
        return await uow.courses.get_students(course_id)


async def enroll_student(
    uow: UnitOfWork,
    user: CurrentUser,
    course_id: UUID,
    student_id: int,
    idempotency_key: UUID,
) -> None:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can enroll students", code="FORBIDDEN")

    op = f"POST:/api/v1/courses/{course_id}/students/{student_id}"
    req_hash = payload_hash({"course_id": str(course_id), "student_id": student_id})

    async with uow:
        await require_course(uow, course_id)
        existing = await uow.idempotency.get(user.user_id, op, idempotency_key)
        if existing is not None:
            if existing.payload_hash != req_hash:
                raise ConflictError("Idempotency-Key conflict", code="CONFLICT")
            return

        await uow.courses.add_student(course_id, student_id)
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


async def remove_student(
    uow: UnitOfWork, user: CurrentUser, course_id: UUID, student_id: int
) -> None:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can remove students", code="FORBIDDEN")
    async with uow:
        await require_course(uow, course_id)
        students = await uow.courses.get_students(course_id)
        if student_id not in students:
            raise NotFoundError("Student is not enrolled", code="STUDENT_NOT_FOUND")
        await uow.courses.remove_student(course_id, student_id)
        await uow.commit()

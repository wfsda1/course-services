from uuid import UUID, uuid4

from src.core.exceptions import ForbiddenError, NotFoundError
from src.core.services.common import (
    can_view_course,
    ensure_course_manage_access,
    get_idempotent,
    now_utc,
    paginate,
    payload_hash,
    require_course,
)
from src.core.storage import storage
from src.web.dto.inputs import CourseCreateDto, CourseUpdateDto
from src.web.dto.outputs import (
    CourseDto,
    CoursesDto,
    CourseStatus,
    CourseStudentsDto,
    CurrentUserDto,
    EnrollmentDto,
    UserRole,
)


async def list_courses(
    user: CurrentUserDto, offset: int, limit: int, sort: str
) -> CoursesDto:
    visible = [c for c in storage.courses.values() if can_view_course(c, user)]
    data, pagination = paginate(visible, offset, limit, sort)
    return CoursesDto(data=data, pagination=pagination)


async def create_course(
    user: CurrentUserDto, payload: CourseCreateDto, idempotency_key: UUID
) -> CourseDto:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can create courses", code="FORBIDDEN")

    req_hash = payload_hash(payload.model_dump(mode="json"))
    cache_key = (user.user_id, "POST:/api/v1/courses", idempotency_key)

    async with storage.lock:
        cached = get_idempotent(cache_key, req_hash, CourseDto)
        if cached is not None:
            return cached

        now = now_utc()
        course = CourseDto(
            id=uuid4(),
            title=payload.title,
            description=payload.description,
            professor_id=payload.professor_id,
            status=CourseStatus.DRAFT,
            created_at=now,
            updated_at=now,
        )
        storage.courses[course.id] = course
        storage.course_students[course.id] = set()
        storage.idempotency[cache_key] = (req_hash, course)
        return course


async def get_course(user: CurrentUserDto, course_id: UUID) -> CourseDto:
    course = require_course(course_id)

    if not can_view_course(course, user):
        raise ForbiddenError("Course is not accessible", code="FORBIDDEN")

    return course


async def patch_course(
    user: CurrentUserDto, course_id: UUID, payload: CourseUpdateDto
) -> CourseDto:
    async with storage.lock:
        course = require_course(course_id)
        ensure_course_manage_access(course, user)
        updates = payload.model_dump(exclude_unset=True)
        updated = course.model_copy(update={**updates, "updated_at": now_utc()})
        storage.courses[course_id] = updated

        return updated


async def put_course(
    user: CurrentUserDto, course_id: UUID, payload: CourseCreateDto
) -> CourseDto:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can replace courses", code="FORBIDDEN")

    async with storage.lock:
        course = require_course(course_id)
        updated = course.model_copy(
            update={**payload.model_dump(), "updated_at": now_utc()}
        )
        storage.courses[course_id] = updated

        return updated


async def delete_course(user: CurrentUserDto, course_id: UUID) -> None:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can delete courses", code="FORBIDDEN")

    async with storage.lock:
        require_course(course_id)
        del storage.courses[course_id]
        storage.course_students.pop(course_id, None)


async def get_course_students(
    user: CurrentUserDto, course_id: UUID
) -> CourseStudentsDto:
    course = require_course(course_id)
    ensure_course_manage_access(course, user)
    students = sorted(storage.course_students.get(course_id, set()))

    return CourseStudentsDto(course_id=course_id, students_ids=students)


async def enroll_student(
    user: CurrentUserDto, course_id: UUID, student_id: int, idempotency_key: UUID
) -> EnrollmentDto:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can enroll students", code="FORBIDDEN")

    cache_key = (
        user.user_id,
        f"POST:/api/v1/courses/{course_id}/students/{student_id}",
        idempotency_key,
    )
    req_hash = payload_hash({"course_id": str(course_id), "student_id": student_id})

    async with storage.lock:
        require_course(course_id)
        cached = get_idempotent(cache_key, req_hash, EnrollmentDto)

        if cached is not None:
            return cached

        storage.course_students.setdefault(course_id, set()).add(student_id)
        enrollment = EnrollmentDto(course_id=course_id, student_id=student_id)
        storage.idempotency[cache_key] = (req_hash, enrollment)
        return enrollment


async def remove_student(
    user: CurrentUserDto, course_id: UUID, student_id: int
) -> None:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Only admin can remove students", code="FORBIDDEN")

    async with storage.lock:
        require_course(course_id)
        students = storage.course_students.get(course_id, set())

        if student_id not in students:
            raise NotFoundError("Student is not enrolled", code="STUDENT_NOT_FOUND")
        students.remove(student_id)

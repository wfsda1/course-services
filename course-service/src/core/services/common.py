import hashlib
import json
from datetime import UTC, datetime
from typing import TypeVar
from uuid import UUID

from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from src.core.storage import storage
from src.web.dto.outputs import (
    AssignmentDto,
    CourseDto,
    CourseStatus,
    CurrentUserDto,
    PaginationDto,
    ServiceInfoDto,
    SubmissionDto,
    UserRole,
)

ItemT = TypeVar("ItemT", CourseDto, AssignmentDto, SubmissionDto)
StoredT = TypeVar("StoredT")


def get_service_info() -> ServiceInfoDto:
    return ServiceInfoDto()


def now_utc() -> datetime:
    return datetime.now(UTC)


def payload_hash(payload: object) -> str:
    serialized = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def get_idempotent(
    cache_key: tuple[int, str, UUID],
    req_hash: str,
    expected_type: type[StoredT],
) -> StoredT | None:
    if cache_key not in storage.idempotency:
        return None

    saved_hash, saved_obj = storage.idempotency[cache_key]
    if saved_hash != req_hash or not isinstance(saved_obj, expected_type):
        raise ConflictError("Idempotency-Key conflict", code="CONFLICT")
    return saved_obj


def paginate(
    items: list[ItemT], offset: int, limit: int, sort: str
) -> tuple[list[ItemT], PaginationDto]:
    reverse = sort == "created_at:desc"

    sorted_items = sorted(items, key=lambda x: (x.created_at, x.id), reverse=reverse)
    sliced = sorted_items[offset : offset + limit]

    return sliced, PaginationDto(offset=offset, limit=limit, total=len(sorted_items))


def require_course(course_id: UUID) -> CourseDto:
    course = storage.courses.get(course_id)

    if course is None:
        raise NotFoundError("Course not found", code="COURSE_NOT_FOUND")

    return course


def require_assignment(assignment_id: UUID) -> AssignmentDto:
    assignment = storage.assignments.get(assignment_id)

    if assignment is None:
        raise NotFoundError("Assignment not found", code="ASSIGNMENT_NOT_FOUND")
    return assignment


def require_submission(submission_id: UUID) -> SubmissionDto:
    submission = storage.submissions.get(submission_id)

    if submission is None:
        raise NotFoundError("Submission not found", code="SUBMISSION_NOT_FOUND")

    return submission


def ensure_course_manage_access(course: CourseDto, user: CurrentUserDto) -> None:
    if user.role == UserRole.ADMIN:
        return

    if user.role == UserRole.PROFESSOR and course.professor_id == user.user_id:
        return

    raise ForbiddenError("Insufficient permissions for this course", code="FORBIDDEN")


def can_view_course(course: CourseDto, user: CurrentUserDto) -> bool:
    if user.role == UserRole.ADMIN:
        return True

    if user.role == UserRole.PROFESSOR:
        return (
            course.professor_id == user.user_id
            or course.status == CourseStatus.PUBLISHED
        )
    students = storage.course_students.get(course.id, set())

    return course.status == CourseStatus.PUBLISHED or user.user_id in students

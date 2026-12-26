from uuid import UUID, uuid4

from src.core.checker import ExternalCodeChecker, get_code_checker
from src.core.exceptions import ConflictError, ForbiddenError
from src.core.services.common import (
    ensure_course_manage_access,
    get_idempotent,
    now_utc,
    paginate,
    payload_hash,
    require_assignment,
    require_course,
    require_submission,
)
from src.core.storage import storage
from src.web.dto.inputs import SubmissionCreateDto
from src.web.dto.outputs import (
    CurrentUserDto,
    SubmissionDto,
    SubmissionsDto,
    UserRole,
)


async def list_submissions(
    user: CurrentUserDto, offset: int, limit: int, sort: str
) -> SubmissionsDto:
    visible: list[SubmissionDto] = []

    for sub in storage.submissions.values():
        if user.role == UserRole.ADMIN:
            visible.append(sub)
        elif user.role == UserRole.STUDENT and sub.student_id == user.user_id:
            visible.append(sub)
        elif user.role == UserRole.PROFESSOR:
            assignment = storage.assignments.get(sub.assignment_id)
            course = storage.courses.get(assignment.course_id) if assignment else None
            if course is not None and course.professor_id == user.user_id:
                visible.append(sub)

    data, pagination = paginate(visible, offset, limit, sort)
    return SubmissionsDto(data=data, pagination=pagination)


def _check_submission_allowed(
    user: CurrentUserDto,
    payload: SubmissionCreateDto,
) -> int:
    assignment = require_assignment(payload.assignment_id)
    students = storage.course_students.get(assignment.course_id, set())

    if user.user_id not in students:
        raise ForbiddenError("Student is not enrolled in this course", code="FORBIDDEN")

    existing = [
        s
        for s in storage.submissions.values()
        if s.assignment_id == payload.assignment_id and s.student_id == user.user_id
    ]

    if len(existing) >= assignment.max_attempts:
        raise ConflictError(
            "Maximum submission attempts exceeded",
            code="ATTEMPTS_LIMIT_EXCEEDED",
        )
    return len(existing) + 1


async def create_submission(
    user: CurrentUserDto,
    payload: SubmissionCreateDto,
    idempotency_key: UUID,
    checker: ExternalCodeChecker | None = None,
) -> SubmissionDto:
    if user.role != UserRole.STUDENT:
        raise ForbiddenError("Only students can submit solutions", code="FORBIDDEN")

    req_hash = payload_hash(payload.model_dump(mode="json"))
    cache_key = (user.user_id, "POST:/api/v1/submissions", idempotency_key)

    async with storage.lock:
        cached = get_idempotent(cache_key, req_hash, SubmissionDto)
        if cached is not None:
            return cached
        _check_submission_allowed(user, payload)

    active_checker = checker or get_code_checker()
    status, auto_score = await active_checker.evaluate(str(payload.repository_url))

    async with storage.lock:
        cached = get_idempotent(cache_key, req_hash, SubmissionDto)
        if cached is not None:
            return cached
        attempt_number = _check_submission_allowed(user, payload)

        now = now_utc()
        submission = SubmissionDto(
            id=uuid4(),
            assignment_id=payload.assignment_id,
            student_id=user.user_id,
            repository_url=str(payload.repository_url),
            status=status,
            attempt=attempt_number,
            auto_score=auto_score,
            created_at=now,
            updated_at=now,
        )

        storage.submissions[submission.id] = submission
        storage.idempotency[cache_key] = (req_hash, submission)
        return submission


async def get_submission(user: CurrentUserDto, submission_id: UUID) -> SubmissionDto:
    sub = require_submission(submission_id)
    if user.role == UserRole.ADMIN:
        return sub

    if user.role == UserRole.STUDENT:
        if sub.student_id != user.user_id:
            raise ForbiddenError(
                "Cannot view other student's submission", code="FORBIDDEN"
            )
        return sub

    assignment = require_assignment(sub.assignment_id)
    course = require_course(assignment.course_id)
    ensure_course_manage_access(course, user)
    return sub

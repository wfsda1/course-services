from dataclasses import dataclass
from uuid import UUID, uuid4

from src.core.checker import ExternalCodeChecker, get_code_checker
from src.core.exceptions import ConflictError, ForbiddenError
from src.core.services.common import (
    IdempotencyContext,
    ensure_course_manage_access,
    get_idempotent,
    now_utc,
    paginate,
    payload_hash,
    require_assignment,
    require_course,
    require_submission,
    save_idempotent,
)
from src.domain.entities import CurrentUser, OutboxEvent, Submission
from src.domain.enums import UserRole
from src.domain.repositories import UnitOfWork


@dataclass(frozen=True, slots=True)
class SubmissionData:
    assignment_id: UUID
    repository_url: str


async def list_submissions(
    uow: UnitOfWork, user: CurrentUser, offset: int, limit: int, sort: str
) -> tuple[list[Submission], int]:
    async with uow:
        all_subs = await uow.submissions.list_all()
        visible: list[Submission] = []
        for sub in all_subs:
            if user.role == UserRole.ADMIN:
                visible.append(sub)
            elif user.role == UserRole.STUDENT and sub.student_id == user.user_id:
                visible.append(sub)
            elif user.role == UserRole.PROFESSOR:
                assignment = await uow.assignments.get(sub.assignment_id)
                course = (
                    await uow.courses.get(assignment.course_id)
                    if assignment is not None
                    else None
                )
                if course is not None and course.professor_id == user.user_id:
                    visible.append(sub)
        return paginate(visible, offset, limit, sort)


async def _check_submission_allowed(
    uow: UnitOfWork, user: CurrentUser, assignment_id: UUID
) -> int:
    assignment = await require_assignment(uow, assignment_id)
    students = await uow.courses.get_students(assignment.course_id)
    if user.user_id not in students:
        raise ForbiddenError("Student is not enrolled in this course", code="FORBIDDEN")

    existing = await uow.submissions.list_by_student_and_assignment(
        user.user_id, assignment_id
    )
    if len(existing) >= assignment.max_attempts:
        raise ConflictError(
            "Maximum submission attempts exceeded",
            code="ATTEMPTS_LIMIT_EXCEEDED",
        )
    return len(existing) + 1


async def create_submission(
    uow: UnitOfWork,
    user: CurrentUser,
    data: SubmissionData,
    idempotency_key: UUID,
    checker: ExternalCodeChecker | None = None,
) -> Submission:
    if user.role != UserRole.STUDENT:
        raise ForbiddenError("Only students can submit solutions", code="FORBIDDEN")

    req_hash = payload_hash(
        {
            "assignment_id": str(data.assignment_id),
            "repository_url": data.repository_url,
        }
    )
    ctx = IdempotencyContext(
        user.user_id, "POST:/api/v1/submissions", idempotency_key, req_hash
    )

    async with uow:
        cached = await get_idempotent(uow, ctx, Submission)
        if cached is not None:
            return cached
        await _check_submission_allowed(uow, user, data.assignment_id)

    active_checker = checker or get_code_checker()
    status, auto_score = await active_checker.evaluate(data.repository_url)

    async with uow:
        cached = await get_idempotent(uow, ctx, Submission)
        if cached is not None:
            return cached
        attempt_number = await _check_submission_allowed(uow, user, data.assignment_id)

        now = now_utc()
        submission = Submission(
            id=uuid4(),
            assignment_id=data.assignment_id,
            student_id=user.user_id,
            repository_url=data.repository_url,
            status=status,
            attempt=attempt_number,
            auto_score=auto_score,
            created_at=now,
            updated_at=now,
        )
        await uow.submissions.save(submission)
        await uow.outbox.add(
            OutboxEvent(
                id=uuid4(),
                event_type="submission.created",
                payload={
                    "submission_id": str(submission.id),
                    "assignment_id": str(data.assignment_id),
                    "student_id": user.user_id,
                    "status": status.value,
                },
                created_at=now,
            )
        )
        await save_idempotent(uow, ctx, submission)
        await uow.commit()
        return submission


async def get_submission(
    uow: UnitOfWork, user: CurrentUser, submission_id: UUID
) -> Submission:
    async with uow:
        sub = await require_submission(uow, submission_id)
        if user.role == UserRole.ADMIN:
            return sub
        if user.role == UserRole.STUDENT:
            if sub.student_id != user.user_id:
                raise ForbiddenError(
                    "Cannot view other student's submission", code="FORBIDDEN"
                )
            return sub
        assignment = await require_assignment(uow, sub.assignment_id)
        course = await require_course(uow, assignment.course_id)
        ensure_course_manage_access(course, user)
        return sub

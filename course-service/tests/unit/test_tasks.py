from datetime import UTC, datetime
from uuid import uuid4

from src.core.exceptions import ExternalServiceUnavailableError, NotFoundError
from src.core.services import assignments, courses, submissions
from src.core.services.assignments import AssignmentData
from src.core.services.courses import CourseData, EnrollmentData
from src.core.services.submissions import SubmissionData
from src.domain.clients import CodeCheckerClient
from src.domain.entities import CurrentUser
from src.domain.enums import CourseStatus, SubmissionStatus, UserRole
from src.infrastructure.in_memory import InMemoryStore, InMemoryUnitOfWork
from src.infrastructure.tasks.broker import broker
from src.infrastructure.tasks.jobs import (
    dispatch_outbox_events,
    evaluate_submission_task,
)


class _FlakyChecker(CodeCheckerClient):
    def __init__(self, fail_times: int) -> None:
        self._fail_times = fail_times
        self.calls = 0

    async def evaluate(
        self, repository_url: str
    ) -> tuple[SubmissionStatus, float | None]:
        self.calls += 1
        if self.calls <= self._fail_times:
            raise ExternalServiceUnavailableError(
                "Temporary outage", code="CHECKER_UNAVAILABLE"
            )
        return SubmissionStatus.COMPLETED, 91.0


class _PendingChecker(CodeCheckerClient):
    async def evaluate(
        self, repository_url: str
    ) -> tuple[SubmissionStatus, float | None]:
        return SubmissionStatus.PENDING, None


async def test_taskiq_evaluate_submission_retries_and_idempotency() -> None:
    store = InMemoryStore()
    uow = InMemoryUnitOfWork(store)
    admin = CurrentUser(user_id=3, role=UserRole.ADMIN)
    prof = CurrentUser(user_id=5, role=UserRole.PROFESSOR)
    student = CurrentUser(user_id=21, role=UserRole.STUDENT)

    course = await courses.create_course(
        uow, admin, CourseData("Computer Networks", None, 5), uuid4()
    )
    await courses.patch_course(uow, prof, course.id, {"status": CourseStatus.PUBLISHED})
    await courses.enroll_student(uow, admin, EnrollmentData(course.id, 21), uuid4())
    assignment = await assignments.create_assignment(
        uow,
        prof,
        AssignmentData(
            course.id,
            "Socket lab",
            datetime(2026, 12, 31, tzinfo=UTC),
            3,
            "TCP echo server",
        ),
        uuid4(),
    )
    sub = await submissions.create_submission(
        uow,
        student,
        SubmissionData(assignment.id, "https://github.com/wfsda1/course-services"),
        uuid4(),
        checker=_PendingChecker(),
    )

    flaky = _FlakyChecker(fail_times=2)
    broker.state.uow_factory = lambda: InMemoryUnitOfWork(store)
    broker.state.checker = flaky
    await broker.startup()
    try:
        event_id = str(uuid4())
        task = await evaluate_submission_task.kiq(
            str(sub.id), sub.repository_url, event_id
        )
        res = await task.wait_result()
        assert res.return_value == SubmissionStatus.COMPLETED.value
        assert flaky.calls == 3
        assert store.submissions[sub.id].auto_score == 91.0

        replay = await evaluate_submission_task.kiq(
            str(sub.id), sub.repository_url, event_id
        )
        assert (await replay.wait_result()).return_value == "COMPLETED"
        assert flaky.calls == 3

        second_event = await evaluate_submission_task.kiq(
            str(sub.id), sub.repository_url, str(uuid4())
        )
        assert (await second_event.wait_result()).return_value == "COMPLETED"
        assert flaky.calls == 3

        missing = await evaluate_submission_task.kiq(
            str(uuid4()), sub.repository_url, str(uuid4())
        )
        assert isinstance((await missing.wait_result()).error, NotFoundError)
    finally:
        await broker.shutdown()
        broker.state.uow_factory = None
        broker.state.checker = None


async def test_taskiq_dispatch_outbox_events() -> None:
    store = InMemoryStore()
    uow = InMemoryUnitOfWork(store)
    admin = CurrentUser(user_id=3, role=UserRole.ADMIN)
    prof = CurrentUser(user_id=5, role=UserRole.PROFESSOR)
    student = CurrentUser(user_id=21, role=UserRole.STUDENT)

    course = await courses.create_course(
        uow, admin, CourseData("Distributed Databases", None, 5), uuid4()
    )
    await courses.patch_course(uow, prof, course.id, {"status": CourseStatus.PUBLISHED})
    await courses.enroll_student(uow, admin, EnrollmentData(course.id, 21), uuid4())
    assignment = await assignments.create_assignment(
        uow,
        prof,
        AssignmentData(
            course.id,
            "Replication lab",
            datetime(2026, 12, 31, tzinfo=UTC),
            3,
            "Raft consensus",
        ),
        uuid4(),
    )
    await submissions.create_submission(
        uow,
        student,
        SubmissionData(assignment.id, "https://github.com/wfsda1/course-services"),
        uuid4(),
        checker=_PendingChecker(),
    )

    broker.state.uow_factory = lambda: InMemoryUnitOfWork(store)
    await broker.startup()
    try:
        first = await dispatch_outbox_events.kiq()
        assert (await first.wait_result()).return_value == 1

        second = await dispatch_outbox_events.kiq()
        assert (await second.wait_result()).return_value == 0
    finally:
        await broker.shutdown()
        broker.state.uow_factory = None

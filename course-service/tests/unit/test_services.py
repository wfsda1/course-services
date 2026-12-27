from datetime import UTC, datetime
from uuid import uuid4

import pytest

from src.core.checker import ExternalCodeChecker
from src.core.services import assignments, courses, reviews, submissions
from src.core.services.assignments import AssignmentData
from src.core.services.courses import CourseData, EnrollmentData
from src.core.services.reviews import ReviewData
from src.core.services.submissions import SubmissionData
from src.domain.entities import CurrentUser
from src.domain.enums import CourseStatus, UserRole
from src.infrastructure.in_memory import InMemoryStore, InMemoryUnitOfWork


async def test_unit_of_work_rollback_on_error() -> None:
    store = InMemoryStore()
    uow = InMemoryUnitOfWork(store)
    admin = CurrentUser(user_id=0, role=UserRole.ADMIN)

    await courses.create_course(
        uow, admin, CourseData("Initial Course Title", None, 1), uuid4()
    )
    assert len(store.courses) == 1

    with pytest.raises(ValueError):
        async with uow:
            course = (await uow.courses.list_all())[0]
            course.title = "Corrupted Title"
            await uow.courses.save(course)
            raise ValueError("db error")

    saved = list(store.courses.values())[0]
    assert saved.title == "Initial Course Title"


async def test_isolated_services_and_transactional_outbox() -> None:
    store = InMemoryStore()
    uow = InMemoryUnitOfWork(store)
    admin = CurrentUser(user_id=0, role=UserRole.ADMIN)
    prof = CurrentUser(user_id=1, role=UserRole.PROFESSOR)
    student = CurrentUser(user_id=10, role=UserRole.STUDENT)

    idem_key = uuid4()
    course_data = CourseData("Algorithms and Data Structures", None, 1)
    course = await courses.create_course(uow, admin, course_data, idem_key)
    cached = await courses.create_course(uow, admin, course_data, idem_key)
    assert isinstance(cached.status, CourseStatus)
    assert cached.id == course.id

    await courses.patch_course(uow, prof, course.id, {"status": CourseStatus.PUBLISHED})
    await courses.enroll_student(uow, admin, EnrollmentData(course.id, 10), uuid4())

    assignment = await assignments.create_assignment(
        uow,
        prof,
        AssignmentData(
            course.id,
            "Homework 1",
            datetime(2026, 12, 31, tzinfo=UTC),
            3,
            "Implement binary search tree",
        ),
        uuid4(),
    )

    checker = ExternalCodeChecker(max_concurrency=1, timeout_seconds=1.0, delay=0.0)
    sub = await submissions.create_submission(
        uow,
        student,
        SubmissionData(assignment.id, "https://github.com/wfsda1/course-services"),
        uuid4(),
        checker=checker,
    )
    await reviews.create_review(
        uow, prof, ReviewData(sub.id, 100, "Excellent"), uuid4()
    )

    pending_events = await uow.outbox.list_pending()
    assert [e.event_type for e in pending_events] == [
        "submission.created",
        "review.created",
    ]
    for event in pending_events:
        await uow.outbox.mark_published(event.id)
    assert await uow.outbox.list_pending() == []

import asyncio
import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import TracebackType
from uuid import UUID
from weakref import WeakKeyDictionary

from src.domain.entities import (
    Assignment,
    Course,
    IdempotencyRecord,
    OutboxEvent,
    Review,
    Submission,
)
from src.domain.repositories import (
    AssignmentRepository,
    CourseRepository,
    IdempotencyRepository,
    OutboxRepository,
    ReviewRepository,
    SubmissionRepository,
    UnitOfWork,
)


@dataclass(eq=False)
class InMemoryStore:
    courses: dict[UUID, Course] = field(default_factory=dict)
    course_students: dict[UUID, set[int]] = field(default_factory=dict)
    assignments: dict[UUID, Assignment] = field(default_factory=dict)
    submissions: dict[UUID, Submission] = field(default_factory=dict)
    reviews: dict[UUID, Review] = field(default_factory=dict)
    outbox: dict[UUID, OutboxEvent] = field(default_factory=dict)
    idempotency: dict[tuple[int, str, UUID], IdempotencyRecord] = field(
        default_factory=dict
    )

    def reset(self) -> None:
        self.courses.clear()
        self.course_students.clear()
        self.assignments.clear()
        self.submissions.clear()
        self.reviews.clear()
        self.outbox.clear()
        self.idempotency.clear()


_STORE_LOCKS: WeakKeyDictionary[InMemoryStore, asyncio.Lock] = WeakKeyDictionary()


def _lock_for(store: InMemoryStore) -> asyncio.Lock:
    lock = _STORE_LOCKS.get(store)
    if lock is None:
        lock = asyncio.Lock()
        _STORE_LOCKS[store] = lock
    return lock


class InMemoryCourseRepository(CourseRepository):
    def __init__(self, store: InMemoryStore, on_write: Callable[[], None]) -> None:
        self._store = store
        self._on_write = on_write

    async def get(self, course_id: UUID) -> Course | None:
        course = self._store.courses.get(course_id)
        return copy.copy(course) if course is not None else None

    async def list_all(self) -> list[Course]:
        return [copy.copy(c) for c in self._store.courses.values()]

    async def list_with_assignments(
        self,
    ) -> list[tuple[Course, list[Assignment]]]:
        by_course: dict[UUID, list[Assignment]] = {}
        for assignment in self._store.assignments.values():
            by_course.setdefault(assignment.course_id, []).append(copy.copy(assignment))
        return [
            (copy.copy(course), by_course.get(course.id, []))
            for course in self._store.courses.values()
        ]

    async def save(self, course: Course) -> None:
        self._on_write()
        self._store.courses[course.id] = copy.copy(course)
        self._store.course_students.setdefault(course.id, set())

    async def delete(self, course_id: UUID) -> None:
        self._on_write()
        self._store.courses.pop(course_id, None)
        self._store.course_students.pop(course_id, None)
        assignment_ids = [
            a.id for a in self._store.assignments.values() if a.course_id == course_id
        ]
        for assignment_id in assignment_ids:
            self._store.assignments.pop(assignment_id, None)
        submission_ids = [
            s.id
            for s in self._store.submissions.values()
            if s.assignment_id in assignment_ids
        ]
        for submission_id in submission_ids:
            self._store.submissions.pop(submission_id, None)
            self._store.reviews.pop(submission_id, None)

    async def get_students(self, course_id: UUID) -> list[int]:
        return sorted(self._store.course_students.get(course_id, set()))

    async def add_student(self, course_id: UUID, student_id: int) -> None:
        self._on_write()
        self._store.course_students.setdefault(course_id, set()).add(student_id)

    async def remove_student(self, course_id: UUID, student_id: int) -> None:
        self._on_write()
        self._store.course_students.get(course_id, set()).discard(student_id)


class InMemoryAssignmentRepository(AssignmentRepository):
    def __init__(self, store: InMemoryStore, on_write: Callable[[], None]) -> None:
        self._store = store
        self._on_write = on_write

    async def get(self, assignment_id: UUID) -> Assignment | None:
        item = self._store.assignments.get(assignment_id)
        return copy.copy(item) if item is not None else None

    async def list_all(self) -> list[Assignment]:
        return [copy.copy(a) for a in self._store.assignments.values()]

    async def save(self, assignment: Assignment) -> None:
        self._on_write()
        self._store.assignments[assignment.id] = copy.copy(assignment)

    async def delete(self, assignment_id: UUID) -> None:
        self._on_write()
        self._store.assignments.pop(assignment_id, None)
        submission_ids = [
            s.id
            for s in self._store.submissions.values()
            if s.assignment_id == assignment_id
        ]
        for submission_id in submission_ids:
            self._store.submissions.pop(submission_id, None)
            self._store.reviews.pop(submission_id, None)


class InMemorySubmissionRepository(SubmissionRepository):
    def __init__(self, store: InMemoryStore, on_write: Callable[[], None]) -> None:
        self._store = store
        self._on_write = on_write

    async def get(self, submission_id: UUID) -> Submission | None:
        item = self._store.submissions.get(submission_id)
        return copy.copy(item) if item is not None else None

    async def list_all(self) -> list[Submission]:
        return [copy.copy(s) for s in self._store.submissions.values()]

    async def list_by_student_and_assignment(
        self, student_id: int, assignment_id: UUID
    ) -> list[Submission]:
        return [
            copy.copy(s)
            for s in self._store.submissions.values()
            if s.student_id == student_id and s.assignment_id == assignment_id
        ]

    async def list_by_professor(self, professor_id: int) -> list[Submission]:
        course_ids = {
            c.id for c in self._store.courses.values() if c.professor_id == professor_id
        }
        assignment_ids = {
            a.id for a in self._store.assignments.values() if a.course_id in course_ids
        }
        return [
            copy.copy(s)
            for s in self._store.submissions.values()
            if s.assignment_id in assignment_ids
        ]

    async def save(self, submission: Submission) -> None:
        self._on_write()
        self._store.submissions[submission.id] = copy.copy(submission)


class InMemoryReviewRepository(ReviewRepository):
    def __init__(self, store: InMemoryStore, on_write: Callable[[], None]) -> None:
        self._store = store
        self._on_write = on_write

    async def get_by_submission(self, submission_id: UUID) -> Review | None:
        item = self._store.reviews.get(submission_id)
        return copy.copy(item) if item is not None else None

    async def save(self, review: Review) -> None:
        self._on_write()
        self._store.reviews[review.submission_id] = copy.copy(review)


class InMemoryOutboxRepository(OutboxRepository):
    def __init__(self, store: InMemoryStore, on_write: Callable[[], None]) -> None:
        self._store = store
        self._on_write = on_write

    async def add(self, event: OutboxEvent) -> None:
        self._on_write()
        self._store.outbox[event.id] = event

    async def list_pending(self) -> list[OutboxEvent]:
        return [e for e in self._store.outbox.values() if e.published_at is None]

    async def mark_published(self, event_id: UUID) -> None:
        event = self._store.outbox.get(event_id)
        if event is not None:
            self._on_write()
            event.published_at = datetime.now(UTC)


class InMemoryIdempotencyRepository(IdempotencyRepository):
    def __init__(self, store: InMemoryStore, on_write: Callable[[], None]) -> None:
        self._store = store
        self._on_write = on_write

    async def get(
        self, user_id: int, operation: str, key: UUID
    ) -> IdempotencyRecord | None:
        return self._store.idempotency.get((user_id, operation, key))

    async def save(self, record: IdempotencyRecord) -> None:
        self._on_write()
        key = (record.user_id, record.operation, record.key)
        self._store.idempotency[key] = record


@dataclass
class _StoreSnapshot:
    courses: dict[UUID, Course]
    course_students: dict[UUID, set[int]]
    assignments: dict[UUID, Assignment]
    submissions: dict[UUID, Submission]
    reviews: dict[UUID, Review]
    outbox: dict[UUID, OutboxEvent]
    idempotency: dict[tuple[int, str, UUID], IdempotencyRecord]


class InMemoryUnitOfWork(UnitOfWork):
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store
        self._snapshot: _StoreSnapshot | None = None
        self._committed = False

    @property
    def courses(self) -> CourseRepository:
        return InMemoryCourseRepository(self._store, self._ensure_snapshot)

    @property
    def assignments(self) -> AssignmentRepository:
        return InMemoryAssignmentRepository(self._store, self._ensure_snapshot)

    @property
    def submissions(self) -> SubmissionRepository:
        return InMemorySubmissionRepository(self._store, self._ensure_snapshot)

    @property
    def reviews(self) -> ReviewRepository:
        return InMemoryReviewRepository(self._store, self._ensure_snapshot)

    @property
    def outbox(self) -> OutboxRepository:
        return InMemoryOutboxRepository(self._store, self._ensure_snapshot)

    @property
    def idempotency(self) -> IdempotencyRepository:
        return InMemoryIdempotencyRepository(self._store, self._ensure_snapshot)

    def _ensure_snapshot(self) -> None:
        if self._snapshot is not None:
            return
        self._snapshot = _StoreSnapshot(
            courses=copy.deepcopy(self._store.courses),
            course_students=copy.deepcopy(self._store.course_students),
            assignments=copy.deepcopy(self._store.assignments),
            submissions=copy.deepcopy(self._store.submissions),
            reviews=copy.deepcopy(self._store.reviews),
            outbox=copy.deepcopy(self._store.outbox),
            idempotency=copy.deepcopy(self._store.idempotency),
        )

    async def __aenter__(self) -> "InMemoryUnitOfWork":
        await _lock_for(self._store).acquire()
        self._committed = False
        self._snapshot = None
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is not None or not self._committed:
                await self.rollback()
        finally:
            self._snapshot = None
            _lock_for(self._store).release()

    async def commit(self) -> None:
        self._committed = True

    async def rollback(self) -> None:
        if self._snapshot is None:
            return
        self._store.courses = self._snapshot.courses
        self._store.course_students = self._snapshot.course_students
        self._store.assignments = self._snapshot.assignments
        self._store.submissions = self._snapshot.submissions
        self._store.reviews = self._snapshot.reviews
        self._store.outbox = self._snapshot.outbox
        self._store.idempotency = self._snapshot.idempotency


default_store = InMemoryStore()

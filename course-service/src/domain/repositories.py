from abc import ABC, abstractmethod
from types import TracebackType
from uuid import UUID

from src.domain.entities import (
    Assignment,
    Course,
    IdempotencyRecord,
    OutboxEvent,
    Review,
    Submission,
)


class CourseRepository(ABC):
    @abstractmethod
    async def get(self, course_id: UUID) -> Course | None: ...

    @abstractmethod
    async def list_all(self) -> list[Course]: ...

    @abstractmethod
    async def list_with_assignments(
        self,
    ) -> list[tuple[Course, list[Assignment]]]: ...

    @abstractmethod
    async def save(self, course: Course) -> None: ...

    @abstractmethod
    async def delete(self, course_id: UUID) -> None: ...

    @abstractmethod
    async def get_students(self, course_id: UUID) -> list[int]: ...

    @abstractmethod
    async def add_student(self, course_id: UUID, student_id: int) -> None: ...

    @abstractmethod
    async def remove_student(self, course_id: UUID, student_id: int) -> None: ...


class AssignmentRepository(ABC):
    @abstractmethod
    async def get(self, assignment_id: UUID) -> Assignment | None: ...

    @abstractmethod
    async def list_all(self) -> list[Assignment]: ...

    @abstractmethod
    async def save(self, assignment: Assignment) -> None: ...

    @abstractmethod
    async def delete(self, assignment_id: UUID) -> None: ...


class SubmissionRepository(ABC):
    @abstractmethod
    async def get(self, submission_id: UUID) -> Submission | None: ...

    @abstractmethod
    async def list_all(self) -> list[Submission]: ...

    @abstractmethod
    async def list_by_student_and_assignment(
        self, student_id: int, assignment_id: UUID
    ) -> list[Submission]: ...

    @abstractmethod
    async def list_by_professor(self, professor_id: int) -> list[Submission]: ...

    @abstractmethod
    async def save(self, submission: Submission) -> None: ...


class ReviewRepository(ABC):
    @abstractmethod
    async def get_by_submission(self, submission_id: UUID) -> Review | None: ...
    @abstractmethod
    async def save(self, review: Review) -> None: ...


class OutboxRepository(ABC):
    @abstractmethod
    async def add(self, event: OutboxEvent) -> None: ...

    @abstractmethod
    async def list_pending(self) -> list[OutboxEvent]: ...

    @abstractmethod
    async def mark_published(self, event_id: UUID) -> None: ...


class IdempotencyRepository(ABC):
    @abstractmethod
    async def get(
        self, user_id: int, operation: str, key: UUID
    ) -> IdempotencyRecord | None: ...
    @abstractmethod
    async def save(self, record: IdempotencyRecord) -> None: ...


class UnitOfWork(ABC):
    @property
    @abstractmethod
    def courses(self) -> CourseRepository: ...

    @property
    @abstractmethod
    def assignments(self) -> AssignmentRepository: ...

    @property
    @abstractmethod
    def submissions(self) -> SubmissionRepository: ...

    @property
    @abstractmethod
    def reviews(self) -> ReviewRepository: ...

    @property
    @abstractmethod
    def outbox(self) -> OutboxRepository: ...

    @property
    @abstractmethod
    def idempotency(self) -> IdempotencyRepository: ...

    @abstractmethod
    async def __aenter__(self) -> "UnitOfWork": ...

    @abstractmethod
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None: ...

    @abstractmethod
    async def commit(self) -> None: ...

    @abstractmethod
    async def rollback(self) -> None: ...

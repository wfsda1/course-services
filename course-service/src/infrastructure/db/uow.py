from datetime import UTC, datetime
from types import TracebackType
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.exc import StaleDataError

from src.core.exceptions import ConflictError
from src.domain.entities import (
    Assignment,
    Course,
    IdempotencyRecord,
    OutboxEvent,
    Review,
    Submission,
)
from src.domain.enums import CourseStatus, SubmissionStatus
from src.domain.repositories import (
    AssignmentRepository,
    CourseRepository,
    IdempotencyRepository,
    OutboxRepository,
    ReviewRepository,
    SubmissionRepository,
    UnitOfWork,
)
from src.infrastructure.db.models import (
    AssignmentModel,
    CourseModel,
    CourseStudentModel,
    IdempotencyRecordModel,
    OutboxEventModel,
    ReviewModel,
    SubmissionModel,
)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _to_course(row: CourseModel) -> Course:
    return Course(
        id=row.id,
        title=row.title,
        description=row.description,
        professor_id=row.professor_id,
        status=CourseStatus(row.status),
        created_at=_as_utc(row.created_at),
        updated_at=_as_utc(row.updated_at),
    )


def _to_assignment(row: AssignmentModel) -> Assignment:
    return Assignment(
        id=row.id,
        course_id=row.course_id,
        title=row.title,
        description=row.description,
        max_attempts=row.max_attempts,
        deadline=_as_utc(row.deadline),
        created_at=_as_utc(row.created_at),
        updated_at=_as_utc(row.updated_at),
    )


def _to_submission(row: SubmissionModel) -> Submission:
    return Submission(
        id=row.id,
        assignment_id=row.assignment_id,
        student_id=row.student_id,
        repository_url=row.repository_url,
        status=SubmissionStatus(row.status),
        attempt=row.attempt,
        auto_score=row.auto_score,
        created_at=_as_utc(row.created_at),
        updated_at=_as_utc(row.updated_at),
    )


def _to_review(row: ReviewModel) -> Review:
    return Review(
        id=row.id,
        submission_id=row.submission_id,
        professor_id=row.professor_id,
        score=row.score,
        comment=row.comment,
        created_at=_as_utc(row.created_at),
        updated_at=_as_utc(row.updated_at),
    )


class SqlAlchemyCourseRepository(CourseRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, course_id: UUID) -> Course | None:
        row = await self._session.get(CourseModel, course_id)
        return _to_course(row) if row is not None else None

    async def list_all(self) -> list[Course]:
        result = await self._session.scalars(select(CourseModel))
        return [_to_course(row) for row in result.all()]

    async def list_with_assignments(
        self,
    ) -> list[tuple[Course, list[Assignment]]]:
        stmt = select(CourseModel).options(selectinload(CourseModel.assignments))
        rows = (await self._session.scalars(stmt)).all()
        return [
            (_to_course(row), [_to_assignment(a) for a in row.assignments])
            for row in rows
        ]

    async def save(self, course: Course) -> None:
        row = await self._session.get(CourseModel, course.id)
        if row is None:
            self._session.add(
                CourseModel(
                    id=course.id,
                    title=course.title,
                    description=course.description,
                    professor_id=course.professor_id,
                    status=course.status.value,
                    created_at=course.created_at,
                    updated_at=course.updated_at,
                )
            )
            return
        row.title = course.title
        row.description = course.description
        row.professor_id = course.professor_id
        row.status = course.status.value
        row.updated_at = course.updated_at

    async def delete(self, course_id: UUID) -> None:
        await self._session.execute(
            delete(CourseModel).where(CourseModel.id == course_id)
        )

    async def get_students(self, course_id: UUID) -> list[int]:
        stmt = (
            select(CourseStudentModel.student_id)
            .where(CourseStudentModel.course_id == course_id)
            .order_by(CourseStudentModel.student_id)
        )
        return list((await self._session.scalars(stmt)).all())

    async def add_student(self, course_id: UUID, student_id: int) -> None:
        existing = await self._session.get(CourseStudentModel, (course_id, student_id))
        if existing is None:
            self._session.add(
                CourseStudentModel(course_id=course_id, student_id=student_id)
            )

    async def remove_student(self, course_id: UUID, student_id: int) -> None:
        await self._session.execute(
            delete(CourseStudentModel).where(
                CourseStudentModel.course_id == course_id,
                CourseStudentModel.student_id == student_id,
            )
        )


class SqlAlchemyAssignmentRepository(AssignmentRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, assignment_id: UUID) -> Assignment | None:
        row = await self._session.get(AssignmentModel, assignment_id)
        return _to_assignment(row) if row is not None else None

    async def list_all(self) -> list[Assignment]:
        result = await self._session.scalars(select(AssignmentModel))
        return [_to_assignment(row) for row in result.all()]

    async def save(self, assignment: Assignment) -> None:
        row = await self._session.get(AssignmentModel, assignment.id)
        if row is None:
            self._session.add(
                AssignmentModel(
                    id=assignment.id,
                    course_id=assignment.course_id,
                    title=assignment.title,
                    description=assignment.description,
                    max_attempts=assignment.max_attempts,
                    deadline=assignment.deadline,
                    created_at=assignment.created_at,
                    updated_at=assignment.updated_at,
                )
            )
            return
        row.title = assignment.title
        row.description = assignment.description
        row.max_attempts = assignment.max_attempts
        row.deadline = assignment.deadline
        row.updated_at = assignment.updated_at

    async def delete(self, assignment_id: UUID) -> None:
        await self._session.execute(
            delete(AssignmentModel).where(AssignmentModel.id == assignment_id)
        )


class SqlAlchemySubmissionRepository(SubmissionRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, submission_id: UUID) -> Submission | None:
        row = await self._session.get(SubmissionModel, submission_id)
        return _to_submission(row) if row is not None else None

    async def list_all(self) -> list[Submission]:
        result = await self._session.scalars(select(SubmissionModel))
        return [_to_submission(row) for row in result.all()]

    async def list_by_student_and_assignment(
        self, student_id: int, assignment_id: UUID
    ) -> list[Submission]:
        stmt = select(SubmissionModel).where(
            SubmissionModel.student_id == student_id,
            SubmissionModel.assignment_id == assignment_id,
        )
        result = await self._session.scalars(stmt)
        return [_to_submission(row) for row in result.all()]

    async def list_by_professor(self, professor_id: int) -> list[Submission]:
        stmt = (
            select(SubmissionModel)
            .join(AssignmentModel, SubmissionModel.assignment_id == AssignmentModel.id)
            .join(CourseModel, AssignmentModel.course_id == CourseModel.id)
            .where(CourseModel.professor_id == professor_id)
        )
        result = await self._session.scalars(stmt)
        return [_to_submission(row) for row in result.all()]

    async def save(self, submission: Submission) -> None:
        row = await self._session.get(SubmissionModel, submission.id)
        if row is None:
            self._session.add(
                SubmissionModel(
                    id=submission.id,
                    assignment_id=submission.assignment_id,
                    student_id=submission.student_id,
                    repository_url=submission.repository_url,
                    status=submission.status.value,
                    attempt=submission.attempt,
                    auto_score=submission.auto_score,
                    created_at=submission.created_at,
                    updated_at=submission.updated_at,
                )
            )
            return
        row.status = submission.status.value
        row.auto_score = submission.auto_score
        row.updated_at = submission.updated_at


class SqlAlchemyReviewRepository(ReviewRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_submission(self, submission_id: UUID) -> Review | None:
        stmt = select(ReviewModel).where(ReviewModel.submission_id == submission_id)
        row = await self._session.scalar(stmt)
        return _to_review(row) if row is not None else None

    async def save(self, review: Review) -> None:
        row = await self._session.get(ReviewModel, review.id)
        if row is None:
            self._session.add(
                ReviewModel(
                    id=review.id,
                    submission_id=review.submission_id,
                    professor_id=review.professor_id,
                    score=review.score,
                    comment=review.comment,
                    created_at=review.created_at,
                    updated_at=review.updated_at,
                )
            )
            return
        row.score = review.score
        row.comment = review.comment
        row.updated_at = review.updated_at


class SqlAlchemyOutboxRepository(OutboxRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, event: OutboxEvent) -> None:
        self._session.add(
            OutboxEventModel(
                id=event.id,
                event_type=event.event_type,
                payload=event.payload,
                created_at=event.created_at,
                published_at=event.published_at,
            )
        )

    async def list_pending(self) -> list[OutboxEvent]:
        stmt = select(OutboxEventModel).where(OutboxEventModel.published_at.is_(None))
        rows = (await self._session.scalars(stmt)).all()
        return [
            OutboxEvent(
                id=row.id,
                event_type=row.event_type,
                payload=row.payload,
                created_at=_as_utc(row.created_at),
                published_at=_as_utc(row.published_at) if row.published_at else None,
            )
            for row in rows
        ]

    async def mark_published(self, event_id: UUID) -> None:
        row = await self._session.get(OutboxEventModel, event_id)
        if row is not None:
            row.published_at = datetime.now(UTC)


class SqlAlchemyIdempotencyRepository(IdempotencyRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self, user_id: int, operation: str, key: UUID
    ) -> IdempotencyRecord | None:
        row = await self._session.get(IdempotencyRecordModel, (user_id, operation, key))
        if row is None:
            return None
        return IdempotencyRecord(
            user_id=row.user_id,
            operation=row.operation,
            key=row.key,
            payload_hash=row.payload_hash,
            response_data=row.response_data,
        )

    async def save(self, record: IdempotencyRecord) -> None:
        self._session.add(
            IdempotencyRecordModel(
                user_id=record.user_id,
                operation=record.operation,
                key=record.key,
                payload_hash=record.payload_hash,
                response_data=record.response_data,
            )
        )


class SqlAlchemyUnitOfWork(UnitOfWork):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    def _require_session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("UnitOfWork session is not active")
        return self._session

    @property
    def courses(self) -> CourseRepository:
        return SqlAlchemyCourseRepository(self._require_session())

    @property
    def assignments(self) -> AssignmentRepository:
        return SqlAlchemyAssignmentRepository(self._require_session())

    @property
    def submissions(self) -> SubmissionRepository:
        return SqlAlchemySubmissionRepository(self._require_session())

    @property
    def reviews(self) -> ReviewRepository:
        return SqlAlchemyReviewRepository(self._require_session())

    @property
    def outbox(self) -> OutboxRepository:
        return SqlAlchemyOutboxRepository(self._require_session())

    @property
    def idempotency(self) -> IdempotencyRepository:
        return SqlAlchemyIdempotencyRepository(self._require_session())

    async def __aenter__(self) -> "SqlAlchemyUnitOfWork":
        self._session = self._session_factory()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        try:
            if exc_type is not None:
                await self.rollback()
        finally:
            await self._session.close()
            self._session = None

    async def commit(self) -> None:
        if self._session is None:
            return
        try:
            await self._session.commit()
        except (StaleDataError, IntegrityError) as exc:
            await self._session.rollback()
            raise ConflictError("Database state conflict", code="CONFLICT") from exc

    async def rollback(self) -> None:
        if self._session is not None:
            await self._session.rollback()

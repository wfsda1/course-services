from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from src.domain.enums import CourseStatus, SubmissionStatus, UserRole


@dataclass
class CurrentUser:
    user_id: int
    role: UserRole


@dataclass
class Course:
    id: UUID
    title: str
    description: str | None
    professor_id: int | None
    status: CourseStatus
    created_at: datetime
    updated_at: datetime


@dataclass
class Assignment:  # pylint: disable=too-many-instance-attributes
    id: UUID
    course_id: UUID
    title: str
    description: str
    max_attempts: int
    deadline: datetime
    created_at: datetime
    updated_at: datetime


@dataclass
class Submission:  # pylint: disable=too-many-instance-attributes
    id: UUID
    assignment_id: UUID
    student_id: int
    repository_url: str
    status: SubmissionStatus
    attempt: int
    auto_score: float | None
    created_at: datetime
    updated_at: datetime


@dataclass
class Review:
    id: UUID
    submission_id: UUID
    professor_id: int
    score: int
    comment: str
    created_at: datetime
    updated_at: datetime


@dataclass
class OutboxEvent:
    id: UUID
    event_type: str
    payload: dict[str, object]
    created_at: datetime
    published_at: datetime | None = None


@dataclass
class IdempotencyRecord:
    user_id: int
    operation: str
    key: UUID
    payload_hash: str
    response_data: dict[str, object]

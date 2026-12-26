from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class OutputSchema(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        validate_assignment=True,
        populate_by_name=True,
    )


class ServiceInfoDto(OutputSchema):
    healthy: bool = True


class CourseStatus(str, Enum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    COMPLETED = "COMPLETED"
    ARCHIVED = "ARCHIVED"


class SubmissionStatus(str, Enum):
    SUBMITTED = "SUBMITTED"
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Sort(str, Enum):
    CREATED_AT_DESC = "created_at:desc"
    CREATED_AT_ASC = "created_at:asc"


class UserRole(str, Enum):
    ADMIN = "admin"
    PROFESSOR = "professor"
    STUDENT = "student"


class CurrentUserDto(OutputSchema):
    user_id: int
    role: UserRole


class CourseDto(OutputSchema):
    id: UUID
    title: str
    description: str | None = None
    professor_id: int | None = None
    status: CourseStatus
    created_at: datetime
    updated_at: datetime


class PaginationDto(OutputSchema):
    offset: int
    limit: int
    total: int


class CoursesDto(OutputSchema):
    data: list[CourseDto]
    pagination: PaginationDto


class CourseStudentsDto(OutputSchema):
    course_id: UUID
    students_ids: list[int]


class EnrollmentDto(OutputSchema):
    course_id: UUID
    student_id: int


class ErrorDetailDto(OutputSchema):
    code: str = Field(..., examples=["COURSE_NOT_FOUND"])
    message: str = Field(..., examples=["Курс не существует"])
    status: int = Field(..., examples=[404])
    path: str = Field(..., examples=["/api/v1/courses/"])
    request_id: UUID


class ErrorResponseDto(OutputSchema):
    error: ErrorDetailDto


class AssignmentDto(OutputSchema):
    id: UUID
    course_id: UUID
    title: str
    description: str
    max_attempts: int
    deadline: datetime
    created_at: datetime
    updated_at: datetime


class AssignmentsDto(OutputSchema):
    data: list[AssignmentDto]
    pagination: PaginationDto


class SubmissionDto(OutputSchema):
    id: UUID
    assignment_id: UUID
    student_id: int
    repository_url: str
    status: SubmissionStatus
    attempt: int
    auto_score: float | None = None
    created_at: datetime
    updated_at: datetime


class SubmissionsDto(OutputSchema):
    data: list[SubmissionDto]
    pagination: PaginationDto


class ReviewDto(OutputSchema):
    id: UUID
    submission_id: UUID
    professor_id: int
    score: int
    comment: str
    created_at: datetime
    updated_at: datetime

from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.domain.enums import CourseStatus, SubmissionStatus, UserRole


class OutputSchema(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        validate_assignment=True,
        populate_by_name=True,
    )


class ServiceInfoDto(OutputSchema):
    healthy: bool = True


class Sort(str, Enum):
    CREATED_AT_DESC = "created_at:desc"
    CREATED_AT_ASC = "created_at:asc"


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


class TimestampedDto(OutputSchema):
    id: UUID
    created_at: datetime
    updated_at: datetime


class AssignmentDto(TimestampedDto):
    course_id: UUID
    title: str
    description: str
    deadline: datetime
    max_attempts: int


class AssignmentsDto(OutputSchema):
    data: list[AssignmentDto]
    pagination: PaginationDto


class SubmissionDto(TimestampedDto):
    assignment_id: UUID
    student_id: int
    status: SubmissionStatus
    attempt: int
    repository_url: str
    auto_score: float | None = Field(default=None)


class SubmissionsDto(OutputSchema):
    data: list[SubmissionDto]
    pagination: PaginationDto


class ReviewDto(TimestampedDto):
    submission_id: UUID
    professor_id: int
    score: int
    comment: str

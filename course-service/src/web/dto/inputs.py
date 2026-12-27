from datetime import datetime
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, model_validator

from src.domain.enums import CourseStatus, SubmissionStatus


class InputSchema(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        validate_assignment=True,
        populate_by_name=True,
        extra="forbid",
    )


class CourseCreateDto(InputSchema):
    title: str = Field(min_length=16, max_length=256)
    description: str | None = Field(default=None, min_length=64, max_length=2048)
    professor_id: int | None = None


class CourseUpdateDto(InputSchema):
    title: str | None = Field(default=None, min_length=16, max_length=256)
    description: str | None = Field(default=None, min_length=64, max_length=2048)
    professor_id: int | None = None
    status: CourseStatus | None = None

    @model_validator(mode="after")
    def check_at_least_one_field(self) -> "CourseUpdateDto":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update")
        return self


class AssignmentCreateDto(InputSchema):
    course_id: UUID
    title: str = Field(min_length=4, max_length=256)
    description: str = Field(min_length=16, max_length=4096)
    max_attempts: int = Field(default=3, ge=1, le=10)
    deadline: datetime


class AssignmentUpdateDto(InputSchema):
    title: str | None = Field(default=None, min_length=4, max_length=256)
    description: str | None = Field(default=None, min_length=16, max_length=4096)
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    deadline: datetime | None = None

    @model_validator(mode="after")
    def check_at_least_one_field(self) -> "AssignmentUpdateDto":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update")
        return self


class SubmissionCreateDto(InputSchema):
    assignment_id: UUID
    repository_url: AnyHttpUrl


class ReviewCreateDto(InputSchema):
    score: int = Field(ge=0, le=100)
    comment: str = Field(min_length=1, max_length=2048)


class ReviewUpdateDto(InputSchema):
    score: int | None = Field(default=None, ge=0, le=100)
    comment: str | None = Field(default=None, min_length=1, max_length=2048)

    @model_validator(mode="after")
    def check_at_least_one_field(self) -> "ReviewUpdateDto":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update")
        return self


class CheckerWebhookDto(InputSchema):
    event_id: UUID
    submission_id: UUID
    status: SubmissionStatus
    auto_score: float | None = Field(default=None, ge=0.0, le=100.0)

import asyncio
from dataclasses import dataclass, field
from uuid import UUID

from src.web.dto.outputs import AssignmentDto, CourseDto, ReviewDto, SubmissionDto


@dataclass
class InMemoryStorage:
    courses: dict[UUID, CourseDto] = field(default_factory=dict)
    course_students: dict[UUID, set[int]] = field(default_factory=dict)
    assignments: dict[UUID, AssignmentDto] = field(default_factory=dict)
    submissions: dict[UUID, SubmissionDto] = field(default_factory=dict)
    reviews: dict[UUID, ReviewDto] = field(default_factory=dict)
    idempotency: dict[tuple[int, str, UUID], tuple[str, object]] = field(
        default_factory=dict
    )
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def reset(self) -> None:
        self.courses.clear()
        self.course_students.clear()
        self.assignments.clear()
        self.submissions.clear()
        self.reviews.clear()
        self.idempotency.clear()


storage = InMemoryStorage()

import dataclasses
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import TypeVar, get_args, get_type_hints
from uuid import UUID

from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from src.domain.entities import (
    Assignment,
    Course,
    CurrentUser,
    IdempotencyRecord,
    Review,
    Submission,
)
from src.domain.enums import CourseStatus, UserRole
from src.domain.repositories import UnitOfWork

ItemT = TypeVar("ItemT", Course, Assignment, Submission)
EntityT = TypeVar("EntityT")


def get_service_info() -> dict[str, bool]:
    return {"healthy": True}


def now_utc() -> datetime:
    return datetime.now(UTC)


def payload_hash(payload: object) -> str:
    serialized = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _json_value(value: object) -> object:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    return value


DomainEntity = Course | Assignment | Submission | Review


def entity_to_dict(entity: DomainEntity) -> dict[str, object]:
    return {k: _json_value(v) for k, v in dataclasses.asdict(entity).items()}


def _enum_type(hint: object) -> type[Enum] | None:
    if isinstance(hint, type) and issubclass(hint, Enum):
        return hint
    for arg in get_args(hint):
        if isinstance(arg, type) and issubclass(arg, Enum):
            return arg
    return None


def _restore_entity(entity_cls: type[EntityT], data: dict[str, object]) -> EntityT:
    hints = get_type_hints(entity_cls)
    restored: dict[str, object] = {}
    for key, val in data.items():
        hint = hints.get(key)
        if val is None:
            restored[key] = None
        elif hint is UUID or hint == (UUID | None):
            restored[key] = val if isinstance(val, UUID) else UUID(str(val))
        elif hint is datetime or hint == (datetime | None):
            restored[key] = (
                val if isinstance(val, datetime) else datetime.fromisoformat(str(val))
            )
        elif (enum_cls := _enum_type(hint)) is not None:
            restored[key] = val if isinstance(val, enum_cls) else enum_cls(val)
        else:
            restored[key] = val
    return entity_cls(**restored)


@dataclass(frozen=True, slots=True)
class IdempotencyContext:
    user_id: int
    operation: str
    key: UUID
    req_hash: str


async def get_idempotent(
    uow: UnitOfWork,
    ctx: IdempotencyContext,
    entity_cls: type[EntityT],
) -> EntityT | None:
    record = await uow.idempotency.get(ctx.user_id, ctx.operation, ctx.key)
    if record is None:
        return None
    if record.payload_hash != ctx.req_hash:
        raise ConflictError("Idempotency-Key conflict", code="CONFLICT")
    return _restore_entity(entity_cls, record.response_data)


async def save_idempotent(
    uow: UnitOfWork,
    ctx: IdempotencyContext,
    entity: DomainEntity,
) -> None:
    await uow.idempotency.save(
        IdempotencyRecord(
            user_id=ctx.user_id,
            operation=ctx.operation,
            key=ctx.key,
            payload_hash=ctx.req_hash,
            response_data=entity_to_dict(entity),
        )
    )


async def commit_submission_update(
    uow: UnitOfWork,
    ctx: IdempotencyContext,
    submission: Submission,
) -> Submission:
    await uow.submissions.save(submission)
    await save_idempotent(uow, ctx, submission)
    await uow.commit()
    return submission


@dataclass(frozen=True, slots=True)
class PageQuery:
    offset: int
    limit: int
    sort: str


def serialize_entity(entity: DomainEntity) -> str:
    return json.dumps(entity_to_dict(entity))


def deserialize_entity(entity_cls: type[EntityT], raw: str) -> EntityT:
    data = json.loads(raw)
    return _restore_entity(entity_cls, data)


def serialize_page(items: list[ItemT], total: int) -> str:
    return json.dumps(
        {"items": [entity_to_dict(item) for item in items], "total": total}
    )


def deserialize_page(entity_cls: type[EntityT], raw: str) -> tuple[list[EntityT], int]:
    payload = json.loads(raw)
    items = [_restore_entity(entity_cls, item) for item in payload["items"]]
    return items, int(payload["total"])


def paginate(
    items: list[ItemT], offset: int, limit: int, sort: str
) -> tuple[list[ItemT], int]:
    reverse = sort == "created_at:desc"
    sorted_items = sorted(items, key=lambda x: (x.created_at, x.id), reverse=reverse)
    return sorted_items[offset : offset + limit], len(sorted_items)


async def require_course(uow: UnitOfWork, course_id: UUID) -> Course:
    course = await uow.courses.get(course_id)
    if course is None:
        raise NotFoundError("Course not found", code="COURSE_NOT_FOUND")
    return course


async def require_assignment(uow: UnitOfWork, assignment_id: UUID) -> Assignment:
    assignment = await uow.assignments.get(assignment_id)
    if assignment is None:
        raise NotFoundError("Assignment not found", code="ASSIGNMENT_NOT_FOUND")
    return assignment


async def require_submission(uow: UnitOfWork, submission_id: UUID) -> Submission:
    submission = await uow.submissions.get(submission_id)
    if submission is None:
        raise NotFoundError("Submission not found", code="SUBMISSION_NOT_FOUND")
    return submission


def ensure_course_manage_access(course: Course, user: CurrentUser) -> None:
    if user.role == UserRole.ADMIN:
        return
    if user.role == UserRole.PROFESSOR and course.professor_id == user.user_id:
        return
    raise ForbiddenError("Insufficient permissions for this course", code="FORBIDDEN")


def can_view_course_quick(course: Course, user: CurrentUser) -> bool | None:
    if user.role == UserRole.ADMIN:
        return True
    if user.role == UserRole.PROFESSOR:
        return (
            course.professor_id == user.user_id
            or course.status == CourseStatus.PUBLISHED
        )
    if course.status == CourseStatus.PUBLISHED:
        return True
    return None


async def can_view_course(uow: UnitOfWork, course: Course, user: CurrentUser) -> bool:
    quick = can_view_course_quick(course, user)
    if quick is not None:
        return quick
    students = await uow.courses.get_students(course.id)
    return user.user_id in students

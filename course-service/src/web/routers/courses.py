from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from src.core.services import courses as courses_service
from src.core.services.common import PageQuery
from src.core.services.courses import CourseData, EnrollmentData
from src.web.dependencies import (
    CacheDep,
    CurrentUserDep,
    IdempotencyKeyDep,
    UowDep,
)
from src.web.dto.inputs import CourseCreateDto, CourseUpdateDto
from src.web.dto.outputs import (
    CourseDto,
    CoursesDto,
    CourseStudentsDto,
    EnrollmentDto,
    PaginationDto,
    Sort,
)

courses_router = APIRouter(prefix="/api/v1/courses", tags=["Courses"])


def _page_query(
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    sort: Sort = Sort.CREATED_AT_DESC,
) -> PageQuery:
    return PageQuery(offset=offset, limit=limit, sort=sort.value)


@courses_router.get("", response_model=CoursesDto, status_code=200)
async def list_courses(
    user: CurrentUserDep,
    uow: UowDep,
    cache: CacheDep,
    query: Annotated[PageQuery, Depends(_page_query)],
) -> CoursesDto:
    items, total = await courses_service.list_courses(uow, user, query, cache=cache)
    return CoursesDto(
        data=[CourseDto.model_validate(item) for item in items],
        pagination=PaginationDto(offset=query.offset, limit=query.limit, total=total),
    )


@courses_router.post("", response_model=CourseDto, status_code=201)
async def create_course(
    payload: CourseCreateDto,
    user: CurrentUserDep,
    uow: UowDep,
    idempotency_key: IdempotencyKeyDep,
    cache: CacheDep,
) -> CourseDto:
    course = await courses_service.create_course(
        uow,
        user,
        CourseData(payload.title, payload.description, payload.professor_id),
        idempotency_key,
        cache=cache,
    )
    return CourseDto.model_validate(course)


@courses_router.get("/{course_id}", response_model=CourseDto, status_code=200)
async def get_course(
    course_id: UUID, user: CurrentUserDep, uow: UowDep, cache: CacheDep
) -> CourseDto:
    course = await courses_service.get_course(uow, user, course_id, cache=cache)
    return CourseDto.model_validate(course)


@courses_router.patch("/{course_id}", response_model=CourseDto, status_code=200)
async def patch_course(
    course_id: UUID,
    payload: CourseUpdateDto,
    user: CurrentUserDep,
    uow: UowDep,
    cache: CacheDep,
) -> CourseDto:
    course = await courses_service.patch_course(
        uow,
        user,
        course_id,
        payload.model_dump(exclude_unset=True),
        cache=cache,
    )
    return CourseDto.model_validate(course)


@courses_router.put("/{course_id}", response_model=CourseDto, status_code=200)
async def put_course(
    course_id: UUID,
    payload: CourseCreateDto,
    user: CurrentUserDep,
    uow: UowDep,
    cache: CacheDep,
) -> CourseDto:
    course = await courses_service.put_course(
        uow,
        user,
        course_id,
        CourseData(payload.title, payload.description, payload.professor_id),
        cache=cache,
    )
    return CourseDto.model_validate(course)


@courses_router.delete("/{course_id}", status_code=204)
async def delete_course(
    course_id: UUID, user: CurrentUserDep, uow: UowDep, cache: CacheDep
) -> None:
    await courses_service.delete_course(uow, user, course_id, cache=cache)


@courses_router.get("/{course_id}/students", response_model=CourseStudentsDto)
async def get_course_students(
    course_id: UUID, user: CurrentUserDep, uow: UowDep
) -> CourseStudentsDto:
    students = await courses_service.get_course_students(uow, user, course_id)
    return CourseStudentsDto(course_id=course_id, students_ids=students)


def _enrollment_path(course_id: UUID, student_id: int) -> EnrollmentData:
    return EnrollmentData(course_id=course_id, student_id=student_id)


@courses_router.post(
    "/{course_id}/students/{student_id}",
    response_model=EnrollmentDto,
    status_code=201,
)
async def enroll_student(
    enrollment: Annotated[EnrollmentData, Depends(_enrollment_path)],
    user: CurrentUserDep,
    uow: UowDep,
    idempotency_key: IdempotencyKeyDep,
    cache: CacheDep,
) -> EnrollmentDto:
    await courses_service.enroll_student(
        uow, user, enrollment, idempotency_key, cache=cache
    )
    return EnrollmentDto(
        course_id=enrollment.course_id, student_id=enrollment.student_id
    )


@courses_router.delete("/{course_id}/students/{student_id}", status_code=204)
async def remove_student(
    course_id: UUID,
    student_id: int,
    user: CurrentUserDep,
    uow: UowDep,
    cache: CacheDep,
) -> None:
    await courses_service.remove_student(uow, user, course_id, student_id, cache=cache)

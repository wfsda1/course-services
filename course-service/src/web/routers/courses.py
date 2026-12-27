from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from src.core.services import courses as courses_service
from src.core.services.courses import CourseData
from src.web.dependencies import CurrentUserDep, IdempotencyKeyDep, UowDep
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


@courses_router.get("", response_model=CoursesDto, status_code=200)
async def list_courses(
    user: CurrentUserDep,
    uow: UowDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    sort: Sort = Sort.CREATED_AT_DESC,
) -> CoursesDto:
    items, total = await courses_service.list_courses(
        uow, user, offset, limit, sort.value
    )
    return CoursesDto(
        data=[CourseDto.model_validate(item) for item in items],
        pagination=PaginationDto(offset=offset, limit=limit, total=total),
    )


@courses_router.post("", response_model=CourseDto, status_code=201)
async def create_course(
    payload: CourseCreateDto,
    user: CurrentUserDep,
    uow: UowDep,
    idempotency_key: IdempotencyKeyDep,
) -> CourseDto:
    course = await courses_service.create_course(
        uow,
        user,
        CourseData(payload.title, payload.description, payload.professor_id),
        idempotency_key,
    )
    return CourseDto.model_validate(course)


@courses_router.get("/{course_id}", response_model=CourseDto, status_code=200)
async def get_course(course_id: UUID, user: CurrentUserDep, uow: UowDep) -> CourseDto:
    course = await courses_service.get_course(uow, user, course_id)
    return CourseDto.model_validate(course)


@courses_router.patch("/{course_id}", response_model=CourseDto, status_code=200)
async def patch_course(
    course_id: UUID,
    payload: CourseUpdateDto,
    user: CurrentUserDep,
    uow: UowDep,
) -> CourseDto:
    course = await courses_service.patch_course(
        uow, user, course_id, payload.model_dump(exclude_unset=True)
    )
    return CourseDto.model_validate(course)


@courses_router.put("/{course_id}", response_model=CourseDto, status_code=200)
async def put_course(
    course_id: UUID,
    payload: CourseCreateDto,
    user: CurrentUserDep,
    uow: UowDep,
) -> CourseDto:
    course = await courses_service.put_course(
        uow,
        user,
        course_id,
        CourseData(payload.title, payload.description, payload.professor_id),
    )
    return CourseDto.model_validate(course)


@courses_router.delete("/{course_id}", status_code=204)
async def delete_course(course_id: UUID, user: CurrentUserDep, uow: UowDep) -> None:
    await courses_service.delete_course(uow, user, course_id)


@courses_router.get("/{course_id}/students", response_model=CourseStudentsDto)
async def get_course_students(
    course_id: UUID, user: CurrentUserDep, uow: UowDep
) -> CourseStudentsDto:
    students = await courses_service.get_course_students(uow, user, course_id)
    return CourseStudentsDto(course_id=course_id, students_ids=students)


@courses_router.post(
    "/{course_id}/students/{student_id}",
    response_model=EnrollmentDto,
    status_code=201,
)
async def enroll_student(
    course_id: UUID,
    student_id: int,
    user: CurrentUserDep,
    uow: UowDep,
    idempotency_key: IdempotencyKeyDep,
) -> EnrollmentDto:
    await courses_service.enroll_student(
        uow, user, course_id, student_id, idempotency_key
    )
    return EnrollmentDto(course_id=course_id, student_id=student_id)


@courses_router.delete("/{course_id}/students/{student_id}", status_code=204)
async def remove_student(
    course_id: UUID, student_id: int, user: CurrentUserDep, uow: UowDep
) -> None:
    await courses_service.remove_student(uow, user, course_id, student_id)

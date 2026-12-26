from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from src.core.services import courses as courses_service
from src.web.dependencies import CurrentUserDep, IdempotencyKeyDep
from src.web.dto.inputs import CourseCreateDto, CourseUpdateDto
from src.web.dto.outputs import (
    CourseDto,
    CoursesDto,
    CourseStudentsDto,
    EnrollmentDto,
    Sort,
)

courses_router = APIRouter(prefix="/api/v1/courses", tags=["Courses"])


@courses_router.get("", response_model=CoursesDto, status_code=200)
async def list_courses(
    user: CurrentUserDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    sort: Sort = Sort.CREATED_AT_DESC,
) -> CoursesDto:
    return await courses_service.list_courses(user, offset, limit, sort.value)


@courses_router.post("", response_model=CourseDto, status_code=201)
async def create_course(
    payload: CourseCreateDto,
    user: CurrentUserDep,
    idempotency_key: IdempotencyKeyDep,
) -> CourseDto:
    return await courses_service.create_course(user, payload, idempotency_key)


@courses_router.get("/{course_id}", response_model=CourseDto, status_code=200)
async def get_course(course_id: UUID, user: CurrentUserDep) -> CourseDto:
    return await courses_service.get_course(user, course_id)


@courses_router.patch("/{course_id}", response_model=CourseDto, status_code=200)
async def patch_course(
    course_id: UUID,
    payload: CourseUpdateDto,
    user: CurrentUserDep,
) -> CourseDto:
    return await courses_service.patch_course(user, course_id, payload)


@courses_router.put("/{course_id}", response_model=CourseDto, status_code=200)
async def put_course(
    course_id: UUID,
    payload: CourseCreateDto,
    user: CurrentUserDep,
) -> CourseDto:
    return await courses_service.put_course(user, course_id, payload)


@courses_router.delete("/{course_id}", status_code=204)
async def delete_course(course_id: UUID, user: CurrentUserDep) -> None:
    await courses_service.delete_course(user, course_id)


@courses_router.get("/{course_id}/students", response_model=CourseStudentsDto)
async def get_course_students(
    course_id: UUID, user: CurrentUserDep
) -> CourseStudentsDto:
    return await courses_service.get_course_students(user, course_id)


@courses_router.post(
    "/{course_id}/students/{student_id}",
    response_model=EnrollmentDto,
    status_code=201,
)
async def enroll_student(
    course_id: UUID,
    student_id: int,
    user: CurrentUserDep,
    idempotency_key: IdempotencyKeyDep,
) -> EnrollmentDto:
    return await courses_service.enroll_student(
        user, course_id, student_id, idempotency_key
    )


@courses_router.delete("/{course_id}/students/{student_id}", status_code=204)
async def remove_student(
    course_id: UUID, student_id: int, user: CurrentUserDep
) -> None:
    await courses_service.remove_student(user, course_id, student_id)

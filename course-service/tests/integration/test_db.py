from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import event, inspect, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.core.checker import ExternalCodeChecker
from src.core.config import Settings
from src.core.exceptions import ConflictError
from src.core.services import assignments, courses, reviews, submissions
from src.core.services.assignments import AssignmentData, AssignmentQuery
from src.core.services.courses import CourseData, EnrollmentData
from src.core.services.reviews import ReviewData
from src.core.services.submissions import SubmissionData
from src.domain.entities import CurrentUser, IdempotencyRecord
from src.domain.enums import CourseStatus, UserRole
from src.infrastructure.cache.memory import InMemoryCacheAdapter, NoOpCacheAdapter
from src.infrastructure.db.base import Base
from src.infrastructure.db.models import CourseModel
from src.infrastructure.db.session import create_engine, create_session_factory
from src.infrastructure.db.uow import SqlAlchemyUnitOfWork
from src.web.app import create_app
from src.web.dependencies import get_uow
from src.web.routers import all_routers
from tests.conftest import ADMIN_TOKEN


async def _init_db(
    tmp_path: Path, name: str = "test.db"
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    db_path = tmp_path / name
    engine = create_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, create_session_factory(engine)


async def test_sqlalchemy_uow_crud_rollback_and_outbox(tmp_path: Path) -> None:
    engine, session_factory = await _init_db(tmp_path)
    try:
        uow = SqlAlchemyUnitOfWork(session_factory)
        admin = CurrentUser(user_id=0, role=UserRole.ADMIN)
        prof = CurrentUser(user_id=1, role=UserRole.PROFESSOR)
        student = CurrentUser(user_id=10, role=UserRole.STUDENT)

        course = await courses.create_course(
            uow, admin, CourseData("Databases Course", "SQLAlchemy 2", 1), uuid4()
        )
        with pytest.raises(ValueError):
            async with uow:
                loaded = await uow.courses.get(course.id)
                assert loaded is not None
                loaded.title = "Rolled Back Title"
                await uow.courses.save(loaded)
                raise ValueError("rollback")

        async with uow:
            persisted = await uow.courses.get(course.id)
            assert persisted is not None
            assert persisted.title == "Databases Course"

        await courses.patch_course(
            uow, prof, course.id, {"status": CourseStatus.PUBLISHED}
        )
        await courses.enroll_student(uow, admin, EnrollmentData(course.id, 10), uuid4())

        assignment = await assignments.create_assignment(
            uow,
            prof,
            AssignmentData(
                course.id,
                "Homework 2",
                datetime(2026, 12, 31, tzinfo=UTC),
                3,
                "Indexes and transactions",
            ),
            uuid4(),
        )
        checker = ExternalCodeChecker(max_concurrency=1, timeout_seconds=1.0, delay=0.0)
        sub = await submissions.create_submission(
            uow,
            student,
            SubmissionData(assignment.id, "https://github.com/wfsda1/course-services"),
            uuid4(),
            checker=checker,
        )
        await reviews.create_review(
            uow, prof, ReviewData(sub.id, 100, "Great"), uuid4()
        )

        async with uow:
            pending = await uow.outbox.list_pending()
            assert len(pending) == 2

        await courses.delete_course(uow, admin, course.id)
        async with uow:
            assert await uow.courses.get(course.id) is None
            assert await uow.courses.get_students(course.id) == []
            assert await uow.assignments.get(assignment.id) is None
            assert await uow.submissions.get(sub.id) is None
            assert await uow.reviews.get_by_submission(sub.id) is None
    finally:
        await engine.dispose()


async def test_optimistic_locking_and_integrity_error_map_to_conflict(
    tmp_path: Path,
) -> None:
    engine, session_factory = await _init_db(tmp_path)
    try:
        uow1 = SqlAlchemyUnitOfWork(session_factory)
        uow2 = SqlAlchemyUnitOfWork(session_factory)
        admin = CurrentUser(user_id=0, role=UserRole.ADMIN)
        course = await courses.create_course(
            uow1, admin, CourseData("Concurrent Course", None, 1), uuid4()
        )

        async with uow1:
            loaded1 = await uow1.courses.get(course.id)
            assert loaded1 is not None
            loaded1.title = "Stale Update"
            await uow1.courses.save(loaded1)

            async with uow2:
                loaded2 = await uow2.courses.get(course.id)
                assert loaded2 is not None
                loaded2.title = "Updated First"
                await uow2.courses.save(loaded2)
                await uow2.commit()

            with pytest.raises(ConflictError):
                await uow1.commit()

        dup_key = uuid4()
        record = IdempotencyRecord(
            user_id=1,
            operation="POST:/api/v1/courses",
            key=dup_key,
            payload_hash="abc",
            response_data={},
        )
        async with uow1:
            await uow1.idempotency.save(record)
            await uow1.commit()

        with pytest.raises(ConflictError):
            async with uow2:
                await uow2.idempotency.save(record)
                await uow2.commit()
    finally:
        await engine.dispose()


async def test_courses_with_assignments_avoids_n_plus_one(tmp_path: Path) -> None:
    engine, session_factory = await _init_db(tmp_path)
    try:
        uow = SqlAlchemyUnitOfWork(session_factory)
        admin = CurrentUser(user_id=0, role=UserRole.ADMIN)
        prof = CurrentUser(user_id=1, role=UserRole.PROFESSOR)

        for idx in range(3):
            course = await courses.create_course(
                uow, admin, CourseData(f"Course {idx}", None, 1), uuid4()
            )
            for a_idx in range(2):
                await assignments.create_assignment(
                    uow,
                    prof,
                    AssignmentData(
                        course.id,
                        f"Assignment {idx}-{a_idx}",
                        datetime(2026, 12, 31, tzinfo=UTC),
                        3,
                        "Task",
                    ),
                    uuid4(),
                )

        executed_sql: list[str] = []

        def _count_sql(
            _conn, _cursor, statement: str, _params, _context, _executemany
        ) -> None:
            if statement.lstrip().upper().startswith("SELECT"):
                executed_sql.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", _count_sql)
        try:
            async with session_factory() as session:
                course_rows = (await session.scalars(select(CourseModel))).all()
                for row in course_rows:
                    assert "assignments" in inspect(row).unloaded
                    loaded = await row.awaitable_attrs.assignments
                    assert len(loaded) == 2

            assert len(executed_sql) == 4

            executed_sql.clear()
            items, total = await assignments.list_assignments(
                uow, admin, AssignmentQuery(offset=0, limit=20, sort="created_at:desc")
            )
            assert total == 6
            assert len(items) == 6
            assert len(executed_sql) == 2
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _count_sql)
    finally:
        await engine.dispose()


async def test_api_with_sqlalchemy_uow(tmp_path: Path, settings: Settings) -> None:
    engine, session_factory = await _init_db(tmp_path, "api.db")
    try:
        app = create_app(settings, all_routers)
        app.dependency_overrides[get_uow] = lambda: SqlAlchemyUnitOfWork(
            session_factory
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            headers = {
                "Authorization": f"Bearer {ADMIN_TOKEN}",
                "Idempotency-Key": str(uuid4()),
            }
            create_resp = await client.post(
                "/api/v1/courses",
                json={
                    "title": "SQLAlchemy Database API Course",
                    "description": "A" * 64,
                    "professor_id": 1,
                },
                headers=headers,
            )
            assert create_resp.status_code == 201
            course_id = create_resp.json()["id"]

            get_resp = await client.get(
                f"/api/v1/courses/{course_id}",
                headers={"Authorization": f"Bearer {ADMIN_TOKEN}"},
            )
            assert get_resp.status_code == 200
            assert get_resp.json()["title"] == "SQLAlchemy Database API Course"
    finally:
        await engine.dispose()


async def test_cache_aside_enabled_vs_disabled_sql_queries(tmp_path: Path) -> None:
    engine, session_factory = await _init_db(tmp_path, "cache_compare.db")
    uow = SqlAlchemyUnitOfWork(session_factory)
    admin = CurrentUser(user_id=3, role=UserRole.ADMIN)

    try:
        course = await courses.create_course(
            uow, admin, CourseData("Operating Systems", None, 5), uuid4()
        )
        selects: list[str] = []

        def _count_selects(
            _conn, _cursor, statement: str, _params, _context, _executemany
        ) -> None:
            if statement.lstrip().upper().startswith("SELECT"):
                selects.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", _count_selects)
        try:
            noop_cache = NoOpCacheAdapter()
            for _ in range(5):
                loaded = await courses.get_course(uow, admin, course.id, noop_cache)
                assert loaded.title == "Operating Systems"
            assert len(selects) == 5

            selects.clear()
            cache = InMemoryCacheAdapter()
            for _ in range(5):
                loaded = await courses.get_course(uow, admin, course.id, cache)
                assert loaded.title == "Operating Systems"
            assert len(selects) == 1
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _count_selects)
    finally:
        await engine.dispose()

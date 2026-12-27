import asyncio
import base64
import json
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.checker import ExternalCodeChecker, get_code_checker
from src.core.config import get_settings
from src.infrastructure.cache.memory import InMemoryRateLimiter
from tests.conftest import ADMIN_TOKEN, PROFESSOR_TOKEN, STUDENT_TOKEN


def _auth(token: str, idempotency_key: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def _make_jwt(payload: dict[str, object]) -> str:
    header = (
        base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    )
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{header}.{body}.sig"


def _create_published_course(client: TestClient) -> str:
    res = client.post(
        "/api/v1/courses",
        json={
            "title": "Backend Python FastAPI Course",
            "description": "A" * 64,
            "professor_id": 1,
        },
        headers=_auth(ADMIN_TOKEN, str(uuid4())),
    )
    assert res.status_code == 201
    course_id = str(res.json()["id"])

    patch_res = client.patch(
        f"/api/v1/courses/{course_id}",
        json={"status": "PUBLISHED"},
        headers=_auth(PROFESSOR_TOKEN),
    )
    assert patch_res.status_code == 200
    return course_id


def _create_assignment(client: TestClient, course_id: str) -> str:
    res = client.post(
        "/api/v1/assignments",
        json={
            "course_id": course_id,
            "title": "Lab 3 Async FastAPI",
            "description": "Implement async FastAPI endpoints",
            "max_attempts": 3,
            "deadline": "2026-12-31T23:59:59Z",
        },
        headers=_auth(PROFESSOR_TOKEN, str(uuid4())),
    )
    assert res.status_code == 201
    return str(res.json()["id"])


def test_auth_errors(app_client: TestClient) -> None:
    assert app_client.get("/api/v1/courses").json()["error"]["code"] == "TOKEN_MISSING"

    bad = app_client.get(
        "/api/v1/courses", headers={"Authorization": "Bearer bad.token"}
    )
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "TOKEN_INVALID"

    no_exp = _make_jwt({"sub": "10", "role": "student"})
    res_no_exp = app_client.get("/api/v1/courses", headers=_auth(no_exp))
    assert res_no_exp.status_code == 401
    assert res_no_exp.json()["error"]["code"] == "TOKEN_INVALID"

    expired = _make_jwt({"sub": "10", "role": "student", "exp": 1000})
    res_expired = app_client.get("/api/v1/courses", headers=_auth(expired))
    assert res_expired.status_code == 401
    assert res_expired.json()["error"]["code"] == "TOKEN_EXPIRED"


def test_request_id_correlation(app_client: TestClient) -> None:
    req_id = str(uuid4())
    res = app_client.get("/service", headers={"X-Request-ID": req_id})
    assert res.status_code == 200
    assert res.headers["X-Request-ID"] == req_id


def test_courses_crud_and_permissions(app_client: TestClient) -> None:
    payload = {"title": "Backend Python FastAPI Course", "professor_id": 1}
    forbidden = app_client.post(
        "/api/v1/courses", json=payload, headers=_auth(STUDENT_TOKEN, str(uuid4()))
    )
    assert forbidden.status_code == 403

    course_id = _create_published_course(app_client)

    get_res = app_client.get(
        f"/api/v1/courses/{course_id}", headers=_auth(STUDENT_TOKEN)
    )
    assert get_res.status_code == 200
    assert get_res.json()["id"] == course_id

    put_res = app_client.put(
        f"/api/v1/courses/{course_id}",
        json={"title": "Updated Course Title Name", "professor_id": 1},
        headers=_auth(ADMIN_TOKEN),
    )
    assert put_res.status_code == 200
    assert put_res.json()["title"] == "Updated Course Title Name"

    list_res = app_client.get("/api/v1/courses", headers=_auth(ADMIN_TOKEN))
    assert list_res.status_code == 200
    assert list_res.json()["pagination"]["total"] == 1

    assert (
        app_client.delete(
            f"/api/v1/courses/{course_id}", headers=_auth(ADMIN_TOKEN)
        ).status_code
        == 204
    )
    assert (
        app_client.get(
            f"/api/v1/courses/{course_id}", headers=_auth(ADMIN_TOKEN)
        ).status_code
        == 404
    )


def test_course_students_enrollment(app_client: TestClient) -> None:
    course_id = _create_published_course(app_client)

    enroll = app_client.post(
        f"/api/v1/courses/{course_id}/students/10",
        headers=_auth(ADMIN_TOKEN, str(uuid4())),
    )
    assert enroll.status_code == 201

    students = app_client.get(
        f"/api/v1/courses/{course_id}/students", headers=_auth(PROFESSOR_TOKEN)
    )
    assert students.status_code == 200
    assert students.json()["students_ids"] == [10]

    remove = app_client.delete(
        f"/api/v1/courses/{course_id}/students/10", headers=_auth(ADMIN_TOKEN)
    )
    assert remove.status_code == 204
    assert (
        app_client.get(
            f"/api/v1/courses/{course_id}/students", headers=_auth(PROFESSOR_TOKEN)
        ).json()["students_ids"]
        == []
    )


def test_assignments_crud(app_client: TestClient) -> None:
    course_id = _create_published_course(app_client)
    assignment_id = _create_assignment(app_client, course_id)

    get_one = app_client.get(
        f"/api/v1/assignments/{assignment_id}", headers=_auth(STUDENT_TOKEN)
    )
    assert get_one.status_code == 200
    assert get_one.json()["id"] == assignment_id

    get_list = app_client.get(
        f"/api/v1/assignments?course_id={course_id}", headers=_auth(STUDENT_TOKEN)
    )
    assert get_list.status_code == 200
    assert get_list.json()["pagination"]["total"] == 1

    patched = app_client.patch(
        f"/api/v1/assignments/{assignment_id}",
        json={"title": "Lab 3 Updated"},
        headers=_auth(PROFESSOR_TOKEN),
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "Lab 3 Updated"

    assert (
        app_client.delete(
            f"/api/v1/assignments/{assignment_id}", headers=_auth(PROFESSOR_TOKEN)
        ).status_code
        == 204
    )


def test_submissions_attempts_and_idempotency(app_client: TestClient) -> None:
    course_id = _create_published_course(app_client)
    assignment_id = _create_assignment(app_client, course_id)
    app_client.post(
        f"/api/v1/courses/{course_id}/students/10",
        headers=_auth(ADMIN_TOKEN, str(uuid4())),
    )

    body = {
        "assignment_id": assignment_id,
        "repository_url": "https://github.com/wfsda1/course-services",
    }
    key1 = str(uuid4())
    first = app_client.post(
        "/api/v1/submissions", json=body, headers=_auth(STUDENT_TOKEN, key1)
    )
    assert first.status_code == 201
    sub_id = first.json()["id"]

    dup = app_client.post(
        "/api/v1/submissions", json=body, headers=_auth(STUDENT_TOKEN, key1)
    )
    assert dup.status_code == 201
    assert dup.json()["id"] == sub_id

    conflict = app_client.post(
        "/api/v1/submissions",
        json={**body, "repository_url": "https://github.com/wfsda1/other"},
        headers=_auth(STUDENT_TOKEN, key1),
    )
    assert conflict.status_code == 409

    for attempt in (2, 3):
        res = app_client.post(
            "/api/v1/submissions", json=body, headers=_auth(STUDENT_TOKEN, str(uuid4()))
        )
        assert res.status_code == 201
        assert res.json()["attempt"] == attempt

    over_limit = app_client.post(
        "/api/v1/submissions", json=body, headers=_auth(STUDENT_TOKEN, str(uuid4()))
    )
    assert over_limit.status_code == 409
    assert over_limit.json()["error"]["code"] == "ATTEMPTS_LIMIT_EXCEEDED"

    get_sub = app_client.get(
        f"/api/v1/submissions/{sub_id}", headers=_auth(STUDENT_TOKEN)
    )
    assert get_sub.status_code == 200
    assert get_sub.json()["id"] == sub_id


def test_list_submissions_by_roles(app_client: TestClient) -> None:
    course_id = _create_published_course(app_client)
    assignment_id = _create_assignment(app_client, course_id)
    app_client.post(
        f"/api/v1/courses/{course_id}/students/10",
        headers=_auth(ADMIN_TOKEN, str(uuid4())),
    )
    sub = app_client.post(
        "/api/v1/submissions",
        json={
            "assignment_id": assignment_id,
            "repository_url": "https://github.com/wfsda1/course-services",
        },
        headers=_auth(STUDENT_TOKEN, str(uuid4())),
    )
    assert sub.status_code == 201

    other_student = _make_jwt({"sub": "20", "role": "student", "exp": 1893456000})
    other_prof = _make_jwt({"sub": "2", "role": "professor", "exp": 1893456000})

    assert (
        app_client.get("/api/v1/submissions", headers=_auth(ADMIN_TOKEN)).json()[
            "pagination"
        ]["total"]
        == 1
    )
    assert (
        app_client.get("/api/v1/submissions", headers=_auth(PROFESSOR_TOKEN)).json()[
            "pagination"
        ]["total"]
        == 1
    )
    assert (
        app_client.get("/api/v1/submissions", headers=_auth(other_prof)).json()[
            "pagination"
        ]["total"]
        == 0
    )
    assert (
        app_client.get("/api/v1/submissions", headers=_auth(STUDENT_TOKEN)).json()[
            "pagination"
        ]["total"]
        == 1
    )
    assert (
        app_client.get("/api/v1/submissions", headers=_auth(other_student)).json()[
            "pagination"
        ]["total"]
        == 0
    )


def test_reviews_and_validation_errors(app_client: TestClient) -> None:
    course_id = _create_published_course(app_client)
    assignment_id = _create_assignment(app_client, course_id)
    app_client.post(
        f"/api/v1/courses/{course_id}/students/10",
        headers=_auth(ADMIN_TOKEN, str(uuid4())),
    )
    sub_res = app_client.post(
        "/api/v1/submissions",
        json={
            "assignment_id": assignment_id,
            "repository_url": "https://github.com/wfsda1/course-services",
        },
        headers=_auth(STUDENT_TOKEN, str(uuid4())),
    )
    sub_id = sub_res.json()["id"]

    empty_patch = app_client.patch(
        f"/api/v1/courses/{course_id}", json={}, headers=_auth(PROFESSOR_TOKEN)
    )
    assert empty_patch.status_code == 422

    rev = app_client.post(
        f"/api/v1/submissions/{sub_id}/review",
        json={"score": 90, "comment": "Good work"},
        headers=_auth(PROFESSOR_TOKEN, str(uuid4())),
    )
    assert rev.status_code == 201

    patched = app_client.patch(
        f"/api/v1/submissions/{sub_id}/review",
        json={"score": 95},
        headers=_auth(PROFESSOR_TOKEN),
    )
    assert patched.status_code == 200
    assert patched.json()["score"] == 95

    student_get = app_client.get(
        f"/api/v1/submissions/{sub_id}/review", headers=_auth(STUDENT_TOKEN)
    )
    assert student_get.status_code == 200
    assert student_get.json()["score"] == 95

    missing = app_client.get(
        f"/api/v1/submissions/{uuid4()}/review", headers=_auth(ADMIN_TOKEN)
    )
    assert missing.status_code == 404


async def test_checker_semaphore_limits_in_flight() -> None:
    checker = get_code_checker()
    assert checker is get_code_checker()

    in_flight = 0
    max_in_flight = 0
    original_sleep = asyncio.sleep

    async def tracked_sleep(delay: float) -> None:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await original_sleep(delay)
        finally:
            in_flight -= 1

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(asyncio, "sleep", tracked_sleep)
        await asyncio.gather(
            *(checker.evaluate(f"https://example.com/{i}") for i in range(5))
        )

    assert max_in_flight <= get_settings().checker.max_concurrency


async def test_submission_timeout_returns_504(app: FastAPI) -> None:
    setup_client = TestClient(app)
    course_id = _create_published_course(setup_client)
    assignment_id = _create_assignment(setup_client, course_id)
    setup_client.post(
        f"/api/v1/courses/{course_id}/students/10",
        headers=_auth(ADMIN_TOKEN, str(uuid4())),
    )

    slow_checker = ExternalCodeChecker(
        max_concurrency=1, timeout_seconds=0.01, delay=0.1
    )
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "src.core.services.submissions.get_code_checker", lambda: slow_checker
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            res = await client.post(
                "/api/v1/submissions",
                json={
                    "assignment_id": assignment_id,
                    "repository_url": "https://github.com/wfsda1/course-services",
                },
                headers=_auth(STUDENT_TOKEN, str(uuid4())),
            )
            assert res.status_code == 504
            assert res.json()["error"]["code"] == "CHECKER_TIMEOUT"


def test_rate_limiting_middleware_returns_429_and_exempts_healthcheck(
    app: FastAPI,
) -> None:
    app.state.rate_limiter = InMemoryRateLimiter(limit=2, window_seconds=60)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {ADMIN_TOKEN}"}

    r1 = client.get("/api/v1/courses", headers=headers)
    assert r1.status_code == 200
    assert r1.headers["X-RateLimit-Limit"] == "2"
    assert r1.headers["X-RateLimit-Remaining"] == "1"

    r2 = client.get("/api/v1/courses", headers=headers)
    assert r2.status_code == 200
    assert r2.headers["X-RateLimit-Remaining"] == "0"

    r3 = client.get("/api/v1/courses", headers=headers)
    assert r3.status_code == 429
    assert r3.headers["content-type"].startswith("application/problem+json")
    assert r3.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(r3.headers["Retry-After"]) >= 1

    health = client.get("/service")
    assert health.status_code == 200

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.core.config import WebhookSettings, get_settings
from src.core.services import assignments, courses, submissions
from src.core.services.assignments import AssignmentData
from src.core.services.courses import CourseData, EnrollmentData
from src.core.services.submissions import SubmissionData
from src.domain.entities import CurrentUser
from src.domain.enums import CourseStatus, UserRole
from src.infrastructure.http.checker_client import HttpCodeCheckerClient
from src.infrastructure.http.resilience import CircuitBreaker
from src.infrastructure.http.resilient_client import (
    HttpClientConfig,
    ResilientHttpClient,
)
from src.infrastructure.in_memory import InMemoryUnitOfWork, default_store


def _sign_webhook(body: bytes, timestamp: str, secret: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode() + body,
        hashlib.sha256,
    ).hexdigest()
    return f"sha256={digest}"


def _post_webhook(
    client: TestClient,
    payload: dict[str, object],
    *,
    timestamp: str | None = None,
    signature: str | None = None,
) -> httpx.Response:
    secret = get_settings().webhook.secret
    ts = timestamp if timestamp is not None else str(int(time.time()))
    raw_body = json.dumps(payload).encode("utf-8")
    sig = signature if signature is not None else _sign_webhook(raw_body, ts, secret)
    return client.post(
        "/api/v1/webhooks/checker",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Timestamp": ts,
            "X-Signature": sig,
        },
    )


async def _seed_pending_submission() -> UUID:
    async def checker_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "pending", "score": None})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(checker_handler)
    ) as raw_client:
        checker = HttpCodeCheckerClient(
            ResilientHttpClient(
                raw_client,
                HttpClientConfig(base_url="http://coordinator"),
                CircuitBreaker(),
            )
        )
        uow = InMemoryUnitOfWork(default_store)
        admin = CurrentUser(user_id=7, role=UserRole.ADMIN)
        prof = CurrentUser(user_id=14, role=UserRole.PROFESSOR)
        student = CurrentUser(user_id=42, role=UserRole.STUDENT)

        course = await courses.create_course(
            uow, admin, CourseData("Python Programming Course", None, 14), uuid4()
        )
        await courses.patch_course(
            uow, prof, course.id, {"status": CourseStatus.PUBLISHED}
        )
        await courses.enroll_student(uow, admin, EnrollmentData(course.id, 42), uuid4())
        assignment = await assignments.create_assignment(
            uow,
            prof,
            AssignmentData(
                course.id,
                "Task 1",
                datetime(2026, 12, 31, tzinfo=UTC),
                3,
                "Check repository submission",
            ),
            uuid4(),
        )
        sub = await submissions.create_submission(
            uow,
            student,
            SubmissionData(assignment.id, "https://github.com/wfsda1/course-services"),
            uuid4(),
            checker=checker,
        )
        return sub.id


def test_webhook_settings_requires_non_empty_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("WEBHOOK__SECRET", raising=False)
    with pytest.raises(ValidationError):
        WebhookSettings()
    with pytest.raises(ValidationError):
        WebhookSettings(secret="")


async def test_webhook_rejects_invalid_timestamp_and_signature(
    app_client: TestClient,
) -> None:
    sub_id = await _seed_pending_submission()
    payload: dict[str, object] = {
        "event_id": str(uuid4()),
        "submission_id": str(sub_id),
        "status": "COMPLETED",
        "auto_score": 88.5,
    }

    bad_ts = _post_webhook(app_client, payload, timestamp="abc", signature="sha256=00")
    assert bad_ts.status_code == 401
    assert bad_ts.json()["error"]["code"] == "WEBHOOK_TIMESTAMP_INVALID"

    expired = _post_webhook(app_client, payload, timestamp=str(int(time.time()) - 1000))
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "WEBHOOK_TIMESTAMP_EXPIRED"

    bad_sig = _post_webhook(app_client, payload, signature="sha256=deadbeef")
    assert bad_sig.status_code == 401
    assert bad_sig.json()["error"]["code"] == "WEBHOOK_SIGNATURE_INVALID"


async def test_webhook_returns_404_without_saving_idempotency(
    app_client: TestClient,
) -> None:
    event_id = str(uuid4())
    resp = _post_webhook(
        app_client,
        {
            "event_id": event_id,
            "submission_id": str(uuid4()),
            "status": "COMPLETED",
            "auto_score": 50.0,
        },
    )
    assert resp.status_code == 404
    assert all(str(key[2]) != event_id for key in default_store.idempotency)


async def test_webhook_updates_submission_idempotently_and_checks_transitions(
    app_client: TestClient,
) -> None:
    sub_id = await _seed_pending_submission()
    event_id = str(uuid4())
    payload: dict[str, object] = {
        "event_id": event_id,
        "submission_id": str(sub_id),
        "status": "COMPLETED",
        "auto_score": 88.5,
    }

    ok = _post_webhook(app_client, payload)
    assert ok.status_code == 200
    assert ok.json()["status"] == "COMPLETED"
    assert ok.json()["auto_score"] == 88.5

    replay = _post_webhook(app_client, payload)
    assert replay.status_code == 200
    assert replay.json()["auto_score"] == 88.5

    conflict = _post_webhook(
        app_client,
        {
            "event_id": event_id,
            "submission_id": str(sub_id),
            "status": "FAILED",
            "auto_score": 0.0,
        },
    )
    assert conflict.status_code == 409

    invalid_transition = _post_webhook(
        app_client,
        {
            "event_id": str(uuid4()),
            "submission_id": str(sub_id),
            "status": "PENDING",
            "auto_score": None,
        },
    )
    assert invalid_transition.status_code == 409
    assert invalid_transition.json()["error"]["code"] == "INVALID_STATUS_TRANSITION"

    overwrite_terminal = _post_webhook(
        app_client,
        {
            "event_id": str(uuid4()),
            "submission_id": str(sub_id),
            "status": "COMPLETED",
            "auto_score": 10.0,
        },
    )
    assert overwrite_terminal.status_code == 409
    assert overwrite_terminal.json()["error"]["code"] == "INVALID_STATUS_TRANSITION"

import asyncio
import hashlib
import hmac
import json
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.core.config import WebhookSettings, get_settings
from src.core.exceptions import (
    ExternalServiceTimeoutError,
    ExternalServiceUnavailableError,
)
from src.core.services import assignments, courses, submissions
from src.core.services.assignments import AssignmentData
from src.core.services.courses import CourseData
from src.core.services.submissions import SubmissionData
from src.domain.entities import CurrentUser
from src.domain.enums import CourseStatus, SubmissionStatus, UserRole
from src.infrastructure.http.checker_client import HttpCodeCheckerClient
from src.infrastructure.http.resilience import (
    CircuitBreaker,
    CircuitState,
    RetryPolicy,
)
from src.infrastructure.http.resilient_client import (
    HttpClientConfig,
    ResilientHttpClient,
)
from src.infrastructure.in_memory import InMemoryUnitOfWork, default_store
from tests.unstable_server import app as unstable_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _start_unstable_server() -> tuple[subprocess.Popen[bytes], str]:
    port = _free_port()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "tests.unstable_server:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "error",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    base_url = f"http://127.0.0.1:{port}"
    async with httpx.AsyncClient() as probe:
        for _ in range(50):
            if proc.poll() is not None:
                break
            try:
                resp = await probe.get(f"{base_url}/", timeout=0.2)
                if resp.status_code == 200:
                    return proc, base_url
            except httpx.HTTPError:
                await asyncio.sleep(0.05)
    proc.kill()
    _, err_bytes = proc.communicate(timeout=3)
    err_output = err_bytes.decode("utf-8", errors="replace") if err_bytes else ""
    raise RuntimeError(f"Unstable server failed to start: {err_output}")


def _stop_process(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    if proc.stderr is not None:
        proc.stderr.close()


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
        await courses.enroll_student(uow, admin, course.id, 42, uuid4())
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


async def test_unstable_server_500_retries_and_opens_circuit_breaker() -> None:
    cb = CircuitBreaker(failure_threshold=2, recovery_seconds=30.0)
    transport = httpx.ASGITransport(app=unstable_app)
    async with httpx.AsyncClient(transport=transport) as raw_client:
        client = ResilientHttpClient(
            raw_client,
            HttpClientConfig(
                base_url="http://unstable",
                timeout_seconds=1.0,
                retry=RetryPolicy(max_retries=1, backoff_seconds=0.01),
            ),
            cb,
        )
        with pytest.raises(ExternalServiceUnavailableError, match="HTTP 500"):
            await client.request("GET", "/", params={"status_code": 500})
        assert cb.state == CircuitState.CLOSED

        with pytest.raises(ExternalServiceUnavailableError, match="HTTP 500"):
            await client.request("GET", "/", params={"status_code": 500})
        assert cb.state == CircuitState.OPEN

        with pytest.raises(ExternalServiceUnavailableError, match="circuit breaker"):
            await client.request("GET", "/", params={"status_code": 200})


async def test_circuit_breaker_4xx_not_failure_429_retry_and_half_open_probe() -> None:
    now = [100.0]
    calls = 0
    probe_started = asyncio.Event()
    release_probe = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        mode = request.url.params.get("mode")
        if mode == "400":
            return httpx.Response(400, json={"detail": "bad request"})
        if mode == "429":
            if calls == 1:
                return httpx.Response(429, headers={"Retry-After": "0.01"})
            return httpx.Response(200, json={"ok": True})
        if mode == "500":
            return httpx.Response(500)
        if mode == "probe":
            probe_started.set()
            await release_probe.wait()
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200)

    cb = CircuitBreaker(failure_threshold=1, recovery_seconds=5.0, clock=lambda: now[0])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as raw_client:
        client = ResilientHttpClient(
            raw_client,
            HttpClientConfig(
                base_url="http://mock",
                timeout_seconds=1.0,
                retry=RetryPolicy(max_retries=1, backoff_seconds=0.01),
            ),
            cb,
        )
        resp_429 = await client.request("GET", "/", params={"mode": "429"})
        assert resp_429.status_code == 200
        assert calls == 2

        calls = 0
        resp_400 = await client.request("GET", "/", params={"mode": "400"})
        assert resp_400.status_code == 400
        assert calls == 1
        assert cb.state == CircuitState.CLOSED

        with pytest.raises(ExternalServiceUnavailableError):
            await client.request("GET", "/", params={"mode": "500"})
        assert cb.state == CircuitState.OPEN

        now[0] += 6.0
        probe_task = asyncio.create_task(
            client.request("GET", "/", params={"mode": "probe"})
        )
        await probe_started.wait()
        assert cb.state == CircuitState.HALF_OPEN

        with pytest.raises(ExternalServiceUnavailableError, match="probe in flight"):
            await client.request("GET", "/", params={"mode": "probe"})

        release_probe.set()
        probe_resp = await probe_task
        assert probe_resp.status_code == 200
        assert cb.state == CircuitState.CLOSED


async def test_bulkhead_limits_concurrent_requests() -> None:
    in_flight = 0
    max_in_flight = 0

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        await asyncio.sleep(0.05)
        in_flight -= 1
        return httpx.Response(200)

    cb = CircuitBreaker(failure_threshold=5, recovery_seconds=10.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as raw_client:
        client = ResilientHttpClient(
            raw_client,
            HttpClientConfig(
                base_url="http://mock",
                timeout_seconds=1.0,
                max_concurrency=2,
                retry=RetryPolicy(max_retries=0),
            ),
            cb,
        )
        results = await asyncio.gather(*(client.request("GET", "/") for _ in range(6)))
        assert all(r.status_code == 200 for r in results)
        assert max_in_flight == 2


@asynccontextmanager
async def _running_unstable_server() -> (
    AsyncIterator[tuple[subprocess.Popen[bytes], str]]
):
    proc, base_url = await _start_unstable_server()
    try:
        yield proc, base_url
    finally:
        _stop_process(proc)


async def test_unstable_server_delay_broken_content_stream_and_shutdown() -> None:
    async with _running_unstable_server() as (_, base_url):
        async with httpx.AsyncClient() as raw_client:
            client = ResilientHttpClient(
                raw_client,
                HttpClientConfig(
                    base_url=base_url,
                    timeout_seconds=0.3,
                    retry=RetryPolicy(max_retries=1, backoff_seconds=0.01),
                ),
                CircuitBreaker(failure_threshold=10, recovery_seconds=10.0),
            )
            with pytest.raises(ExternalServiceUnavailableError):
                await client.request("GET", "/", params={"broken_content": "true"})

            with pytest.raises(ExternalServiceUnavailableError):
                await client.request(
                    "GET", "/", params={"broken_stream": "true", "delay": 0}
                )

            with pytest.raises(ExternalServiceTimeoutError):
                await client.request("GET", "/", params={"delay": 1})

    async with _running_unstable_server() as (proc, base_url):
        async with httpx.AsyncClient() as raw_client:
            client = ResilientHttpClient(
                raw_client,
                HttpClientConfig(
                    base_url=base_url,
                    timeout_seconds=0.5,
                    retry=RetryPolicy(max_retries=0),
                ),
                CircuitBreaker(failure_threshold=5, recovery_seconds=10.0),
            )
            await client.request("GET", "/", params={"shutdown": "true", "delay": 0})
            proc.wait(timeout=3)
            with pytest.raises(ExternalServiceUnavailableError):
                await client.request("GET", "/")

    async with _running_unstable_server() as (_, base_url):
        async with httpx.AsyncClient() as raw_client:
            client = ResilientHttpClient(
                raw_client,
                HttpClientConfig(
                    base_url=base_url,
                    timeout_seconds=0.5,
                    retry=RetryPolicy(max_retries=0),
                ),
                CircuitBreaker(failure_threshold=5, recovery_seconds=10.0),
            )
            with pytest.raises(ExternalServiceUnavailableError):
                await client.request("GET", "/", params={"bet_on_fail": 1.0})


async def test_http_code_checker_acl_integration() -> None:
    sub_id = await _seed_pending_submission()
    saved = default_store.submissions[sub_id]
    assert saved.status == SubmissionStatus.PENDING
    assert saved.auto_score is None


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

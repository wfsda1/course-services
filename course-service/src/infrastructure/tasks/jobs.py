import logging
from dataclasses import dataclass, replace
from uuid import UUID

from src.core.checker import get_code_checker
from src.core.services.common import (
    IdempotencyContext,
    commit_submission_update,
    get_idempotent,
    now_utc,
    payload_hash,
    require_submission,
)
from src.domain.clients import CodeCheckerClient
from src.domain.entities import Submission
from src.domain.enums import SubmissionStatus
from src.domain.repositories import UnitOfWork
from src.infrastructure.in_memory import InMemoryUnitOfWork, default_store
from src.infrastructure.tasks.broker import broker

logger = logging.getLogger(__name__)

TASK_USER_ID = -2
TASK_OPERATION = "TASK:evaluate_submission"
_TERMINAL_STATUSES = frozenset({SubmissionStatus.COMPLETED, SubmissionStatus.FAILED})


@dataclass(frozen=True, slots=True)
class EvaluateSubmissionTaskData:
    submission_id: UUID
    repository_url: str
    task_event_id: UUID


async def run_dispatch_outbox(uow: UnitOfWork) -> int:
    async with uow:
        pending = await uow.outbox.list_pending()
        for event in pending:
            logger.info(
                "Dispatching outbox event id=%s type=%s", event.id, event.event_type
            )
            await uow.outbox.mark_published(event.id)
        if pending:
            await uow.commit()
        return len(pending)


async def _load_submission_state(
    uow: UnitOfWork,
    ctx: IdempotencyContext,
    submission_id: UUID,
) -> tuple[bool, Submission]:
    cached = await get_idempotent(uow, ctx, Submission)
    if cached is not None:
        return True, cached
    submission = await require_submission(uow, submission_id)
    if submission.status in _TERMINAL_STATUSES:
        return True, submission
    return False, submission


async def run_evaluate_submission(
    uow: UnitOfWork,
    checker: CodeCheckerClient,
    data: EvaluateSubmissionTaskData,
) -> Submission:
    req_hash = payload_hash(
        {
            "submission_id": str(data.submission_id),
            "repository_url": data.repository_url,
        }
    )
    ctx = IdempotencyContext(TASK_USER_ID, TASK_OPERATION, data.task_event_id, req_hash)

    async with uow:
        already_done, current = await _load_submission_state(
            uow, ctx, data.submission_id
        )
        if already_done:
            return current

    status, auto_score = await checker.evaluate(data.repository_url)

    async with uow:
        already_done, target = await _load_submission_state(
            uow, ctx, data.submission_id
        )
        if already_done:
            return target
        updated = replace(
            target,
            status=status,
            auto_score=auto_score,
            updated_at=now_utc(),
        )
        return await commit_submission_update(uow, ctx, updated)


@broker.task(retry_on_error=True)
async def dispatch_outbox_events() -> int:
    uow_factory = getattr(broker.state, "uow_factory", None)
    uow: UnitOfWork = (
        uow_factory() if callable(uow_factory) else InMemoryUnitOfWork(default_store)
    )
    return await run_dispatch_outbox(uow)


@broker.task(retry_on_error=True)
async def evaluate_submission_task(
    submission_id: str,
    repository_url: str,
    task_event_id: str,
) -> str:
    uow_factory = getattr(broker.state, "uow_factory", None)
    uow: UnitOfWork = (
        uow_factory() if callable(uow_factory) else InMemoryUnitOfWork(default_store)
    )
    checker: CodeCheckerClient = (
        getattr(broker.state, "checker", None) or get_code_checker()
    )
    updated = await run_evaluate_submission(
        uow,
        checker,
        EvaluateSubmissionTaskData(
            submission_id=UUID(submission_id),
            repository_url=repository_url,
            task_event_id=UUID(task_event_id),
        ),
    )
    return updated.status.value

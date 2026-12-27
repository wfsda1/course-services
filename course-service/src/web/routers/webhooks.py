import hashlib
import hmac
import math
import time
from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from src.core.config import get_settings
from src.core.exceptions import UnauthorizedError
from src.core.services import webhooks as webhooks_service
from src.core.services.webhooks import CheckerWebhookData
from src.web.dependencies import UowDep
from src.web.dto.inputs import CheckerWebhookDto
from src.web.dto.outputs import SubmissionDto

webhooks_router = APIRouter(prefix="/api/v1/webhooks", tags=["Webhooks"])


def _verify_webhook_signature(
    raw_body: bytes,
    timestamp_raw: str | None,
    signature: str | None,
) -> None:
    if not timestamp_raw:
        raise UnauthorizedError(
            "Webhook timestamp is missing", code="WEBHOOK_TIMESTAMP_INVALID"
        )
    try:
        timestamp = float(timestamp_raw)
    except ValueError as exc:
        raise UnauthorizedError(
            "Webhook timestamp must be a number", code="WEBHOOK_TIMESTAMP_INVALID"
        ) from exc
    if not math.isfinite(timestamp):
        raise UnauthorizedError(
            "Webhook timestamp is invalid", code="WEBHOOK_TIMESTAMP_INVALID"
        )

    settings = get_settings()
    if abs(time.time() - timestamp) > settings.webhook.max_age_seconds:
        raise UnauthorizedError(
            "Webhook timestamp is outside allowed window",
            code="WEBHOOK_TIMESTAMP_EXPIRED",
        )

    if not signature or not signature.startswith("sha256="):
        raise UnauthorizedError(
            "Webhook signature is missing or malformed",
            code="WEBHOOK_SIGNATURE_INVALID",
        )

    signed_payload = f"{timestamp_raw}.".encode() + raw_body
    expected = (
        "sha256="
        + hmac.new(
            settings.webhook.secret.encode("utf-8"),
            signed_payload,
            hashlib.sha256,
        ).hexdigest()
    )
    if not hmac.compare_digest(expected, signature):
        raise UnauthorizedError(
            "Webhook signature mismatch", code="WEBHOOK_SIGNATURE_INVALID"
        )


@webhooks_router.post("/checker", response_model=SubmissionDto, status_code=200)
async def checker_webhook(
    request: Request,
    uow: UowDep,
    x_timestamp: Annotated[str | None, Header(alias="X-Timestamp")] = None,
    x_signature: Annotated[str | None, Header(alias="X-Signature")] = None,
) -> SubmissionDto:
    raw_body = await request.body()
    _verify_webhook_signature(raw_body, x_timestamp, x_signature)
    try:
        payload = CheckerWebhookDto.model_validate_json(raw_body)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc

    updated = await webhooks_service.process_checker_webhook(
        uow,
        CheckerWebhookData(
            event_id=payload.event_id,
            submission_id=payload.submission_id,
            status=payload.status,
            auto_score=payload.auto_score,
        ),
    )
    return SubmissionDto.model_validate(updated)

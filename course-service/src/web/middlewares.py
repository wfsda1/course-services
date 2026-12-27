import logging
from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.core.context import get_request_id, request_id_var
from src.core.exceptions import AppError, UnauthorizedError
from src.domain.cache import RateLimiter
from src.web.dependencies import decode_jwt_payload
from src.web.dto.outputs import ErrorDetailDto, ErrorResponseDto

logger = logging.getLogger(__name__)

_RATE_LIMIT_EXEMPT_PATHS = frozenset(
    {"/service", "/docs", "/openapi.json", "/api/v1/webhooks/checker"}
)


def _build_error_response(
    request: Request,
    status_code: int,
    message: str,
    code: str,
) -> JSONResponse:
    request_id = get_request_id()
    error_dto = ErrorResponseDto(
        error=ErrorDetailDto(
            code=code,
            message=message,
            status=status_code,
            path=request.url.path,
            request_id=request_id,
        )
    )
    response = JSONResponse(
        status_code=status_code,
        content=error_dto.model_dump(mode="json"),
        media_type="application/problem+json",
    )
    response.headers["X-Request-ID"] = str(request_id)
    return response


def _extract_rate_limit_subject(request: Request) -> str:
    auth = request.headers.get("Authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() == "bearer" and token:
        try:
            data = decode_jwt_payload(token)
            if data.get("sub") is not None:
                return f"user:{data['sub']}"
        except UnauthorizedError as exc:
            logger.debug("Ignoring malformed JWT in rate limiter: %s", exc)
    host = request.client.host if request.client is not None else "unknown"
    return f"ip:{host}"


async def rate_limit_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    if request.url.path in _RATE_LIMIT_EXEMPT_PATHS:
        return await call_next(request)

    limiter = getattr(request.app.state, "rate_limiter", None)
    if not isinstance(limiter, RateLimiter):
        return await call_next(request)

    subject = _extract_rate_limit_subject(request)
    result = await limiter.check(subject)
    if not result.allowed:
        response: Response = _build_error_response(
            request=request,
            status_code=429,
            message="Rate limit exceeded",
            code="RATE_LIMIT_EXCEEDED",
        )
        response.headers["Retry-After"] = str(result.retry_after)
        response.headers["X-RateLimit-Limit"] = str(result.limit)
        response.headers["X-RateLimit-Remaining"] = "0"
        return response

    response = await call_next(request)
    response.headers["X-RateLimit-Limit"] = str(result.limit)
    response.headers["X-RateLimit-Remaining"] = str(result.remaining)
    return response


async def request_id_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    incoming_id = request.headers.get("X-Request-ID")
    try:
        request_id = UUID(incoming_id) if incoming_id else uuid4()
    except ValueError:
        request_id = uuid4()

    token = request_id_var.set(request_id)
    try:
        response = await call_next(request)
    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception(
            "Unhandled error request_id=%s path=%s", request_id, request.url.path
        )
        return _build_error_response(
            request=request,
            status_code=500,
            message="Internal server error",
            code="INTERNAL_ERROR",
        )
    finally:
        request_id_var.reset(token)

    response.headers["X-Request-ID"] = str(request_id)
    return response


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return _build_error_response(
        request=request,
        status_code=exc.status_code,
        message=exc.message,
        code=exc.code,
    )


async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    return _build_error_response(
        request=request,
        status_code=422,
        message=str(exc.errors()),
        code="VALIDATION_ERROR",
    )


async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    return _build_error_response(
        request=request,
        message=str(exc.detail),
        status_code=exc.status_code,
        code=f"HTTP_{exc.status_code}",
    )


def register_middlewares_and_handlers(app: FastAPI) -> None:
    app.middleware("http")(rate_limit_middleware)
    app.middleware("http")(request_id_middleware)
    app.add_exception_handler(AppError, app_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(
        RequestValidationError, validation_error_handler  # type: ignore[arg-type]
    )
    app.add_exception_handler(
        StarletteHTTPException, http_exception_handler  # type: ignore[arg-type]
    )

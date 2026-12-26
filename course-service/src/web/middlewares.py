from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.core.context import get_request_id, request_id_var
from src.core.exceptions import AppError
from src.web.dto.outputs import ErrorDetailDto, ErrorResponseDto


def _build_error_response(
    request: Request,
    status_code: int,
    message: str,
    code: str,
) -> JSONResponse:
    body = ErrorResponseDto(
        error=ErrorDetailDto(
            message=message,
            code=code,
            status=status_code,
            path=request.url.path,
            request_id=get_request_id(),
        )
    )
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(mode="json"),
        media_type="application/problem+json",
        headers={"X-Request-ID": str(get_request_id())},
    )


async def request_id_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    raw_id = request.headers.get("X-Request-ID")
    try:
        request_id = UUID(raw_id) if raw_id else uuid4()
    except ValueError:
        request_id = uuid4()

    token = request_id_var.set(request_id)
    try:
        response = await call_next(request)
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
    app.middleware("http")(request_id_middleware)
    app.add_exception_handler(AppError, app_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(
        RequestValidationError, validation_error_handler  # type: ignore[arg-type]
    )
    app.add_exception_handler(
        StarletteHTTPException, http_exception_handler  # type: ignore[arg-type]
    )

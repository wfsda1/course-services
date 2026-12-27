class AppError(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"

    def __init__(
        self, message: str, code: str | None = None, status_code: int | None = None
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class UnauthorizedError(AppError):
    status_code = 401
    code = "UNAUTHORIZED"


class ForbiddenError(AppError):
    status_code = 403
    code = "FORBIDDEN"


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"


class ConflictError(AppError):
    status_code = 409
    code = "CONFLICT"


class ExternalServiceUnavailableError(AppError):
    status_code = 503
    code = "EXTERNAL_SERVICE_UNAVAILABLE"


class ExternalServiceTimeoutError(AppError):
    status_code = 504
    code = "EXTERNAL_SERVICE_TIMEOUT"

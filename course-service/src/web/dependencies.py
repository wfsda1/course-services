import base64
import binascii
import json
import time
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header

from src.core.exceptions import UnauthorizedError
from src.web.dto.outputs import CurrentUserDto, UserRole


def _decode_jwt(token: str) -> dict[str, object]:
    parts = token.split(".")
    if len(parts) != 3:
        raise UnauthorizedError("Invalid token", code="TOKEN_INVALID")

    payload = parts[1]
    padding = "=" * (-len(payload) % 4)
    try:
        raw_jwt = base64.urlsafe_b64decode(payload + padding)
        data = json.loads(raw_jwt.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise UnauthorizedError("Invalid token", code="TOKEN_INVALID") from e

    if not isinstance(data, dict):
        raise UnauthorizedError("Invalid token", code="TOKEN_INVALID")
    return data


def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
) -> CurrentUserDto:
    if not authorization:
        raise UnauthorizedError("Token is missing", code="TOKEN_MISSING")

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise UnauthorizedError("Invalid authorization header", code="TOKEN_INVALID")

    payload = _decode_jwt(token)

    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise UnauthorizedError("Token expiration is missing", code="TOKEN_INVALID")
    if exp < time.time():
        raise UnauthorizedError("Token has expired", code="TOKEN_EXPIRED")

    sub = payload.get("sub")
    role_raw = payload.get("role")
    try:
        user_id = int(str(sub))
        role = UserRole(str(role_raw))
    except (ValueError, TypeError) as exc:
        raise UnauthorizedError("Invalid token", code="TOKEN_INVALID") from exc

    return CurrentUserDto(user_id=user_id, role=role)


def get_idempotency_key(
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> UUID:
    return idempotency_key


CurrentUserDep = Annotated[CurrentUserDto, Depends(get_current_user)]
IdempotencyKeyDep = Annotated[UUID, Depends(get_idempotency_key)]

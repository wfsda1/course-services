import base64
import binascii
import json
import time
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Request

from src.core.exceptions import UnauthorizedError
from src.domain.cache import CacheAdapter
from src.domain.clients import CodeCheckerClient
from src.domain.entities import CurrentUser
from src.domain.enums import UserRole
from src.domain.repositories import UnitOfWork
from src.infrastructure.cache.memory import NoOpCacheAdapter
from src.infrastructure.db.uow import SqlAlchemyUnitOfWork
from src.infrastructure.in_memory import InMemoryUnitOfWork, default_store


def decode_jwt_payload(token: str) -> dict[str, object]:
    parts = token.split(".")
    if len(parts) != 3:
        raise UnauthorizedError("Invalid JWT format", code="TOKEN_INVALID")

    payload_b64 = parts[1]
    padding = "=" * (-len(payload_b64) % 4)
    try:
        raw_bytes = base64.urlsafe_b64decode(payload_b64 + padding)
        data = json.loads(raw_bytes.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UnauthorizedError("Invalid JWT payload", code="TOKEN_INVALID") from exc

    if not isinstance(data, dict):
        raise UnauthorizedError("Invalid JWT payload", code="TOKEN_INVALID")
    return data


def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
) -> CurrentUser:
    if not authorization:
        raise UnauthorizedError("Token is missing", code="TOKEN_MISSING")

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise UnauthorizedError("Invalid authorization header", code="TOKEN_INVALID")

    payload = decode_jwt_payload(token)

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

    return CurrentUser(user_id=user_id, role=role)


def get_idempotency_key(
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> UUID:
    return idempotency_key


def get_uow(request: Request) -> UnitOfWork:
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is not None:
        return SqlAlchemyUnitOfWork(session_factory)
    return InMemoryUnitOfWork(default_store)


def get_checker(request: Request) -> CodeCheckerClient | None:
    checker = getattr(request.app.state, "code_checker", None)
    if isinstance(checker, CodeCheckerClient):
        return checker
    return None


def get_cache(request: Request) -> CacheAdapter:
    cache = getattr(request.app.state, "cache", None)
    if isinstance(cache, CacheAdapter):
        return cache
    return NoOpCacheAdapter()


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
IdempotencyKeyDep = Annotated[UUID, Depends(get_idempotency_key)]
UowDep = Annotated[UnitOfWork, Depends(get_uow)]
CheckerDep = Annotated[CodeCheckerClient | None, Depends(get_checker)]
CacheDep = Annotated[CacheAdapter, Depends(get_cache)]

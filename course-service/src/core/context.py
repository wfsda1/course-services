from contextvars import ContextVar
from uuid import UUID, uuid4

request_id_var: ContextVar[UUID | None] = ContextVar("request_id", default=None)


def get_request_id() -> UUID:
    return request_id_var.get() or uuid4()

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from app.api.errors import ApiError

ASYNC_NOTE = (
    "Операция выполняется асинхронно: успех job не означает, что узел применил конфигурацию; "
    "опрашивайте jobs_get и servers_get"
)


async def with_not_found[T](awaitable: Awaitable[T], entity_id: Any = None) -> T:
    try:
        return await awaitable
    except ApiError as exc:
        if not exc.code.endswith("_not_found"):
            raise
        entity = exc.code.removesuffix("_not_found")
        details: dict[str, Any] = {"entity": entity}
        if entity_id is not None:
            details["id"] = entity_id
        raise ApiError("not_found", exc.message, exc.status_code, details=details) from exc


def drop_none(payload: dict[str, Any], keep_none: set[str] | frozenset[str] = frozenset()) -> dict[str, Any]:
    return {
        key: value
        for key, value in payload.items()
        if value is not None or key in keep_none
    }

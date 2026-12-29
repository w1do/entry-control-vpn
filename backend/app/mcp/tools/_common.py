from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.api.errors import ApiError
from app.core.crypto import SecretBox
from app.mcp.pagination import decode_cursor
from app.mcp.registry import ToolContext


def resolve_secret_box(ctx: ToolContext) -> SecretBox:
    if ctx.secret_box is not None:
        return ctx.secret_box
    return SecretBox(ctx.settings.encryption_key)


def start_job(ctx: ToolContext, job_id: int) -> None:
    runner = getattr(ctx.app_state, "job_runner", None)
    if runner is not None:
        runner.start(job_id)


def invalid_cursor_error() -> ApiError:
    return ApiError(
        "validation_failed",
        "Некорректный курсор",
        400,
        details={"fields": [{"field": "cursor", "message": "Некорректный курсор"}]},
    )


def before_id_from_cursor(cursor: str | None) -> int | None:
    if not cursor:
        return None
    parsed = decode_cursor(cursor)
    before_id = parsed.get("before_id")
    if not isinstance(before_id, int):
        raise invalid_cursor_error()
    return before_id


@asynccontextmanager
async def not_found_entity(
    entity: str, entity_id: int, *, codes: tuple[str, ...] | None = None
) -> AsyncIterator[None]:
    try:
        yield
    except ApiError as exc:
        matches = exc.code == "not_found" or (
            exc.code in codes if codes is not None else exc.code.endswith("_not_found")
        )
        if matches:
            raise ApiError(
                "not_found",
                exc.message,
                404,
                details={"entity": entity, "id": entity_id},
            ) from exc
        raise

from __future__ import annotations

from pydantic import Field

from app.api.errors import ApiError
from app.mcp.pagination import decode_cursor, encode_cursor
from app.mcp.registry import ListArguments, McpToolRegistry, ToolContext, ToolDefinition
from app.services.events import list_events


class EventsListArgs(ListArguments):
    kind: str | None = Field(
        default=None,
        max_length=64,
        description="Фильтр по типу события, например mcp.groups_create",
    )


def _invalid_cursor() -> ApiError:
    return ApiError(
        "validation_failed",
        "Некорректный курсор",
        400,
        details={"fields": [{"field": "cursor", "message": "Некорректный курсор"}]},
    )


def register(registry: McpToolRegistry) -> None:
    async def events_list(ctx: ToolContext, args: EventsListArgs) -> dict:
        before_id = None
        if args.cursor:
            parsed = decode_cursor(args.cursor)
            before_id = parsed.get("before_id")
            if not isinstance(before_id, int):
                raise _invalid_cursor()
        items, next_before_id = await list_events(
            ctx.db,
            limit=args.limit,
            kind=args.kind,
            before_id=before_id,
        )
        result: dict = {"items": items}
        if next_before_id is not None:
            result["next_cursor"] = encode_cursor({"before_id": next_before_id})
        return result

    registry.register(
        ToolDefinition(
            name="events_list",
            description=(
                "Возвращает журнал событий аудита от новых к старым, "
                "с фильтром по kind и курсорной пагинацией"
            ),
            args_model=EventsListArgs,
            scope="events:read",
            handler=events_list,
        )
    )

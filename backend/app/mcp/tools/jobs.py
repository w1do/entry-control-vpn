from __future__ import annotations

from pydantic import Field

from app.mcp.pagination import encode_cursor
from app.mcp.registry import ListArguments, McpToolRegistry, ToolArguments, ToolContext, ToolDefinition
from app.mcp.tools._common import before_id_from_cursor, not_found_entity
from app.services.jobs import get_job_detail, list_jobs


class JobsListArgs(ListArguments):
    server_id: int | None = Field(
        default=None, ge=1, description="Фильтр по серверу; null все задачи"
    )


class JobsGetArgs(ToolArguments):
    job_id: int = Field(ge=1, description="Идентификатор задачи")


def register(registry: McpToolRegistry) -> None:
    async def jobs_list(ctx: ToolContext, args: JobsListArgs) -> dict:
        before_id = before_id_from_cursor(args.cursor)
        items, next_before_id = await list_jobs(
            ctx.db,
            server_id=args.server_id,
            limit=args.limit,
            before_id=before_id,
        )
        result: dict = {"items": items}
        if next_before_id is not None:
            result["next_cursor"] = encode_cursor({"before_id": next_before_id})
        return result

    async def jobs_get(ctx: ToolContext, args: JobsGetArgs) -> dict:
        async with not_found_entity("job", args.job_id):
            return await get_job_detail(ctx.db, args.job_id)

    registry.register(
        ToolDefinition(
            name="jobs_list",
            description=(
                "Возвращает задачи панели от новых к старым с фильтром по серверу "
                "и курсорной пагинацией"
            ),
            args_model=JobsListArgs,
            scope="jobs:read",
            handler=jobs_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="jobs_get",
            description=(
                "Возвращает задачу с шагами и статусом для опроса вместо SSE: "
                "статус succeeded не означает, что узел применил конфиг"
            ),
            args_model=JobsGetArgs,
            scope="jobs:read",
            handler=jobs_get,
        )
    )

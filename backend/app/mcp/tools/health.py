from __future__ import annotations

from app.mcp.registry import McpToolRegistry, ToolArguments, ToolContext, ToolDefinition
from app.services.health import check_health


class HealthGetArgs(ToolArguments):
    pass


def register(registry: McpToolRegistry) -> None:
    async def health_get(ctx: ToolContext, args: HealthGetArgs) -> dict:
        payload, _ = await check_health(ctx.db, ctx.settings)
        return payload

    registry.register(
        ToolDefinition(
            name="health_get",
            description="Возвращает состояние панели: статус, доступность базы данных и версию",
            args_model=HealthGetArgs,
            scope="health:read",
            handler=health_get,
        )
    )

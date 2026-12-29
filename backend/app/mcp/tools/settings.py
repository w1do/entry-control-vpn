from __future__ import annotations

from app.mcp.registry import McpToolRegistry, ToolArguments, ToolContext, ToolDefinition
from app.services.settings import settings_overview


class SettingsGetArgs(ToolArguments):
    pass


def register(registry: McpToolRegistry) -> None:
    async def settings_get(ctx: ToolContext, args: SettingsGetArgs) -> dict:
        return await settings_overview(ctx.db, ctx.settings)

    registry.register(
        ToolDefinition(
            name="settings_get",
            description=(
                "Возвращает агрегат настроек панели без секретов: версии, доступность "
                "backup, настройки Cloudflare в маскированном виде и активные сессии"
            ),
            args_model=SettingsGetArgs,
            scope="settings:read",
            handler=settings_get,
        )
    )

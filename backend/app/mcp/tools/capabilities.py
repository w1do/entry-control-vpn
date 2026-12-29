from __future__ import annotations

from app.mcp.registry import McpToolRegistry, ToolArguments, ToolContext, ToolDefinition


class CapabilitiesArgs(ToolArguments):
    pass


def register(registry: McpToolRegistry) -> None:
    async def capabilities(ctx: ToolContext, args: CapabilitiesArgs) -> dict:
        available = registry.available_tools(ctx.scopes)
        hidden = registry.hidden_tools(ctx.scopes)
        return {
            "key": {
                "id": ctx.key_id,
                "name": ctx.key_name,
                "scopes": list(ctx.scopes),
            },
            "available": [
                {
                    "name": tool.name,
                    "description": tool.description,
                    "scope": tool.scope,
                    "dangerous": tool.dangerous,
                    "idempotent": tool.idempotent,
                }
                for tool in available
            ],
            "hidden": [
                {
                    "name": tool.name,
                    "description": tool.description,
                    "required_scope": tool.scope,
                    "reason": f"Недостающий scope: {tool.scope}",
                }
                for tool in hidden
            ],
        }

    registry.register(
        ToolDefinition(
            name="capabilities",
            description=(
                "Возвращает инструменты, доступные этому MCP-ключу по его scopes, "
                "и скрытые инструменты с указанием недостающего scope"
            ),
            args_model=CapabilitiesArgs,
            scope="*:read",
            handler=capabilities,
        )
    )

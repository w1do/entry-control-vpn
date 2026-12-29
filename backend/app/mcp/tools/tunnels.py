from __future__ import annotations

from app.mcp.pagination import paginate_sequence
from app.mcp.registry import ListArguments, McpToolRegistry, ToolContext, ToolDefinition
from app.services.tunnels import snapshot


class TunnelsListArgs(ListArguments):
    pass


def register(registry: McpToolRegistry) -> None:
    async def tunnels_list(ctx: ToolContext, args: TunnelsListArgs) -> dict:
        current = snapshot(ctx.app_state)
        page = paginate_sequence(
            current["servers"], limit=args.limit, cursor=args.cursor, id_field="server_id"
        )
        result = {
            "enabled": current["enabled"],
            "remote_port": current["remote_port"],
            "dest_port": current["dest_port"],
            "servers": page["items"],
        }
        if "next_cursor" in page:
            result["next_cursor"] = page["next_cursor"]
        return result

    registry.register(
        ToolDefinition(
            name="tunnels_list",
            description=(
                "Возвращает состояние обратных SSH-туннелей панели: включены ли они, "
                "порты и состояние туннеля для каждого сервера, с курсорной пагинацией"
            ),
            args_model=TunnelsListArgs,
            scope="tunnels:read",
            handler=tunnels_list,
        )
    )

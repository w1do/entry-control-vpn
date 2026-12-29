from __future__ import annotations

import json
from typing import Any

import mcp.types as types
from mcp.server.lowlevel import Server

from app.core.config import Settings
from app.core.crypto import SecretBox
from app.core.db import get_session_factory
from app.core.logging import get_logger
from app.mcp.auth import (
    client_ip_from_request,
    principal_from_request,
    user_agent_from_request,
)
from app.mcp.errors import error_payload
from app.mcp.registry import McpToolRegistry, ToolCallOutcome, ToolContext

log = get_logger("app.mcp")


def _result_payload(outcome: ToolCallOutcome) -> types.CallToolResult:
    text = json.dumps(outcome.payload, ensure_ascii=False, default=str)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        structured_content=outcome.payload,
        is_error=outcome.is_error,
    )


def _tool_descriptor(registry: McpToolRegistry, tool_name: str) -> types.Tool | None:
    tool = registry.get(tool_name)
    if tool is None:
        return None
    scope_action = tool.scope.rsplit(":", 1)[-1]
    annotations = types.ToolAnnotations(
        read_only_hint=scope_action == "read",
        destructive_hint=tool.dangerous,
        idempotent_hint=tool.idempotent,
    )
    return types.Tool(
        name=tool.name,
        description=tool.description,
        input_schema=registry.input_schema(tool),
        annotations=annotations,
    )


def build_mcp_server(
    registry: McpToolRegistry,
    settings: Settings,
    *,
    secret_box: SecretBox | None = None,
    app_state: Any = None,
) -> Server:
    async def list_tools(
        ctx: Any, params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        principal = principal_from_request(ctx.request)
        scopes = principal.scopes if principal is not None else ()
        tools = [
            descriptor
            for tool in registry.available_tools(scopes)
            if (descriptor := _tool_descriptor(registry, tool.name)) is not None
        ]
        return types.ListToolsResult(tools=tools)

    async def call_tool(
        ctx: Any, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        principal = principal_from_request(ctx.request)
        if principal is None:
            return _result_payload(
                ToolCallOutcome(
                    error_payload("forbidden", "Нет аутентификации MCP-ключа", {}),
                    True,
                )
            )
        request = ctx.request
        arguments = params.arguments if isinstance(params.arguments, dict) else {}
        async with get_session_factory()() as db:
            tool_context = ToolContext(
                key_id=principal.key_id,
                key_name=principal.name,
                scopes=principal.scopes,
                settings=settings,
                db=db,
                ip=client_ip_from_request(request),
                user_agent=user_agent_from_request(request),
                secret_box=secret_box,
                app_state=app_state,
            )
            try:
                outcome = await registry.call(params.name, arguments, tool_context)
            except Exception as exc:
                log.error(
                    "mcp_tool_failed",
                    extra={
                        "data": {
                            "tool": params.name,
                            "key_id": principal.key_id,
                            "error_type": type(exc).__name__,
                        }
                    },
                )
                outcome = ToolCallOutcome(
                    error_payload(
                        "internal_error",
                        "Внутренняя ошибка сервера",
                        {"tool": params.name},
                    ),
                    True,
                )
        return _result_payload(outcome)

    def input_schema(tool_name: str) -> dict[str, Any] | None:
        tool = registry.get(tool_name)
        return registry.input_schema(tool) if tool is not None else None

    server: Server = Server(
        settings.app_name,
        version=settings.version,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        get_tool_input_schema=input_schema,
    )
    return server
